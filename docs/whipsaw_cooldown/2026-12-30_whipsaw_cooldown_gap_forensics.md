# Whipsaw close→reopen 跨轮冷却缺口取证报告（方案3，严格只读）

- **取证窗口**：2026-12-25（whipsaw 修复上线日） → 2026-12-30
- **目标**：统计所有「同一 pair，平仓完成后 4 小时内再次新开仓」的实例，打 A/B 标签，输出 exit_reason 分布
- **动作性质**：**全程只读**。未修改任何代码 / 参数 / run.env / crontab，未重启 bot，未触发任何 OANDA 下单 / 平仓调用
- **数据源**：6 个账户**各自独立**的单账户日志（`logs/bot_fcv2_p*.pre_stageF_20261230.log`、`logs/bot_fcv2_p*_livelog*.log`、`logs/bot_fcv2_p*.log`）
  - 说明：`logs/fx_bot_YYYYMMDD.log` 为 6 账户交错汇总日志，**不用于账户级归因**（会误报，见 §6）

---

## 1. 原始实例清单（close→reopen，含 A/B 标签）

**结论前置**：窗口内 **close→reopen(<240min) 实例 = 0**。
下表列出窗口内**所有** close→下一次同账户同 pair reopen 的实测间隔（`gap` 为分钟）。**全部 gap ≥ 240.3min**，故无一条落在 <4h 阈值内 → **A 类（真实 whipsaw）= 0 条**。

> A/B 标签规则：
> - **A（真实 whipsaw，需冷却）**：gap < 240min，由瞬时噪声/评分翻转导致，短时间内**原方向**重开。
> - **B（合法重入）**：gap ≥ 240min，或方向发生真实改变（含 DIRECTION_FLIP，见红线1）。
> - 下表中全部为 **B**。

