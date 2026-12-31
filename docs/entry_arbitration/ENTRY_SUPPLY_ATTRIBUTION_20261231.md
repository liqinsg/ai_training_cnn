# 入场供给归因报告（实际成交 vs 被拦候选）

- 生成日期：2026-12-31
- 窗口：`2026-12-29 01:30 UTC` → `2026-12-30 23:16 UTC`（§8 入场审计可覆盖区间）
- 数据源（去重后统计）：
  - [entry_arbitration_pf-a_trend-focused.jsonl](../../logs/entry_arbitration_pf-a_trend-focused.jsonl)（PF-A）
  - [entry_arbitration_pf-b_balanced.jsonl](../../logs/entry_arbitration_pf-b_balanced.jsonl)（PF-B）
  - [entry_arbitration_pf-c_conservative.jsonl](../../logs/entry_arbitration_pf-c_conservative.jsonl)（PF-C）
  - [entry_arbitration_pf-d_structure_d-gate_g-a.jsonl](../../logs/entry_arbitration_pf-d_structure_d-gate_g-a.jsonl)（PF-D）
- 性质：只读分析，未改动任何代码 / 配置 / 运行状态。

---

## 0. 结论摘要

1. 窗口内四档机器人共产生 **1554 条入场候选**，其中 **final ≥ 60 的高分候选 1218 条（78%）**，而**实际成交仅 4 笔**。
2. 高分候选的最大消耗点是 **`CCY_BUCKET`（单币种桶上限 `MAX_PER_CURRENCY=3`）＝ 963 条**，其次是 `CCY_DIR_CONFLICT`（外部仓方向冲突）＝ 99 条、`PERSIST_BARS_NOT_MET`（S2 持久化）＝ 80 条。
3. 被浪费的高分供给**高度集中在 3 个同向 SELL**：`EUR_USD`(469) / `GBP_USD`(297) / `AUD_JPY`(182)——都共享 USD / JPY 腿。**问题不是"没有信号"，而是"宇宙太窄 + 方向太单一 + 桶上限太小"**。
4. 反事实（仅放开单币种桶）：窗口内 **529 个"有票却上不了船"的周期**（该周期存在可直接成交的 final≥60 候选、但被 `CCY_BUCKET` 拦下且当轮 0 成交）。以 `MAX_OPEN=10` 计，这些供给足以在极短时间内填满全部空槽。

---

## 1. 候选级总量

| 指标 | 数量 |
|---|---|
| 候选总数 | 1554 |
| 高分候选（final ≥ 60） | 1218（78%） |
| 实际成交（APPROVED） | **4** |

### 全部候选的去向

| 拦截原因 | 全部候选 | 其中 final ≥ 60 |
|---|---:|---:|
| `CCY_BUCKET`（单币种桶满） | 1092 | 963 |
| `CCY_DIR_CONFLICT`（方向守卫/外部仓冲突） | 196 | 99 |
| `PERSIST_BARS_NOT_MET`（S2 需连续 2 bar） | 186 | 80 |
| `DUP_OWNED`（已持有该 pair） | 66 | 64 |
| `ORDER_FAILED` | 6 | 6 |
| `QUOTA_EXCEEDED`（MAX_ENTRIES=1） | 4 | 3 |
| `APPROVED` | 4 | 3 |

> 注：4 笔成交中 1 笔（AUD_CHF，final=54.1）低于 60，故高分成交为 3。

### 每笔实际成交（窗口内）

| UTC 时间 | 档位 | Pair | 方向 | final | order_result |
|---|---|---|---|---:|---|
| 2026-12-30 18:01 | PF-B | AUD_JPY | SELL | 68.2 | OK |
| 2026-12-30 18:16 | PF-B | EUR_USD | SELL | 67.9 | OK |
| 2026-12-30 18:30 | PF-B | GBP_USD | SELL | 66.4 | OK |
| 2026-12-30 19:31 | PF-B | AUD_CHF | SELL | 54.1 | OK |

（PF-A / PF-C / PF-D 窗口内 **0 成交**。）

---

## 2. 按 pair 归因（四档合计，候选级去重）

