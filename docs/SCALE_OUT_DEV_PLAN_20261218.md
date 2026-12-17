# 分批止盈（Scale-Out）开发计划 —— 入场冻结 TP 梯形

> 状态：**开发计划草案（Dev Plan Draft）**，仅文档，无代码改动。
> 前置设计：`docs/SCALE_OUT_REDESIGN_20261218.md`（**本文件不改动该设计文档**，仅做计划与决策闭合）。
> 实现须另获执行授权（L3）；本项目为分析项目，未经授权不得改代码。

---

## 0. 元信息

| 项 | 值 |
|---|---|
| 目标模块 | `utils/trading_core.py`、`fx_trade_bot_utils_v1.py`、`fx_trade_bot_v685.py` |
| 开关 | `run.env: SCALE_OUT_ENABLED`（当前 = 0，默认关） |
| 依赖 | 现有 `scale_out_state_{account}.json` 记忆机制 |
| 本轮新增裁定 | **梯子永不归零，永远保留最小仓位** |

---

## 1. 目标

把分批止盈的触发档从"MC 日程快照绝对分位"改为"**入场冻结的 TP 距离梯形**"（`entry ± k·tp0`），
从结构上消除设计文档 §1 的 F1/F2/F3/F4，并在减仓时**保留最小仓位**，让残仓随趋势延续。

---

## 2. 决策闭合登记 / Decision Closure

| # | 决策 | 裁定 | 来源 |
|---|---|---|---|
| D1 | 锚点 | 入场冻结 `tp0` | 上轮 Owner |
| D2 | 比例 | 各 1/3 | 上轮 Owner |
| D3 | 递进 | 每轮最多一档 | 上轮 Owner |
| D4 | 交付 | 先设计文档 → 本开发计划 | 上轮 Owner |
| **D5** | **归零策略** | **不归零；永远保留最小仓位（LIVE=1u / DEMO=1000u）** | **本轮 Owner** |
| OPEN-1 | `tp0` 载体 | 订单 `clientExtensions` 标签（server-first），本地 state 兜底 | 本文件闭合 |
| OPEN-2 | 残仓策略 | 由 D5 闭合：残仓 = 最小仓位，由 trailing SL / TIME / ROTATION 出场 | 本文件闭合 |
| OPEN-3 | 全平冷却（F5） | **不适用**：scale-out 不再归零 → 无"平完即重开"；残仓走常规出场通道 | 本文件闭合 |
| OPEN-4 | `reduce_position` 冷却 | 不需要（部分减仓不改冷右手性；残余由常规通道处置） | 本文件闭合 |

> D5 的直接效果：scale-out 路径**不再产生全平**，F5 的循环前提自然消失。

---

## 3. 参数契约 / Parameter Contract

```
# 刻度（入场时冻结，永不跟随 dynamic_tp）
tp0_pips = |tp_price_placed − entry| / pip        # normal=30p, strong(MC≥62.5%)=60p

# 档位（k = 1,2,3）
long :  rung_k = entry + k · tp0_pips · pip
short:  rung_k = entry − k · tp0_pips · pip

# 各档减仓比例
frac = 1/3  （三档）

# 地板（不归零，D5）
MIN_LOT = MIN_LOT_LIVE(=1)  # LIVE
        or MIN_LOT_DEMO(=1000)  # DEMO
剩余仓位下限 = MIN_LOT
```

**减仓量公式（含地板）**

```
want_k = round(orig · frac)                 # 目标减仓量
room   = remaining − MIN_LOT                # 剩余不得低于地板
want_k = clamp(want_k, 0, room)             # 超地板部分不执行
if want_k <= 0: skip                        # 已在地板，跳过该档
```

- 效果：`orig=10000` → rung1/t2/t3 各减 3333 → 残仓 **1 unit**（≈1/3 的舍入天然贴地板）。
- `orig=9000` → 若纯按 1/3 会在 rung3 归零；地板 clamp 后残仓 = **1 unit**（LIVE）。
- **恒有残仓 ≥ MIN_LOT，永不为 0。**

---

## 4. 变更清单 / Change List

> 仅计划，未实施。行为均受 `SCALE_OUT_ENABLED` 门控；关闭时零行为变化。

### C1 `utils/trading_core.py`
- **改** `scale_out_targets(quantiles, side)` → 新签名 **`scale_out_targets(entry, tp0_pips, side, pip)`**：
  返回 `[(price_k, frac_k)]`，`price_k = entry ± k·tp0_pips·pip`，k∈{1,2,3}。
  不再读取 MC `quantiles`（消除 F2）。内部保留单调性/盈利侧断言（消除 F8）。
