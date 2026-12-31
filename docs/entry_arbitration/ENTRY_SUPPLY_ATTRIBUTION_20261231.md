# 入场供给归因报告（实际成交 vs 被拦候选）

- 生成日期：2026-12-31
- 窗口：`2026-12-29 01:30:54 UTC` → `2026-12-31 00:16:06 UTC`（§8 入场审计的实际覆盖区间，全量 1596 条记录）
- 数据源（4 档合并统计）：
  - [entry_arbitration_pf-a_trend-focused.jsonl](../../logs/entry_arbitration_pf-a_trend-focused.jsonl)（PF-A，纯 DEMO）
  - [entry_arbitration_pf-b_balanced.jsonl](../../logs/entry_arbitration_pf-b_balanced.jsonl)（PF-B，**DEMO + LIVE 混合文件**，live 403 条 / account `001-003-21515688-002`）
  - [entry_arbitration_pf-c_conservative.jsonl](../../logs/entry_arbitration_pf-c_conservative.jsonl)（PF-C，**DEMO + LIVE 混合文件**，live 33 条 / account `001-003-21515688-003`）
  - [entry_arbitration_pf-d_structure_d-gate_g-a.jsonl](../../logs/entry_arbitration_pf-d_structure_d-gate_g-a.jsonl)（PF-D，纯 DEMO）
- 口径：按记录级（每行一条候选）统计，**未去重**；按 `(snapshot_run_id, pair, direction)` 去重后为 1525 条，结论不变。
- 环境分布：`demo 1127 / live 436 / 无 env 字段 33`（早期记录尚无 env 字段）；`live` 中 403 条在 PF-B、33 条在 PF-C。
- 性质：只读分析，未改动任何代码 / 配置 / 运行状态。

---

## 0. 结论摘要

1. 窗口内四档机器人共产生 **1596 条入场候选**，其中 **final ≥ 60 的高分候选 1243 条（78%）**，而**实际成交仅 4 笔**。
2. 高分候选的最大消耗点是 **`CCY_BUCKET`（单币种桶上限 `MAX_PER_CURRENCY=3`）＝ 984 条**，其次是 `CCY_DIR_CONFLICT`（外部仓方向冲突）＝ 102 条、`PERSIST_BARS_NOT_MET`（S2 持久化）＝ 81 条。
3. 被浪费的高分供给**高度集中在 3 个同向 SELL**：`EUR_USD`(477) / `GBP_USD`(304) / `AUD_JPY`(188)——都共享 USD / JPY 腿（SELL 即**做多 USD 和 JPY**，即做空 EUR/GBP/AUD）。**问题不是"没有信号"，而是"宇宙太窄 + 方向太单一 + 桶上限太小"**。
4. 反事实（仅放开单币种桶）：窗口内 **516 个"被桶拦下高分候选、且当轮 0 成交"的周期**——这是**供给上限的度量**，**不等于可新增 516 笔仓位**（见 §3.1 口径说明）。

---

## 1. 候选级总量

| 指标 | 数量 |
|---|---|
| 候选总数 | 1596 |
| 高分候选（final ≥ 60） | 1243（78%） |
| 实际成交（APPROVED） | **4** |

### 全部候选的去向

| 拦截原因 | 全部候选 | 其中 final ≥ 60 |
|---|---:|---:|
| `CCY_BUCKET`（单币种桶满） | 1115 | 984 |
| `CCY_DIR_CONFLICT`（方向守卫/外部仓冲突） | 209 | 102 |
| `PERSIST_BARS_NOT_MET`（S2 需连续 2 bar） | 192 | 81 |
| `DUP_OWNED`（已持有该 pair） | 66 | 64 |
| `ORDER_FAILED` | 6 | 6 |
| `QUOTA_EXCEEDED`（MAX_ENTRIES=1） | 4 | 3 |
| `APPROVED` | 4 | 3 |

> 注：4 笔成交中 1 笔（AUD_CHF，final=54.1）低于 60，故高分成交为 3。

### 每笔实际成交（窗口内）

| UTC 时间 | 档位 | 环境 | Pair | 方向 | final | order_result |
|---|---|---|---|---|---|---:|---|
| 2026-12-30 18:01 | PF-B | **live** | AUD_JPY | SELL | 68.2 | OK |
| 2026-12-30 18:16 | PF-B | **live** | EUR_USD | SELL | 67.9 | OK |
| 2026-12-30 18:30 | PF-B | **live** | GBP_USD | SELL | 66.4 | OK |
| 2026-12-30 19:31 | PF-B | **live** | AUD_CHF | SELL | 54.1 | OK |

（PF-A / PF-C / PF-D 窗口内 **0 成交**；4 笔成交**全部为实盘账户 `001-003-21515688-002`**。）

---

## 2. 按 pair 归因（四档合计，候选级）

| Pair | 方向 | 候选 | 高分≥60 | 均价 final | `DUP_OWNED` | `CCY_BUCKET` | `CCY_DIR_CONFLICT` | `PERSIST` | 成交 | 高分被桶拦 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| EUR_USD | SELL | 710 | 615 | 69.8 | 66 | 539 | 30 | 72 | 1 | **477** |
| GBP_USD | SELL | 388 | 327 | 67.4 | 0 | 343 | 0 | 42 | 1 | **304** |
| AUD_JPY | SELL | 234 | 201 | 67.4 | 0 | 209 | 0 | 24 | 1 | **188** |
| EUR_CHF | SELL | 120 | 52 | 58.3 | 0 | 0 | 103 | 16 | 0 | 0 |
| AUD_CHF | SELL | 54 | 11 | 54.2 | 0 | 0 | 31 | 22 | 1 | 0 |
| USD_JPY | SELL | 36 | 10 | 56.1 | 0 | 0 | 36 | 0 | 0 | 0 |
| USD_CHF | BUY | 35 | 16 | 61.0 | 0 | 24 | 1 | 10 | 0 | 15 |
| GBP_JPY | SELL | 10 | 8 | 64.5 | 0 | 0 | 0 | 5 | 0 | 0 |
| USD_CHF | SELL | 6 | 2 | 58.1 | 0 | 0 | 6 | 0 | 0 | 0 |
| USD_JPY | BUY | 3 | 1 | 57.9 | 0 | 0 | 2 | 1 | 0 | 0 |

