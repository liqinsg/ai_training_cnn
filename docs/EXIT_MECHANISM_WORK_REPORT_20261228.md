# 退出机制工作报告 — TIME_EXPIRY 关闭与槽位释放路径澄清

- 日期：2026-12-28
- 范围：`run.env` / `fx_trade_bot_utils_v1.py` / `fx_trade_bot_v685.py`
- 提交：`601213d` — *exit: disable age-based TIME_EXPIRY; slot release via ROTATION / DIRECTION_FLIP only*
- 关联：`docs/whipsaw_cooldown/WHIPSAW_FIX_WORK_REPORT_20261225.md`（第九章曾预警 MAX_HOLD_BARS「到期即平」风险）

---

## 1. 触发事件

2026-12-28 08:00（SGT）LIVE 账户在约 15 秒内被一次性平掉 7 笔仓位，Owner 反馈：

> 「怎么把我的仓位全平了？不是说当 max 仓位才平要进场的仓吗？不能全平啊！！！」

Owner 的预期是：机器人**只在满仓、需要为待进场候选腾位时**才平掉某一仓，而不是全平。

## 2. 事实与证据

### 2.1 平仓清单（profile3 LIVE，账户 `001-003-21515688-003`）

bot 日志 `logs/bot_fcv2_p3_live.log`（L133132–L133171）逐笔记录，全部 `reason=TIME_EXPIRY`：

| 时间(SGT) | 合约 | trade_id | held bars | profit | 关单价 |
|---|---|---|---|---|---|
| 08:00:42 | AUD_USD | #1994 | 543.0 | -16.8p | 0.65081 |
| 08:00:46 | AUD_JPY | #1998 | 540.0 | -44.0p | 105.386 |
| 08:00:48 | EUR_JPY | #1981 | 614.0 | -8.1p | 173.223 |
| 08:00:49 | GBP_JPY | #1986 | 568.0 | -69.4p | 207.035 |
| 08:00:51 | USD_JPY | #2003 | 415.0 | -2.1p | 161.916 |
| 08:00:53 | EUR_USD | #1961 | 652.0 | -18.3p | 1.06976 |
| 08:00:57 | GBP_USD | #1965 | 640.0 | -21.5p | 1.27858 |

日志原文形如：

```
⏰ TIME EXIT AUD_USD #1994: held 543.0 bars >= max_hold=384
🚪 EXIT_DECISION: CLOSE_FULL pair=AUD_USD oanda=AUD_USD side=short profit=-16.8p reason=TIME_EXPIRY
📤 CLOSE AUD_USD → TIME_EXPIRY | held 543.0 bars >= max_hold=384
```

### 2.2 与 Owner 截图的对照

截图成交 ticket 2016 / 2020 / 2024 / 2028 / 2032 / 2036 / 2040 一一对应上述 7 笔（`exit_audit_20261228.jsonl` 的 `closing_tx_ids`）。价格、账户均吻合，确认截图即本次批次。

### 2.3 关键反证：当时**并未满仓**

同一轮日志：

```
🔍 MAX_OPEN EARLY-GATE: 7/10 owned positions → proceed
```

即 `MAX_OPEN=10`，实际仅持 7 仓，**没有任何腾位需求**，却仍被全平 → 说明这不是「满仓腾位」，而是另一套逻辑。

### 2.4 审计层的盲区

`logs/exit_audit_20261228.jsonl` 当日 45 条记录 `exit_reason` 全为 `ACTIVE`。审计把 TIME_EXPIRY / DIRECTION_FLIP / REBALANCE 一律归入 `ACTIVE`，无法细分，必须靠 bot 日志交叉确认。

### 2.5 非首次

`logs/bot_fcv2_p3_live.log` 中早在此前即有同类批量 TIME_EXIT（12-16 / 12-21 / 12-22），证明这是**长期既有行为**，非本次改动引入。

## 3. 根因

`DynamicPositionManager.update_all()`（`fx_trade_bot_utils_v1.py`）中：

```python
if bars_held >= self.max_hold:   # 原实现
    ... reason_code = TIME_EXPIRY  # 无条件全平
```

`MAX_HOLD_BARS=384`（`run.env`）→ 384 × 15m ≈ 96h ≈ 4 天。**任何持仓只要达到该时长即被无条件全平**，不看信号、不看是否满仓、不看是否有候补。上述 7 笔因开仓时点相近、同时跨过 384 bars 门槛，故在同一轮被一起扫掉——表现为「一键全平」。

