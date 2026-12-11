#!/usr/bin/env python3
"""美股盘后复盘仓库的自动检查。

用法：
  python scripts/check.py format              # 校验全部报告的格式、日期逻辑、疑似照抄
  python scripts/check.py sources             # 只测外部数据源（FRED / Nasdaq / 财政部）是否可用
  python scripts/check.py daily [--now ISO]   # 计划任务：应到报告是否到齐 + format + 外部数据核对 + 预测打分

有问题时：在仓库开 Issue（同一问题只开一次），并以退出码 1 结束，GitHub 会发邮件通知。
本地运行没有 GITHUB_TOKEN 时只打印，不开 Issue。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

BJ = ZoneInfo("Asia/Shanghai")
ROOT = Path(os.environ.get("REPO_ROOT", Path(__file__).resolve().parent.parent))
REPORTS = ROOT / "reports"
SCORE_DIR = ROOT / "scorecard"
CAL = json.loads((ROOT / "calendar" / "nyse.json").read_text(encoding="utf-8"))
HOLIDAYS = {dt.date.fromisoformat(d) for d in CAL["holidays"]}
EARLY = {dt.date.fromisoformat(d) for d in CAL["early_close"]}
START = dt.date.fromisoformat(CAL["start_date"])
COVERED_UNTIL = dt.date.fromisoformat(CAL["covered_until"])

INDEX_KEYS = ["spx", "dji", "ixic", "ndx", "rut"]
RATE_KEYS = ["us2y", "us10y", "us30y"]
NAME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.md$")

INDEX_TOL_PCT = 0.05   # 指数收盘与外部数据 相差超过 0.05% 视为错误
CHG_TOL_PP = 0.03      # 涨跌幅与外部数据 推算相差超过 0.03 个百分点视为错误
RATE_TOL_PP = 0.05     # 收益率与财政部官网 相差超过 5bp 只记警告（口径不同，允许小差）
FRESH_DAYS = 7         # 只对最近 7 个自然日内的报告因外部核对失败而报错，避免旧问题天天报警


# ---------- 交易日 ----------
def is_trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in HOLIDAYS


def add_trading_days(d: dt.date, n: int) -> dt.date:
    step = 1 if n >= 0 else -1
    left = abs(n)
    while left:
        d += dt.timedelta(days=step)
        if is_trading_day(d):
            left -= 1
    return d


# ---------- 报告解析 ----------
def as_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        try:
            return dt.date.fromisoformat(v.strip()[:10])
        except ValueError:
            return None
    return None


def num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", "").replace("%", ""))
        except ValueError:
            return None
    return None


def parse_report(path: Path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if not m:
        return None, text, "文件开头没有 --- 包裹的数据块（frontmatter）"
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        return None, m.group(2), f"数据块 YAML 解析失败：{e}"
    if not isinstance(fm, dict):
        return None, m.group(2), "数据块不是键值结构"
    return fm, m.group(2), None


def report_files():
    out = []
    for p in sorted(REPORTS.rglob("*.md")):
        m = NAME_RE.match(p.name)
        if not m:
            continue
        out.append((dt.date(int(m[1]), int(m[2]), int(m[3])), p))
    return out


def stray_files():
    return [p for p in REPORTS.rglob("*.md") if not NAME_RE.match(p.name)]


def date_variants(d: dt.date) -> list[str]:
    return [f"{d.year}年{d.month:02d}月{d.day:02d}日", f"{d.year}年{d.month}月{d.day}日"]


# ---------- 单份报告校验 ----------
def check_one(d: dt.date, path: Path, prev_fm: dict | None):
    errs, warns = [], []
    rel = path.relative_to(ROOT)
    if path.parent.name != f"{d.year:04d}":
        errs.append(f"{rel}：应放在 reports/{d.year}/ 目录下")
    fm, body, perr = parse_report(path)
    if perr:
        return [f"{rel}：{perr}"], warns, None

    us = as_date(fm.get("us_trade_date"))
    if us != d:
        errs.append(f"{rel}：us_trade_date={fm.get('us_trade_date')} 与文件名日期 {d} 不一致")
    if d > COVERED_UNTIL:
        warns.append(f"{rel}：交易日历只覆盖到 {COVERED_UNTIL}，请更新 calendar/nyse.json")
    elif not is_trading_day(d):
        errs.append(f"{rel}：{d} 不是美股交易日（周末或 NYSE 休市），不应有报告")

    push = str(fm.get("bj_push", "")).strip()
    push_d = as_date(push)
    if push_d is None:
        errs.append(f"{rel}：bj_push 缺失或格式不对（应为 'YYYY-MM-DD 09:00'）")
    else:
        if push_d != d + dt.timedelta(days=1):
            errs.append(f"{rel}：北京推送日 {push_d} 应为美国交易日 {d} 的下一天")
        if "09:00" not in push:
            warns.append(f"{rel}：bj_push 时间不是 09:00（{push}）")

    if not any(v in body for v in date_variants(d)):
        errs.append(f"{rel}：正文标题里找不到「美国{date_variants(d)[0]}」")
    if push_d and not any(v in body for v in date_variants(push_d)):
        errs.append(f"{rel}：正文副标题里找不到北京时间「{date_variants(push_d)[0]}」")

    status = fm.get("status")
    if status not in ("normal", "early_close"):
        errs.append(f"{rel}：status 应为 normal 或 early_close，当前 {status!r}")
    elif (status == "early_close") != (d in EARLY):
        warns.append(f"{rel}：status={status}，但日历显示该日{'是' if d in EARLY else '不是'}提前收市日")

    idx = fm.get("indices") or {}
    for k in INDEX_KEYS:
        item = idx.get(k)
        if not isinstance(item, dict):
            errs.append(f"{rel}：indices.{k} 缺失（没有数据也要写 close: null）")
            continue
        c, ch = num(item.get("close")), num(item.get("chg_pct"))
        if c is None:
            (errs if k in ("spx", "dji") else warns).append(f"{rel}：indices.{k}.close 为空")
        elif c <= 0:
            errs.append(f"{rel}：indices.{k}.close={c} 不合理")
        if ch is not None and abs(ch) > 15:
            errs.append(f"{rel}：indices.{k}.chg_pct={ch} 超出 ±15%，疑似把点数当成百分比")
        asof = as_date(item.get("asof"))
        if c is not None and asof is not None and asof != d:
            errs.append(f"{rel}：indices.{k}.asof={item.get('asof')} 不是目标交易日 {d}")

    rates = fm.get("rates") or {}
    for k in RATE_KEYS:
        item = rates.get(k)
        if not isinstance(item, dict):
            warns.append(f"{rel}：rates.{k} 缺失")
            continue
        y = num(item.get("yield_pct"))
        if y is not None and not (0 < y < 15):
            errs.append(f"{rel}：rates.{k}.yield_pct={y} 不合理")

    fc = fm.get("forecast") or {}
    ps = [num(fc.get(x)) for x in ("base", "bull", "bear")]
    if any(p is None for p in ps):
        errs.append(f"{rel}：forecast 的 base/bull/bear 概率不全")
    else:
        if abs(sum(ps) - 1) > 0.011:
            errs.append(f"{rel}：forecast 概率合计 {sum(ps):.2f}，应为 1.00（用小数，不用百分数）")
        if any(p < 0 or p > 1 for p in ps):
            errs.append(f"{rel}：forecast 概率必须在 0–1 之间")

    # 疑似照抄前一交易日
    if prev_fm:
        pidx = prev_fm.get("indices") or {}
        same = [k for k in ("spx", "dji", "ixic")
                if num((idx.get(k) or {}).get("close")) is not None
                and num((idx.get(k) or {}).get("close")) == num((pidx.get(k) or {}).get("close"))]
        if len(same) == 3:
            errs.append(f"{rel}：S&P、Dow、Nasdaq 收盘与前一交易日报告完全相同，疑似照抄旧数据")

    return errs, warns, fm


def run_format():
    errs, warns, fms = [], [], {}
    prev = None
    for d, p in report_files():
        e, w, fm = check_one(d, p, prev)
        errs += e
        warns += w
        if fm is not None:
            fms[d] = fm
            prev = fm
    for p in stray_files():
        warns.append(f"{p.relative_to(ROOT)}：文件名不是 YYYY-MM-DD.md，检查会忽略它")
    return errs, warns, fms


# ---------- 应到未到 ----------
GRACE = dt.timedelta(hours=10, minutes=30)  # 北京 10:30 之后才要求当天的报告已到


def expected_dates(now_bj: dt.datetime):
    # 北京时间当天 09:00 推送的是前一个美国自然日的收盘。
    # GitHub 的定时任务可能延迟很久才跑（曾延迟到北京凌晨），
    # 所以北京 10:30 之前运行时，只要求到前一天为止的报告。
    target = (now_bj - GRACE).date() - dt.timedelta(days=1)
    out = []
    d = target
    for _ in range(FRESH_DAYS):
        if d >= START and is_trading_day(d):
            out.append(d)
        d -= dt.timedelta(days=1)
    return out


def run_presence(now_bj: dt.datetime):
    have = {d for d, _ in report_files()}
    return [f"缺少美国 {d} 交易日报告：应有 reports/{d.year}/{d}.md（北京 {d + dt.timedelta(days=1)} 09:00 推送）"
            for d in expected_dates(now_bj) if d not in have]


# ---------- 外部数据 ----------
# 指数：有 FRED_API_KEY 时用 FRED 官方 API（S&P500、Dow、Nasdaq Composite、Nasdaq100）；
#       没有 key 时退而用 Nasdaq 官网接口（只有 Nasdaq Composite、Nasdaq100）。
# 美债：美国财政部官网每日收益率曲线 CSV（与 FRED 的 DGS 系列同源）。
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
FRED_SERIES = {"spx": "SP500", "dji": "DJIA", "ixic": "NASDAQCOM", "ndx": "NASDAQ100"}
NASDAQ_SYMBOL = {"ixic": "COMP", "ndx": "NDX"}
TREASURY_COL = {"us2y": "2 Yr", "us10y": "10 Yr", "us30y": "30 Yr"}


def http_get(url: str, accept: str = "*/*", timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8")


def mdy(s: str):
    try:
        return dt.datetime.strptime(s.strip(), "%m/%d/%Y").date()
    except ValueError:
        return None


def fetch_fred_api(series: str, key: str, since: dt.date):
    url = ("https://api.stlouisfed.org/fred/series/observations"
           f"?series_id={series}&file_type=json&observation_start={since}&api_key={key}")
    data = json.loads(http_get(url, "application/json"))
    return {as_date(o["date"]): num(o["value"]) for o in data.get("observations", [])
            if o.get("value") not in (".", None) and as_date(o["date"])}


def fetch_nasdaq(symbol: str, since: dt.date):
    url = (f"https://api.nasdaq.com/api/quote/{symbol}/historical"
           f"?assetclass=index&fromdate={since}&limit=9999")
    data = json.loads(http_get(url, "application/json"))
    rows = (((data or {}).get("data") or {}).get("tradesTable") or {}).get("rows") or []
    return {mdy(r["date"]): num(r["close"]) for r in rows if mdy(r.get("date", "")) and num(r.get("close"))}


def fetch_treasury(years):
    out = {k: {} for k in TREASURY_COL}
    for y in sorted(years):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
               f"daily-treasury-rates.csv/{y}/all?type=daily_treasury_yield_curve"
               f"&field_tdr_date_value={y}&page&_format=csv")
        for row in csv.DictReader(io.StringIO(http_get(url, "text/csv"))):
            d = mdy(row.get("Date", ""))
            for k, col in TREASURY_COL.items():
                v = num(row.get(col))
                if d and v is not None:
                    out[k][d] = v
    return out


def fetch_reference(fms: dict, warns: list):
    """返回 ({字段: {日期: 值}}, {字段: 来源名})"""
    ref, label = {}, {}
    if not fms:
        return ref, label
    since = min(fms) - dt.timedelta(days=10)
    key = os.environ.get("FRED_API_KEY", "").strip()
    for k in INDEX_KEYS:
        try:
            if key and k in FRED_SERIES:
                ref[k], label[k] = fetch_fred_api(FRED_SERIES[k], key, since), f"FRED {FRED_SERIES[k]}"
            elif k in NASDAQ_SYMBOL:
                ref[k], label[k] = fetch_nasdaq(NASDAQ_SYMBOL[k], since), f"Nasdaq {NASDAQ_SYMBOL[k]}"
        except Exception as e:
            warns.append(f"{k} 外部数据下载失败，本次跳过：{e}")
    if not key:
        warns.append("未设置 FRED_API_KEY：S&P500、Dow 不做外部核对，预测打分改用后续报告自身的 S&P 收盘")
    try:
        for k, v in fetch_treasury({d.year for d in fms} | {dt.date.today().year}).items():
            ref[k], label[k] = v, f"Treasury {TREASURY_COL[k]}"
    except Exception as e:
        warns.append(f"美国财政部收益率下载失败，本次跳过：{e}")
    return ref, label


def prev_value(series: dict, d: dt.date):
    earlier = [k for k in series if k < d]
    return series[max(earlier)] if earlier else None


def run_crosscheck(fms: dict, today: dt.date, ref: dict, label: dict):
    errs, warns, rows = [], [], []
    for d, fm in sorted(fms.items()):
        fresh = (today - d).days <= FRESH_DAYS
        idx = fm.get("indices") or {}
        for k in INDEX_KEYS:
            s = ref.get(k)
            if not s or d not in s:
                continue
            mine = num((idx.get(k) or {}).get("close"))
            if mine is None:
                continue
            r = s[d]
            diff = (mine / r - 1) * 100
            ok = abs(diff) <= INDEX_TOL_PCT
            msg_ch = ""
            ch = num((idx.get(k) or {}).get("chg_pct"))
            pv = prev_value(s, d)
            if ch is not None and pv:
                ref_ch = (r / pv - 1) * 100
                if abs(ch - ref_ch) > CHG_TOL_PP:
                    ok = False
                    msg_ch = f"；涨跌幅 {ch:+.2f}% vs 外部推算 {ref_ch:+.2f}%"
            rows.append([d, k, mine, r, label.get(k, ""), f"{diff:+.3f}%", "ok" if ok else "MISMATCH"])
            if not ok:
                m = f"美国 {d} {k}：报告 {mine} vs {label.get(k)} {r}（差 {diff:+.3f}%）{msg_ch}"
                (errs if fresh else warns).append(m)
        rates = fm.get("rates") or {}
        for k in RATE_KEYS:
            s = ref.get(k)
            if not s or d not in s:
                continue
            mine = num((rates.get(k) or {}).get("yield_pct"))
            if mine is None:
                continue
            r = s[d]
            ok = abs(mine - r) <= RATE_TOL_PP
            rows.append([d, k, mine, r, label.get(k, ""), f"{(mine - r) * 100:+.1f}bp", "ok" if ok else "WARN"])
            if not ok:
                warns.append(f"美国 {d} {k}：报告 {mine}% vs 财政部 {r}%（相差 >5bp，口径可能不同，请留意）")
    return errs, warns, rows


# ---------- 预测打分 ----------
def run_scoring(fms: dict, ref: dict):
    spx = ref.get("spx") or {}
    own = {d: num(((fm.get("indices") or {}).get("spx") or {}).get("close")) for d, fm in fms.items()}
    rows = []
    for d, fm in sorted(fms.items()):
        fc = fm.get("forecast") or {}
        p = {x: num(fc.get(x)) for x in ("base", "bull", "bear")}
        if any(v is None for v in p.values()):
            continue
        h = int(num(fc.get("horizon_trading_days")) or 3)
        thr = num(fc.get("threshold_pct")) or 1.0
        t_end = add_trading_days(d, h)
        if spx.get(d) and spx.get(t_end):
            start, end, src = spx[d], spx[t_end], "FRED"
        elif own.get(d) and own.get(t_end):
            start, end, src = own[d], own[t_end], "report"
        else:
            continue
        ret = (end / start - 1) * 100
        outcome = "bull" if ret > thr else "bear" if ret < -thr else "base"
        brier = sum((p[k] - (1.0 if k == outcome else 0.0)) ** 2 for k in p)
        top = max(p, key=p.get)
        rows.append({"us_trade_date": d, "p_base": p["base"], "p_bull": p["bull"], "p_bear": p["bear"],
                     "end_date": t_end, "spx_ret_pct": round(ret, 3), "outcome": outcome,
                     "brier": round(brier, 4), "top_pick_hit": int(top == outcome),
                     "confidence": fc.get("confidence"), "price_source": src})
    return rows


def write_scorecard(cross_rows, score_rows):
    SCORE_DIR.mkdir(exist_ok=True)
    with open(SCORE_DIR / "crosscheck.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["us_trade_date", "field", "report", "reference", "source", "diff", "result"])
        w.writerows(cross_rows)
    cols = ["us_trade_date", "p_base", "p_bull", "p_bear", "end_date", "spx_ret_pct",
            "outcome", "brier", "top_pick_hit", "confidence", "price_source"]
    with open(SCORE_DIR / "forecasts.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(score_rows)

    n = len(score_rows)
    lines = ["# 预测记分卡", "", "由 GitHub Actions 自动生成，勿手改。口径见 SCHEMA.md 的 forecast 部分。", ""]
    if n == 0:
        lines.append("暂无可打分的预测（需要目标日之后第 3 个交易日的 S&P 500 收盘）。")
    else:
        mb = sum(r["brier"] for r in score_rows) / n
        hit = sum(r["top_pick_hit"] for r in score_rows) / n
        freq = {k: sum(r["outcome"] == k for r in score_rows) / n for k in ("base", "bull", "bear")}
        clim = sum(sum((freq[k] - (1.0 if k == r["outcome"] else 0.0)) ** 2 for k in freq)
                   for r in score_rows) / n
        lines += [
            f"- 已打分样本：{n}",
            f"- 平均 Brier 分数：{mb:.3f}（越低越好；三档各 1/3 的瞎猜 = 0.667）",
            f"- 事后频率基准 Brier：{clim:.3f}（每天都报实际出现频率，属事后基准，只作参照）",
            f"- 最高概率那一档命中率：{hit:.0%}",
            f"- 实际结果分布：基准 {freq['base']:.0%} / 偏多 {freq['bull']:.0%} / 偏空 {freq['bear']:.0%}",
            "",
            "样本少于 60 时，以上数字波动很大，不要据此下结论。",
        ]
        if n >= 30:
            lines += ["", "## 校准（按报出的最高概率分组）", "", "| 报出概率 | 样本 | 实际命中 |", "|---|---|---|"]
            buckets = {}
            for r in score_rows:
                p = max(r["p_base"], r["p_bull"], r["p_bear"])
                b = min(int(p * 10), 9) / 10
                buckets.setdefault(b, []).append(r["top_pick_hit"])
            for b in sorted(buckets):
                v = buckets[b]
                lines.append(f"| {b:.1f}–{b + 0.1:.1f} | {len(v)} | {sum(v) / len(v):.0%} |")
    (ROOT / "SCORECARD.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------- Issue 通知 ----------
def gh_api(method, path, body=None):
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}{path}", method=method,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "null")


def open_issue(title: str, lines: list[str]):
    try:
        existing = gh_api("GET", "/issues?state=open&labels=auto-check&per_page=100")
        if existing is None:
            print(f"[本地运行，不开 Issue] {title}")
            return
        if any(i.get("title") == title for i in existing):
            return
        run = os.environ.get("GITHUB_SERVER_URL", "") + "/" + os.environ.get("GITHUB_REPOSITORY", "") \
            + "/actions/runs/" + os.environ.get("GITHUB_RUN_ID", "")
        body = "\n".join(f"- {x}" for x in lines) + f"\n\n检查记录：{run}\n\n修好后手动关闭此 Issue。"
        gh_api("POST", "/issues", {"title": title, "body": body, "labels": ["auto-check"]})
    except Exception as e:  # 通知失败不影响检查结果
        print(f"开 Issue 失败：{e}")


def close_resolved_issues():
    """缺报告的 Issue：所缺文件都已补上时自动关闭。"""
    try:
        issues = gh_api("GET", "/issues?state=open&labels=auto-check&per_page=100")
        if not issues:
            return
        have = {d for d, _ in report_files()}
        for i in issues:
            if not i.get("title", "").startswith("[缺报告]"):
                continue
            dates = {as_date(x) for x in re.findall(r"美国 (\d{4}-\d{2}-\d{2})", i.get("body") or "")}
            dates.discard(None)
            if dates and dates <= have:
                n = i["number"]
                gh_api("POST", f"/issues/{n}/comments",
                       {"body": "所缺报告已在仓库中，自动关闭。"})
                gh_api("PATCH", f"/issues/{n}", {"state": "closed", "state_reason": "completed"})
                print(f"已自动关闭 Issue #{n}")
    except Exception as e:
        print(f"自动关闭 Issue 失败：{e}")


# ---------- 主流程 ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["format", "daily", "sources"])
    ap.add_argument("--now", help="模拟当前时间（ISO，按北京时间理解），测试用")
    ap.add_argument("--no-fred", action="store_true", help="跳过外部数据核对（本地测试用）")
    a = ap.parse_args()

    now_bj = dt.datetime.fromisoformat(a.now).replace(tzinfo=BJ) if a.now else dt.datetime.now(BJ)
    if a.mode == "sources":  # 只测外部数据源是否可用
        w = []
        fake = {now_bj.date() - dt.timedelta(days=20): {}}
        ref, label = fetch_reference(fake, w)
        for k, v in ref.items():
            last = max(v) if v else None
            print(f"{k:6s} {label[k]:22s} {len(v):4d} 条，最新 {last} = {v.get(last)}")
        for x in w:
            print(f"警告：{x}")
        sys.exit(0 if ref else 1)
    errs, warns, fms = run_format()
    missing = []
    if a.mode == "daily":
        missing = run_presence(now_bj)
        ref, label = ({}, {}) if a.no_fred else fetch_reference(fms, warns)
        ce, cw, crow = run_crosscheck(fms, now_bj.date(), ref, label)
        errs += ce
        warns += cw
        write_scorecard(crow, run_scoring(fms, ref))

    for w in warns:
        print(f"警告：{w}")
    for e in missing + errs:
        print(f"错误：{e}")

    stamp = now_bj.strftime("%Y-%m-%d")
    close_resolved_issues()
    if missing:
        open_issue(f"[缺报告] 北京 {stamp} 检查：{len(missing)} 份未到", missing)
    if errs:
        open_issue(f"[数据/格式错误] 北京 {stamp} 检查：{len(errs)} 项", errs)
    if not (missing or errs):
        print(f"通过：{len(fms)} 份报告，{len(warns)} 条警告。")
    sys.exit(1 if (missing or errs) else 0)


if __name__ == "__main__":
    main()
