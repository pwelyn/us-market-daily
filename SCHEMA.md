# 报告文件格式

每份报告一个文件：`reports/YYYY/YYYY-MM-DD.md`，文件名用**美国交易日**，不用北京日期。

文件 = 开头的数据块（YAML，`---` 包裹）+ 完整中文报告正文。数据块里的数字必须和正文一致。

## 规则

- 没有可靠数据的字段写 `null`，不要删字段，不要编数字。
- `chg_pct` 是百分比数值：跌 0.35% 写 `-0.35`，不写 `-0.35%`，也不写 `-0.0035`。
- 收益率 `yield_pct` 写 `4.12` 表示 4.12%；`chg_bp` 写基点。
- 指数的 `asof` 必须是目标交易日，收盘＝常规时段 16:00 ET 官方收盘（提前收市日为 13:00 ET）。
- `forecast` 概率用小数，三项合计 1.00。
- `status`：`normal` 或 `early_close`。

## forecast 口径（用于事后打分）

- `horizon_trading_days: 3`：从目标交易日收盘起，往后数 3 个交易日的 S&P 500 收盘。
- `threshold_pct: 1.0`：
  - 基准 `base`：3 个交易日后 S&P 500 涨跌在 ±1% 以内
  - 偏多 `bull`：涨幅 > +1%
  - 偏空 `bear`：跌幅 > −1%
- 打分优先用 FRED 的 S&P 500 收盘；没设 FRED_API_KEY 时用后续报告里的 S&P 收盘（记分卡 price_source 列会标明）。

## 模板

```yaml
---
schema: 1
us_trade_date: 2026-12-09
bj_push: "2026-12-10 09:00"
status: normal
indices:
  spx:  {close: null, chg_pct: null, asof: "2026-12-09 16:00 ET", source: ""}
  dji:  {close: null, chg_pct: null, asof: "2026-12-09 16:00 ET", source: ""}
  ixic: {close: null, chg_pct: null, asof: "2026-12-09 16:00 ET", source: ""}
  ndx:  {close: null, chg_pct: null, asof: "2026-12-09 16:00 ET", source: ""}
  rut:  {close: null, chg_pct: null, asof: "2026-12-09 16:00 ET", source: ""}
breadth:
  nyse_adv: null
  nyse_dec: null
  nasdaq_adv: null
  nasdaq_dec: null
  nyse_new_highs: null
  nyse_new_lows: null
rates:
  us2y:  {yield_pct: null, chg_bp: null, asof: "", source: ""}
  us10y: {yield_pct: null, chg_bp: null, asof: "", source: ""}
  us30y: {yield_pct: null, chg_bp: null, asof: "", source: ""}
  bond_market_closed: false
dxy:  {level: null, chg_pct: null, asof: "", source: ""}
gold: {price: null, chg_pct: null, instrument: "spot", asof: "", source: ""}
wti:  {price: null, chg_pct: null, asof: "", source: ""}
after_close:
  window: "16:00–20:00 ET"
  notes: []
forecast:
  horizon_trading_days: 3
  threshold_pct: 1.0
  base: 0.50
  bull: 0.25
  bear: 0.25
  confidence: medium
  bull_trigger: ""
  bear_trigger: ""
key_levels:
  spx_support: []
  spx_resistance: []
  ndx_support: []
  ndx_resistance: []
data_gaps: []
---

# 美股盘后复盘｜美国2026年12月09日（交易日）

北京时间2026年12月10日09:00推送

（以下为完整报告正文）
```