- **改** `reduce_position(...)`：新增 `min_lot` 参数；对 `units`/`fraction` 结果施加地板 clamp，
  保证 `remaining ≥ min_lot`（消除 D5 违规）。
- **保留** 常量 `SCALE_OUT_HALF_Q/REST_Q` 仅作文档遗留说明，不再用于定价（避免误用）。

### C2 `fx_trade_bot_utils_v1.py`（`DynamicPositionManager.update_all` L1449-1487）
- 传参从 `mc_quantiles_by_pair` 改为 `entry / tp0_pips / pip`（`tp0` 来自 state 或 tag）。
- ladder 逐档判定 **每轮最多一档**：取 `fired` 之外**最低未触发档**，命中即 `fired.add(k)` 并 `break`（消除 F3）。
- 递进校验：`k>1` 要求 `k−1 ∈ fired`（F3 兜底）。
- 减仓量按 §3 公式（含地板）；`reduce_position(instrument, units=want_k, min_lot=MIN_LOT)`。
- **删除** `_full_closed → continue` 分支语义（不再全平）；改为"残仓保留，交由常规出场"。
- 状态 schema 扩展：`{orig, side, tp0_pips, entry, fired, floor}`；写入加**文件锁**（消除 F7）。
- 比例以**实时持仓**重算（消除 F6）。

### C3 `fx_trade_bot_v685.py`（入场下单处 L3725-3760 / L4080-4130）
- 下单时把 `tp0_pips` 写入订单 `clientExtensions` 标签（如 `SO_TP0=30`），随 OANDA 服务端持久化（server-first）。
- 兜底：`DynamicPositionManager` 首见该 trade 时写入本地 state。

### C4 `run.env`
- 保持 `SCALE_OUT_ENABLED=0`（默认关）。
- 可选新增（默认值即当前语义，可不加）：`SCALE_OUT_MIN_LOT`、`SCALE_OUT_LADDER=1,2,3`、`SCALE_OUT_FRACTIONS=1/3,1/3,1/3`。

---

## 5. 分阶段实施 / Stages

> 每阶段独立可回滚；前阶段验收通过后方可进入下一阶段。

- **Stage A（单元层）**：实施 C1 + 单元测试。不改 Bot 接线，`SCALE_OUT_ENABLED=0`。
  产物：`utils/trading_core.py` 新签名 + 测试全绿。
- **Stage B（接线层）**：实施 C2 + C3。DEMO profile1 上 `dry_run` 观察一整天，
  核对日志档位 = `entry ± k·tp0`、每轮最多一档、残仓 ≥ 地板。
- **Stage C（实盘验证）**：DEMO 单 profile 打开开关跑 N 天 → 指标通过 → LIVE 放行。
  恢复 LIVE 前须走"备份→对齐→等待授权→切换"（沿用既有约定）。

---

## 6. 测试计划 / Test Plan

| 类型 | 用例 |
|---|---|
| 单元 | `scale_out_targets`：long/short 档位 = `entry±k·tp0·pip`；单调递增；全在盈利侧 |
| 单元 | `reduce_position`：地板 clamp — `orig=9000` 三档后残仓 = MIN_LOT；`orig=10000` 残仓 = 1u |
| 单元 | 递进：`k>1` 未满足 `k−1∈fired` → 跳过 |
| 集成 | 单周期内价格跨过 3 档 → **仅 1 档触发**（D3） |
| 集成 | 多轮推进 → rung1→rung2→rung3 分属不同轮次 |
| 回归 | `SCALE_OUT_ENABLED=0` → 与现状零差异 |
| 回归 | 残仓 ≥ MIN_LOT 恒成立；无任何 scale-out 全平 |

---

## 7. 验收标准 / Acceptance

1. 档位公式 = `entry ± k·tp0·pip`，且始终落在盈利侧（`profit_pips > 0`）。
2. 任一持仓周期内，rung1/2/3 **分属不同轮次**触发；单轮内不出现多档连触。
3. **减仓后残仓恒 ≥ MIN_LOT（LIVE=1u / DEMO=1000u），绝不为 0。**
4. `scale_out_state_{account}.json` 的 `fired` 单调递增、跨进程可恢复、有文件锁。
5. 减仓走 REDUCE_ONLY，残仓 SL/TP 保持不变。
6. 日志含 `🪜 SCALE-OUT <pair> #<tid>: price=.. crosses band<k>=.. reduce ..u of ..u left` 及来源标记。
7. `SCALE_OUT_ENABLED=0` 时行为与现状一致。

---

## 8. 上线与回滚 / Rollout & Rollback