**读法：**

- `EUR_USD / GBP_USD / AUD_JPY` 三行贡献了绝大多数的 `CCY_BUCKET` 拦截（1115 中的 1091），三者都是"做空 USD 或做空 JPY 腿"的同一波趋势。宇宙太窄 + 方向单一 → 单币种桶（JPY、USD）瞬间占满。
- `EUR_CHF`(103)、`USD_JPY SELL`(36) 几乎全部死在 `CCY_DIR_CONFLICT`——这是**另一台机器人 GEMINIAIBOT 在同一账户持有的 `USD_JPY long` / `EUR_USD short`** 造成的外部仓方向冲突，与本机自有信号无关。
- `EUR_USD` 的 `DUP_OWNED=66` 是 PF-A 该 pair 已被 GEMINIAIBOT 的外部聚合仓占据、本机视为已持有。

---

## 3. 反事实量化

### 3.1 仅放开"单币种桶上限"

| 档位 | 被 `CCY_BUCKET` 拦下高分候选、且当轮 0 成交的周期数 |
|---|---:|
| PF-A | 27 |
| PF-B | 238 |
| PF-C | 112 |
| PF-D | 139 |
| **合计** | **516** |

**口径说明（重要）：**

- 516 是**"供给上限"的度量**——即窗口内"当轮 0 成交、但至少存在 1 条被 `CCY_BUCKET` 拦下的 final≥60 候选"的**周期计数**；
- 它**不等于可新增 516 笔仓位**：同一周期内多条候选会竞争同一批空槽，且实际可新增量同时受 `MAX_ENTRIES=1`（每周期最多 1 笔）与 `MAX_OPEN=10` 约束——一旦空槽填满即回落到桶约束，后续周期不再产生净增成交；
- 因此 516 的正确读法是"**被浪费掉的高分供给机会数（周期计数）**"，用于说明桶上限是主要瓶颈，**不是成交量预测**。

### 3.2 同时解决"外部仓冲突"

额外释放：`EUR_CHF SELL`(103) + `USD_JPY SELL`(36) + 零星 ≈ **147 条候选**重新可评估（其中 final≥60 约 65 条；前提是外部 `USD_JPY/EUR_USD` 仓不与之反向）。

---

## 4. 边界与口径说明

- **环境口径（已更正）**：本机 hostname 即 **arm**，同一台机器上**既跑 DEMO、也跑实盘**。窗口内审计记录出现**两个实盘账户**：
  - PF-B → `001-003-21515688-002`（`RUN MODE: 🔴 LIVE-ENV`，live 403 条，**窗口内 4 笔成交全部来自此账户**）；
  - PF-C → `001-003-21515688-003`（live 33 条，全部 REJECTED：`CCY_BUCKET` 22 / `PERSIST` 10 / `ORDER_FAILED` 1）。
  - 即：仲裁文件是 **DEMO + LIVE 混合**写入的（每条记录带 `env` / `account_id` 字段区分），本报告**已包含实盘成交**，不存在"实盘不在统计内"的情况。4 笔实盘下单已由 [bot_fcv2_p2_livelog102.log](../../logs/bot_fcv2_p2_livelog102.log) 逐笔确认为实际成交（例：`2026-12-31 02:01 Singapore`＝`2026-12-30 18:01 UTC` → `✅ OPEN AUD_JPY SELL lots=3 ... FINAL=68.20`）。
- 本报告的"候选 → 成交"链条来自 §8 入场审计日志；`rank` 在同一周期内可能并列（不同 quote-group），本报告的按 pair 表以**候选级**统计，不做"唯一头名"假设。
- 窗口覆盖 `2026-12-29 01:30 → 2026-12-31 00:16（UTC）`；`12-28` 及更早无 §8 审计记录，未纳入本表。审计记录的最后时间戳为 `2026-12-31 00:16:06 UTC`，若需评估此后时段需拉取更新的日志。
- `DUP_OWNED` 类拦截**不是**"宇宙/桶"能解决的，本质是机器人已持有该 pair；扩宇宙的价值在于提供**未持有的新 pair**。

---

## 5. 可执行建议（与 28 对宇宙扩容对齐）

1. **优先验证**：放开 `MAX_PER_CURRENCY`（如 3 → 4/5）与扩充宇宙（8 → 28 对）**分两步**灰度，在 Shadow 口径下对比"高分被拦数"与"新增成交质量"。
2. **方向分散**：当前高分供给 78% 集中在 3 个同向 SELL（**做多 USD 和 JPY**，即做空 EUR/GBP/AUD）；扩宇宙时应显式引入**反向/中性**候选（NZD/CAD 锚对），否则桶上限仍是瓶颈。
3. **冲突闸**：`EUR_CHF / USD_JPY` 的 `CCY_DIR_CONFLICT` 属外部仓叠加，建议评估将"外部聚合仓"与"本机自有仓"在方向表里持续分离（A2 已做方向兜底，但同向冲突仍拦）。
4. **观测指标**：新增 `entry_supply_blocked` 指标（每周期被 `CCY_BUCKET`/`CCY_DIR_CONFLICT` 拦下的 final≥60 候选数），纳入每日审计。