| # | 账户 | pair | close_time (SGT) | reopen_time (SGT) | gap(min) | exit_reason | close_dir | reopen_dir | close P&L | 标签 |
|---|------|------|------------------|-------------------|----------|-------------|-----------|------------|-----------|------|
| 1 | DEMO p1 (…-001) | AUD_USD | 2026-12-28 08:01:32 | 2026-12-28 12:16:11 | 254.7 | TIME_EXPIRY | SHORT | SELL | -18.7p | B |
| 2 | DEMO p1 | AUD_JPY | 2026-12-28 08:01:44 | 2026-12-28 21:16:37 | 794.9 | TIME_EXPIRY | SHORT | SELL | -56.4p | B |
| 3 | DEMO p1 | EUR_JPY | 2026-12-28 08:01:50 | 2026-12-29 06:16:00 | 1334.2 | TIME_EXPIRY | SHORT | SELL | -57.8p | B |
| 4 | DEMO p1 | GBP_JPY | 2026-12-28 08:01:55 | 2026-12-29 17:01:04 | 1979.2 | TIME_EXPIRY | SHORT | SELL | -59.3p | B |
| 5 | DEMO p1 | GBP_USD | 2026-12-28 08:02:16 | 2026-12-28 12:16:13 | 253.9 | TIME_EXPIRY | SHORT | SELL | +6.3p | B |
| 6 | DEMO p1 | GBP_JPY | 2026-12-28 08:15:44 | 2026-12-29 17:01:04 | 1965.3 | TIME_EXPIRY | SHORT | SELL | -69.4p | B |
| 7 | DEMO p2 (…-002) | AUD_USD | 2026-12-28 08:01:06 | 2026-12-28 12:01:49 | 240.7 | TIME_EXPIRY | SHORT | SELL | -19.7p | B |
| 8 | DEMO p2 | EUR_JPY | 2026-12-28 08:01:13 | 2026-12-28 12:46:03 | 284.8 | TIME_EXPIRY | SHORT | SELL | -57.4p | B |
| 9 | DEMO p3 (…-003) | AUD_USD | 2026-12-28 08:00:46 | 2026-12-28 12:01:26 | 240.7 | TIME_EXPIRY | SHORT | SELL | -16.6p | B |
| 10 | DEMO p3 | AUD_JPY | 2026-12-28 08:01:26 | 2026-12-28 21:16:03 | 794.6 | TIME_EXPIRY | SHORT | SELL | -42.2p | B |
| 11 | DEMO p3 | EUR_JPY | 2026-12-28 08:01:29 | 2026-12-29 06:16:04 | 1334.6 | TIME_EXPIRY | SHORT | SELL | -6.2p | B |
| 12 | DEMO p3 | GBP_JPY | 2026-12-28 08:01:31 | 2026-12-29 17:01:05 | 1979.6 | TIME_EXPIRY | SHORT | SELL | -68.9p | B |
| 13 | DEMO p3 | GBP_USD | 2026-12-28 08:02:23 | 2026-12-28 12:16:34 | 254.2 | TIME_EXPIRY | SHORT | SELL | +3.8p | B |
| 14 | DEMO p4 (…-004) | AUD_USD | 2026-12-28 08:00:53 | 2026-12-28 12:01:10 | **240.3** | TIME_EXPIRY | SHORT | SELL | -18.6p | B |
| 15 | DEMO p4 | EUR_JPY | 2026-12-28 08:01:04 | 2026-12-28 12:45:56 | 284.9 | TIME_EXPIRY | SHORT | SELL | -41.0p | B |
| 16 | DEMO p4 | GBP_JPY | 2026-12-28 08:01:29 | 2026-12-28 12:45:57 | 284.5 | TIME_EXPIRY | SHORT | SELL | -55.1p | B |
| 17 | LIVE p2 (…-002) | AUD_USD | 2026-12-28 08:00:44 | 2026-12-28 12:01:36 | 240.9 | TIME_EXPIRY | SHORT | SELL | -18.8p | B |
| 18 | LIVE p2 | EUR_JPY | 2026-12-28 08:00:52 | 2026-12-28 12:45:59 | 285.1 | TIME_EXPIRY | SHORT | SELL | -59.9p | B |
| 19 | LIVE p3 (…-003) | AUD_USD | 2026-12-28 08:00:42 | 2026-12-28 12:01:00 | **240.3** | TIME_EXPIRY | SHORT | SELL | -16.8p | B |
| 20 | LIVE p3 | AUD_JPY | 2026-12-28 08:00:46 | 2026-12-28 21:16:01 | 795.2 | TIME_EXPIRY | SHORT | SELL | -44.0p | B |
| 21 | LIVE p3 | EUR_JPY | 2026-12-28 08:00:48 | 2026-12-29 06:15:51 | 1335.0 | TIME_EXPIRY | SHORT | SELL | -8.1p | B |
| 22 | LIVE p3 | EUR_USD | 2026-12-28 08:00:53 | 2026-12-29 09:30:53 | 1530.0 | TIME_EXPIRY | SHORT | SELL | -18.3p | B |
| 23 | LIVE p3 | GBP_USD | 2026-12-28 08:00:57 | 2026-12-28 12:15:48 | 254.8 | TIME_EXPIRY | SHORT | SELL | -21.5p | B |

**最小间隔 = 240.3 min**（DEMO p4 AUD_USD #14、LIVE p3 AUD_USD #19）——**恰好卡在 POST-EXIT LOCK 4.0h 边界**。
- 现场证据（DEMO p4）：`AUD_USD TIME EXIT #6039 held 544.0 bars >= max_hold=384` → `CLOSE_FULL profit=-18.6p TIME_EXPIRY` → `❄️ POST-EXIT LOCK: AUD_USD blocked for 4.0h (re-entry allowed after 04:00 UTC)`，重开于 `2026-12-28 12:01:10`。
- 即：**冷却锁在窗口内完全生效**，把重开时间精确顶到 4h 边界，无一条穿透。

---

## 2. exit_reason 汇总统计表

窗口内 6 账户合计 **46 次平仓**（DEMO p1=8 / p2=9 / p3=7 / p4=6；LIVE p2=9 / p3=7），**全部为 `TIME_EXPIRY`**。