| Pair | 方向 | 候选 | 高分≥60 | 均价 final | `DUP_OWNED` | `CCY_BUCKET` | `CCY_DIR_CONFLICT` | `PERSIST` | 成交 | 高分被桶拦 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| EUR_USD | SELL | 701 | 606 | 69.8 | 66 | 531 | 30 | 71 | 1 | **469** |
| GBP_USD | SELL | 379 | 320 | 67.4 | 0 | 334 | 0 | 42 | 1 | **297** |
| AUD_JPY | SELL | 226 | 195 | 67.5 | 0 | 203 | 0 | 22 | 1 | **182** |
| EUR_CHF | SELL | 113 | 49 | 58.3 | 0 | 0 | 97 | 15 | 0 | 0 |
| AUD_CHF | SELL | 49 | 11 | 54.4 | 0 | 0 | 28 | 20 | 1 | 0 |
| USD_CHF | BUY | 35 | 16 | 61.0 | 0 | 24 | 1 | 10 | 0 | 15 |
| USD_JPY | SELL | 32 | 10 | 57.0 | 0 | 0 | 32 | 0 | 0 | 0 |
| GBP_JPY | SELL | 10 | 8 | 64.5 | 0 | 0 | 0 | 5 | 0 | 0 |
| USD_CHF | SELL | 6 | 2 | 58.1 | 0 | 0 | 6 | 0 | 0 | 0 |
| USD_JPY | BUY | 3 | 1 | 57.9 | 0 | 0 | 2 | 1 | 0 | 0 |

**读法：**

- `EUR_USD / GBP_USD / AUD_JPY` 三行贡献了绝大多数的 `CCY_BUCKET` 拦截（1092 中的 1068），三者都是"做空 USD 或做空 JPY 腿"的同一波趋势。宇宙太窄 + 方向单一 → 单币种桶（JPY、USD）瞬间占满。
- `EUR_CHF`(97)、`USD_JPY SELL`(32) 几乎全部死在 `CCY_DIR_CONFLICT`——这是**另一台机器人 GEMINIAIBOT 在同一账户持有的 `USD_JPY long` / `EUR_USD short`** 造成的外部仓方向冲突，与本机自有信号无关。
- `EUR_USD` 的 `DUP_OWNED=66` 是 PF-A 该 pair 已被 GEMINIAIBOT 的外部聚合仓占据、本机视为已持有。

---

## 3. 反事实量化

### 3.1 仅放开"单币种桶上限"

| 档位 | 被 `CCY_BUCKET` 拦且当轮 0 成交的周期数 |
|---|---:|
| PF-A | 34 |
| PF-B | 239 |
| PF-C | 117 |
| PF-D | 139 |
| **合计** | **529** |

即：**仅把 `MAX_PER_CURRENCY` 这一个闸门放宽，窗口内就有 529 个"本可成交"的周期位**（上限；实际受 `MAX_ENTRIES=1` 与 `MAX_OPEN=10` 约束，会在极短时间内填满空槽后回落到桶约束）。

### 3.2 同时解决"外部仓冲突"

额外释放：`EUR_CHF SELL`(97) + `USD_JPY SELL`(32) + 零星 ≈ **130 条高分候选**重新可评估（前提是外部 `USD_JPY/EUR_USD` 仓不与之反向）。

---

## 4. 边界与口径说明

- 本报告的"候选 → 成交"链条来自 §8 入场审计日志；`rank` 在同一周期内可能并列（不同 quote-group），本报告的按 pair 表以**候选级**统计，不做"唯一头名"假设。
- 窗口仅覆盖 `12-29 → 12-30（UTC）`（审计开始至今）；`12-28` 及更早无 §8 审计记录，未纳入本表。
- 本机 `bot_fcv2_p*.log` 为 4 个 **DEMO** profile；**实盘 Live Runner 在 arm 上运行，不在此统计内**。
- `DUP_OWNED` 类拦截**不是**"宇宙/桶"能解决的，本质是机器人已持有该 pair；扩宇宙的价值在于提供**未持有的新 pair**。

---

## 5. 可执行建议（与 28 对宇宙扩容对齐）

1. **优先验证**：放开 `MAX_PER_CURRENCY`（如 3 → 4/5）与扩充宇宙（8 → 28 对）**分两步**灰度，在 Shadow 口径下对比"高分被拦数"与"新增成交质量"。
2. **方向分散**：当前高分供给 78% 集中在 3 个同向 SELL；扩宇宙时应显式引入**反向/中性**候选（NZD/CAD 锚对），否则桶上限仍是瓶颈。
3. **冲突闸**：`EUR_CHF / USD_JPY` 的 `CCY_DIR_CONFLICT` 属外部仓叠加，建议评估将"外部聚合仓"与"本机自有仓"在方向表里持续分离（A2 已做方向兜底，但同向冲突仍拦）。
4. **观测指标**：新增 `entry_supply_blocked` 指标（每周期被 `CCY_BUCKET`/`CCY_DIR_CONFLICT` 拦下的 final≥60 候选数），纳入每日审计。