其原始设计意图（`run.env` 注释）是「让占满的 MAX_OPEN 槽位能被系统性释放（方案 C2）」，即**腾位**；但实现为「到点即平」，与 Owner 的预期（满仓 + 有待进场候选才腾位）根本不同。

## 4. 决策

Owner 裁定：

1. **关闭「到期即平」**——`MAX_HOLD_BARS` 不作为平仓触发条件。
2. 「老仓」的语义**不是**因年龄被平，而是**在 MAX_OPEN 不够时去芜存菁**（保留更优、淘汰更弱）。
3. **反向平仓（DIRECTION_FLIP）也可释放槽位**。
4. ROTATION 的「候选需明显更强」阈值 `ROTATION_DELTA=25` **保留**。

## 5. 改动清单

| 文件 | 位置 | 改动 |
|---|---|---|
| `run.env` | 4b 段 | `MAX_HOLD_BARS=384` → `MAX_HOLD_BARS=0`（0/负值=禁用），并更新注释说明历史与裁定 |
| `fx_trade_bot_utils_v1.py` | `update_all()` | 触发条件改为 `if self.max_hold > 0 and bars_held >= self.max_hold:`，`max_hold<=0` 时整段跳过 |
| `fx_trade_bot_utils_v1.py` | HOLD 日志 | 到期值显示：禁用时打印 `bars_held=N/off`（原为 `/0`，易误读） |
| `fx_trade_bot_v685.py` | `MAX_HOLD_BARS` 读取处 | 注释更新；启动日志禁用时打印 `MAX_HOLD_BARS: 0 (DISABLED — 到期强平关闭)` |

未改动：TP/SL 几何、ROTATION 参数、`MAX_OPEN`/`MAX_ENTRIES`、DIRECTION_FLIP 逻辑。

## 6. 验证

- `python -m py_compile fx_trade_bot_v685.py fx_trade_bot_utils_v1.py` → OK
- 定向测试：`test_scale_out_manager / test_post_exit_lock / test_short_exit_cooldown / test_scale_out_ladder` → **62 passed**
- 全量（排除 e2e / integration / risk_control）→ **32 failed, 481 passed**，与改动前基线完全一致（失败均在 `test_unified_profiles / dry_run_gate / config_resolution` 等既有用例）→ **无新增回归**
- 影响面：`git diff --stat` 仅 3 文件 +22 / -7

## 7. 改动后机制现状

持仓平仓/腾位只余以下路径：

| 路径 | 触发条件 | 行为 | 是否腾位 |
|---|---|---|---|
| **TP / SL** | 券商挂单或分批止盈 | 正常止盈止损 | 是 |
| **ROTATION**（方案 C1） | `open_pos_count >= MAX_OPEN`（满仓）且存在**未持仓**候选 FINAL ≥ 最弱持仓 + 25 | 平掉**最弱**一仓（`REBALANCE`），本轮最多 1 个 | 是 |
| **DIRECTION_FLIP** | 持仓遇反向信号 | 平原仓并反向开新仓，一进一出 | 是 |
| ~~TIME_EXPIRY~~ | ~~bars ≥ MAX_HOLD_BARS~~ | **已禁用** | — |

关键点：

- **年龄不再是淘汰依据**，评分（FINAL）才是；年龄仅用于保护新仓（`ROTATION_MIN_HOLD_BARS=8`）。
- ROTATION 只在**满仓**时动作；不满仓、或无更强候选 → 不动（符合「没候选就不动」）。
- DIRECTION_FLIP 在 [`_flip_exec_plan`](fx_trade_bot_v685.py) 中已将「一进一出」计入已释放槽位，不会被 `MAX_OPEN` 卡住。
- 代码中「TIME_EXPIRY 后 4h 冷却 / 平后不重开」等保护仍保留，但不再触发（无害）。

## 8. 遗留与观察

- 关闭后，若某仓长期既不触 TP/SL、也无更强候选轮换、也无反向信号，将**长期持有**。此为预期效果，但需纳入后续监控。
- 审计层 `exit_reason` 仍把主动平仓统一记为 `ACTIVE`，建议后续细分（`ROTATION` / `FLIP` / `TIME_EXPIRY`）以便复盘；本次未做，避免范围外改动。
- 生效时间：cron 每 15 分钟读取 `run.env`，改动在下一次运行自动生效，无需重启服务。
