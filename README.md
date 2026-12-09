# US Market Daily

美股盘后复盘日报存档。ChatGPT 定时任务每周二至周六北京时间 09:00 生成报告并写入本仓库；GitHub Actions 自动检查、核对和打分。

## 目录

| 路径 | 内容 | 谁写 |
|---|---|---|
| `reports/YYYY/YYYY-MM-DD.md` | 日报，文件名＝美国交易日 | ChatGPT |
| `PROMPT.md` | ChatGPT 定时任务指令（改指令先改这里） | 人工 |
| `SCHEMA.md` | 数据块字段和模板 | 人工 |
| `calendar/nyse.json` | NYSE 休市和提前收市日历 | 人工，每年核对一次 |
| `scripts/check.py` | 检查脚本 | 人工 |
| `SCORECARD.md`、`scorecard/` | 预测记分卡、FRED 核对记录 | Actions 自动 |

## 自动检查

- **每次提交报告**：格式、日期逻辑（文件名／数据块／标题／北京推送日是否一致）、是否非交易日、概率合计、是否与前一份报告收盘完全相同。
- **北京时间周二至周六 11:17**：最近 7 天应到的报告是否到齐；拿外部数据核对报告数字（指数：FRED 官方 API，需在仓库 Secrets 设 `FRED_API_KEY`，没设时只用 Nasdaq 官网核对 Nasdaq Composite 和 Nasdaq 100；美债 2Y/10Y/30Y：美国财政部官网）；更新预测记分卡。
- **手动测数据源**：Actions → check → Run workflow，mode 填 `sources`。
- 有问题会开一个带 `auto-check` 标签的 Issue，GitHub 发邮件通知。修好后手动关闭。

外部数据有时要到美国次日才更新，所以外部核对可能晚一到两天，不影响当天的格式检查。

## 注意

报告由 AI 生成，数字以 FRED、交易所和美国财政部等原始来源为准。本仓库不构成投资建议。