| exit_reason | total close→reopen (<4h) | avg interval | A类(whipsaw) | B类 | 估算总来回摩擦损耗 |
|---|---|---|---|---|---|
| TIME_EXPIRY | **0** | n/a（无 <4h 实例；全量最小 240.3min） | **0** | 23 | 见 §3 说明 |
| TP | 0 | — | 0 | 0 | — |
| SL | 0 | — | 0 | 0 | — |
| DIRECTION_FLIP | 0（且按红线1永恒豁免） | — | **0（从来不算 A）** | — | — |
| REBALANCE | 0 | — | 0 | 0 | — |
| SCORE_DROP | 0 | — | 0 | 0 | — |
| MC_SHIFT | 0 | — | 0 | 0 | — |
| MAX_DRAWDOWN | 0 | — | 0 | 0 | — |
| OTHER | 0 | — | 0 | 0 | — |
| **合计** | **0** | — | **0** | **23** | — |

补充事实：
- 窗口内**无 fresh TP 平仓、无 fresh SL 平仓**（11 月遗留老单的 stale TP/SL 日志为启动期重复扫描，已排除）。
- 窗口内**未见 DIRECTION_FLIP 平仓**；即便出现，按红线1 **永远豁免，不得计为 whipsaw**。
- 所有平仓均为 `MAX_HOLD_BARS=384` 强制时间退出，属"到点轮换"而非"信号翻转"，**不具备 whipsaw 的成因特征**。

---

## 3. A/B 分类说明 + P&L / 摩擦损耗

- **A 类（真实 whipsaw）= 0**：无一条 gap < 240min。所有重开都在 4h 冷却锁边界或之后。
- **B 类（合法重入）= 23**：清一色 `SHORT→SELL` 同向重开，且间隔 ≥240min——是市场在冷却窗后重新给出**稳定同向信号**，属合法重入。**不应被额外锁死**。
- **P&L（配对平仓侧）**：上表 23 条配对中的平仓 P&L 合计 ≈ **-764.6p**（DEMO p1 -255.3 / p2 -77.1 / p3 -130.1 / p4 -114.7；LIVE p2 -78.7 / p3 -108.7）。该亏损来自 `TIME_EXPIRY` 强制时间退出（持仓横盘到 max_hold），**与 whipsaw 无关**，不是"来回磨损"。
- **来回摩擦损耗（点差+滑点）**：**无法从现有日志量化**——OPEN 行不含 spread 字段，close 行只有 P&L，无逐笔点差快照。故本报告**不给摩擦估算数值**，仅标注为「数据不可得」。如需，需补 OPEN 侧点差埋点（属代码改动，超出本次只读范围）。

---

## 4. 一句话结论

> 在 2026-12-25 → 2026-12-30 窗口内，**快速来回（close→reopen < 4h）几乎不存在——6 账户合计 0 条**；全部平仓均为 `TIME_EXPIRY` 到点轮换，重开间隔最小 240.3 分钟（正好卡在 POST-EXIT LOCK 4h 边界），说明 12-25 修复的冷却锁在该窗口**完全生效、未被穿透**，未暴露 whipsaw 冷却缺口。

---

## 5. 两条红线（本报告严格遵守）

1. **DIRECTION_FLIP（反手）永远豁免**：反手是原子化"平旧开反"，属市场真实反转响应，**本报告不计为 whipsaw**（且窗口内亦未出现）。
2. **本取证与 12-30 零单事件完全独立**：12-30 零单根因是**外部持仓 + 币种桶饱和（S3 敞口仲裁）**；冷却锁只管 close→reopen，管不到全新 pair 的首次入场。二者机制不同，**不得混为一谈**。

---

## 6. 免责声明 / 方法学备注

- **本次取证没有修改任何代码、参数、run.env、cron，没有重启 bot，没有触发任何交易执行。全程只读。**
- **方法学修正**：初版按 `logs/fx_bot_20261228.log`（6 账户交错汇总）归因，曾误报 3 条 close→reopen；经 `15806-15808` 行现场证据（`AUD_USD/GBP_JPY/EUR_JPY IN POST-EXIT LOCK … SKIP` 与 profile4 同时 `✅ OPEN USD_JPY`）确认为**跨账户交错**导致，改用**单账户独立日志**后确认真实实例为 0。
- 本报告不包含任何修复/建议动作；如需针对 whipsaw 边界做加固，另行立项。