- **开关**：`run.env: SCALE_OUT_ENABLED`（0/1）。默认关。
- **回滚**：置 `SCALE_OUT_ENABLED=0`（下一 cron 生效，无需重启）；必要时清 `logs/scale_out_state_*.json`。
- **残留物**：state 文件无副作用，可留。

---

## 9. 授权边界 / 未决

- 本文件 = **计划**，不含代码；实现需 L3 明确授权，且按 Stage A→B→C 逐级放行。

### 9.1 决策定案（Owner 已照准 PRIOR）

| # | 议题 | 定案 | 理由 |
|---|---|---|---|
| U1 | `tp0` 标签命名 | **`SO_TP0=<pips>`** | 带命名空间前缀，避免与既有 clientExtensions tag 冲突；长度在 OANDA 上限内 |
| U2 | strong 档（tp0=60p）的 k | **保持 k=1,2,3 统一**（60/120/180p） | strong 下 rung3 多数不触发 → 残仓自然续持，正合"中长线"意图；不引入 strong 专属曲线，保简约 |
| U3 | 地板残仓是否占槽位 | **参与** ROTATION / MAX_HOLD 计数 | 由既有逻辑自然处置，不新增特例 |

> U1–U3 已照准（2026-12-18）。§9 全部闭合，进入 Stage A 授权讨论（见 §10）。

---

## 10. Stage A 授权请求 / Authorization Request

> 请求类型：**L3 执行实现授权**，范围**仅限 Stage A**。
> **本请求 ≠ 已获批准**——须 Owner 明确放行后方可动手；未放行前不改任何代码。

### 10.1 请求范围（IN SCOPE）
- **仅** `utils/trading_core.py`：
  - `scale_out_targets` 重写为 `scale_out_targets(entry, tp0_pips, side, pip)`，
    返回 `[(price_k, frac_k)]`（k=1,2,3），`price_k = entry ± k·tp0_pips·pip`。
  - `reduce_position` 新增关键字参数 `min_lot`，施加地板 clamp（`remaining ≥ min_lot`）。
- **新建**单元测试：`tests/test_scale_out_ladder.py`（当前无任何 scale-out 测试）。
- **交付**：Stage A 完成报告（变更清单 + 证据 + 逐条验收）。

### 10.2 明确不碰（OUT OF SCOPE）
- `fx_trade_bot_utils_v1.py` / `fx_trade_bot_v685.py` / `run.env` —— 一律不动。
- MC 生成、ROTATION、DIRECTION-FLIP、SL/TP 距离策略 —— 不动。
- `SCALE_OUT_ENABLED` 保持 **0**。

### 10.3 调用面核实（授权前已确认）
- `scale_out_targets` 唯一调用点：`fx_trade_bot_utils_v1.py:1452`（Stage B 才更新）。
- `reduce_position` 唯一调用点：`fx_trade_bot_utils_v1.py:1479`（Stage B 才更新）。
- 二者均在 `_scale_out_on`（= `SCALE_OUT_ENABLED=1` 且 `mc_quantiles_by_pair` 非空）分支内。
- **过渡期硬前提**：Stage A 完成、Stage B 未完成期间，`SCALE_OUT_ENABLED` **必须保持 0**；
  否则旧调用点会因签名变更在运行时 TypeError。
- `MIN_LOT` 定义在 Bot 层（`fx_trade_bot_v685.py:1575-1576`，取 `MIN_LOT_LIVE=1`/`MIN_LOT_DEMO=1000`），
  **不在** `trading_core.py`；故 `min_lot` 必须由调用方传入，`trading_core` 不自取常量。

### 10.4 验收证据（Stage A 完成判据）
- `python -m pytest tests/test_scale_out_ladder.py -q` **全绿**。
- 用例覆盖开发计划 §6 的单元行：档位公式、单调性、盈利侧、地板 clamp
  （`orig=9000 → 残仓 = min_lot`；`orig=10000, min_lot=1 → 残仓 = 1u`）。
- `git diff --stat` 仅含 `utils/trading_core.py` + 新增测试文件。

### 10.5 回滚
- 还原 `utils/trading_core.py` 两函数原实现；删除测试文件。
- 因 `SCALE_OUT_ENABLED=0`，全程无运行时影响。

### 10.6 待 Owner 明确
- **A1**：是否允许**新建** `tests/test_scale_out_ladder.py`？
- **A2**：`reduce_position` 的 `min_lot` 取 **默认值 1（安全地板，调用方 Stage B 覆盖）** 还是 **强制必传**？
  （PRIOR 建议：默认 `min_lot: int = 1`，调用方显式覆盖；`trading_core` 不引入 env 依赖。）
