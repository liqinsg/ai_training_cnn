# 单轮入场仲裁（Entry Arbitration）最终设计与开发文档

| 项目 | 内容 |
|---|---|
| 版本 | v1.4（**定稿**；补齐 v1.3 的实现缺口，见第 0 节） |
| 日期 | 2026-12-29 |
| 状态 | **FINAL — Stage A 可开工（随后 B → C）** |
| 适用入口 | `fx_trade_bot_v685.py`（唯一实盘入口）；`config_profile.json`；`run.env`；`utils/` |
| 关联文档 | `Multi_pair_portfolio_router_v0.md`、`Multi_Pair_Portfolio_Router_Implementation_Spec.md`、`review_multi_pair_entry_selection.md`、`utils/candidate_ranking.py`（排序补丁已落库） |

> 原则：**文档先行、范围最小、行为可逆、可审计**。凡**新增逻辑**必须有对应 env 开关（默认关或等于旧行为），一键回滚；**缺陷修复**（如排序、名额强制截断）不留开关，回滚即 `revert`，或通过把 `MAX_ENTRIES` 设大等效关闭。

---

**行号口径**：本文所有 `:NNNN` 均指应用排序补丁**之前**的 v685。

## 0. 变更

**v1.3 → v1.4**：反手先于轮换执行（S3b）并复核敞口；两种开关取值下的名额规则均写明；反手豁免币种桶与持续期闸门；新增 `MIN_SIGNAL_PERSIST_SHADOW`；审计写入移到 Stage A；新增用例 A7、A8、B6、C3。

### 相对 v1.1 的变更（v1.2 引入，v1.3 已全部确认）

1. 反手仍不占新开名额，但**须通过方向守卫**（6.4）。
2. **持续期闸门移到敞口仲裁、轮换、截断之前**（第 5 节 S2）。
3. **不新增同 quote 消解器**，由方向守卫覆盖；守卫与币种桶**合并为单次遍历**（6.2）。
4. **删除 `ROUTER_ENFORCE_CAP`，新增 `ROUTER_FLIP_EXEMPT`**；名额缺省值按保守方向处理（第 7 节）。
5. **漏跑一个决策周期即重置持续期计数**（6.6）。
6. 勘误：D1、截断公式、用例 B2、实盘 profile、审计字段、B4 归属。

---

## 1. 背景与问题定义

当前 `fx_trade_bot_v685.py` 会扫描多对、算分（`FINAL`）并按列表顺序下单，但**缺少一个统一、有界、可审计的最终仲裁层**。排序补丁已落库为 `utils/candidate_ranking.py`（v685 已 import 使用）；下表为**打补丁前**的缺陷盘点和行号口径，用于说明改动动机。

| 编号 | 缺陷 | 位置 | 后果 |
|---|---|---|---|
| D1 | `_rank_limit` 仅用于日志 | `:4533` 计算，`:4604` 循环 | 循环仍受 `MAX_OPEN`、`MAX_ENTRIES` 约束，日志数值与该上限一致；实际问题是 D4 |
| D2 | 候选按扫描顺序执行（未排序） | `:4604` 循环 | `MAX_OPEN/MAX_ENTRIES` 可能让弱信号先占位 |
| D3 | 币种冲突"整组清空" | `:4327-4359` | 同 quote 组出现双向信号时，强弱候选一起被丢弃，不保留最高分兼容者 |
| D4 | 单轮名额被 run.env 顶到 10 | `run.env:56` `MAX_ENTRIES=10` 覆盖 profile 的 3 | 与"择优/节流"目标冲突 |

> 说明：审查报告中"已有持仓未纳入敞口仲裁"在**当前版本已部分成立/部分过时**——B2 币种桶（`:4367`）与 D1 方向守卫（`:4397`）**确实读取了持仓**，但二者**默认关闭**，且仅做"计数/方向"，**未使用 `risk_usd` 做金额上限**。

**核心命题**：把现有四段串行逻辑（conflict / B2 / D1 / rotation）**收敛为单一仲裁入口**，并让执行路径**真正只开被批准的候选、且数量受单轮名额硬约束**。

---

## 2. 目标与非目标

### 2.1 目标
1. **单一仲裁入口**：`all_candidates` 构建后 → 一个纯函数完成排序 + 敞口仲裁 + 名额截断，返回 `(approved, rejected_with_reason, audit)`。
2. **容量与节流解耦**：`MAX_OPEN`（并发容量，维持 10 不动）≠ `MAX_ENTRIES`（单轮新开名额）。
3. **统一名额**（评审决定 2026-12-29）：demo / live 两腿统一 = 1，**不再按 `--live` 区分**（旧 `MAX_ENTRIES_LIVE/DEMO` 方案未采用，详见 §7 勘误）。`crontab.20261125` 当前实盘运行 profile 1 和 2。
4. **入场最短持续期**：新增 `MIN_SIGNAL_PERSIST_BARS`，候选须连续出现 N 个决策周期方可开仓（默认关）。
5. **可审计**：每个候选的入选/淘汰均有结构化原因。
6. **可逆**：所有新行为有 env 开关，默认等于旧行为。

### 2.2 非目标
- 不引入**货币强弱矩阵 / MarketSnapshot 快照屏障 / 滚动相关性矩阵**（`PortfolioRouter` 全量方案，另案评估）。**相关性拦截（`HIGH_CORRELATION`）标记 `Deferred`，非本迭代**（见 spec 三处收敛与第 12 节）。
- 不改单品种特征提取与打分口径（`calc_weighted_score` 保持不变，仅消费其 `FINAL`）。
- 不引入外部数据库/服务依赖，不引入 Phase 2 的 HTTP/RPC SDK。
- **不将 SL/TP 空间、R:R、点差成本纳入排名分**（**延后至下一迭代**）。下一迭代的验收形式为"**候选级 post-cost R:R 排序项**（含 `sl_pips`、TP 空间、`spread`）"；本迭代先把可观测前置补齐——现有日志已有 `SMART-TP`/`UNITS`，**新增落盘 `sl_pips` 与 `spread` 两个字段**，下一迭代即可直接回测，无需重新采数。
- 不改动 TP/SL、scale-out、post-exit lock 等既有风控语义。

---

## 3. 术语与代码事实盘点（权威口径）

### 3.1 候选元组结构（`all_candidates` 元素）
构造位置 `:4302-4316`，字段固定 11 元：

```
(-FINAL, FINAL, pair, oanda, direction, current, sl_price, tp_price, dec, tp_pips_eff, size_units)
  c[0]    c[1]  c[2]  c[3]   c[4]      c[5]    c[6]      c[7]      c[8] c[9]        c[10]
```

- `c[0] = -FINAL` → **升序 == FINAL 降序**（"先纳入更强者"）。
- `c[2] = pair`（如 `GBP_JPY`）；`c[3] = oanda`（同 `pair`，OANDA 原生名）；`c[4] = direction`（`BUY/SELL`）。
- **测试须用真实 11 元 schema**（`tests/test_candidate_ranking.py` 已如此）。

> **LIVE 入口确认（已核实 shell 脚本）**：实盘/演示唯一入口均为 **`fx_trade_bot_v685.py`**（`clear_cd_and_run.sh:26`、`launch_dual_bot.sh:79`、`launch_fcv2_demo.sh:18`）。`fx_trade_bot.py` 为**历史遗留、不在运行路径**。故本文所有改动与验收**仅以 v685 为准**；当前补丁只改 v685。注意 `Dockerfile` 的 CMD 仍运行 `fx_trade_bot.py`，勿用该镜像交易。

### 3.2 关键运行时容器
| 符号 | 含义 | 位置 |
|---|---|---|
| `open_pos_by_oanda` | `oanda -> bool`（是否已持仓） | `:2846` |
| `held_scores` | `oanda -> {final, pair, dir, entry, last_price, atr, open_time}`（轮换快照） | `:3564` |
| `pair_parts` | `pair -> (base, quote)` | `:3559` |
| `_pending_flips` | `oanda -> flip_detail`（延迟反手） | `:3572` |
| `closed_this_run` | 本轮已平仓集合（防同轮重开） | `:2616` |
| `owned_trade_by_oanda` | `oanda -> 持仓明细（含 direction/units/sl/tp）` | 见反手恢复逻辑 |
| `entries_this_run` | 本轮已开仓计数（**当前 OPEN 与 FLIP 都自增**） | `:4700/4761/4778` |

### 3.3 关键配置与默认值
| 名称 | 代码默认 | run.env 现值 | 语义 |
|---|---|---|---|
| `MAX_OPEN` | profile=6 | **10** | 并发持仓容量（**本次不动**） |
| `MAX_ENTRIES` | 1 | **1**（两腿统一） | 单轮新开名额（demo/live 统一；profile `MAX_ENTRIES_THIS_RUN` 不再咨询；**旧 profile=3 / run.env=10 已取代**，详见 §7 勘误） |
| `MAX_PER_CURRENCY` | 0（关） | 3 | 币种桶并发上限（方向无关计数） |
| `CCY_DIR_GUARD` | 0（关） | 1 | 方向性币种敞口守卫 |
| `ROTATION_ENABLED` | 1 | 1 | 跨对轮换总开关 |
| `ROTATION_DELTA` | 25 | 25 | 换仓最小 FINAL 差 |
| `ROTATION_MIN_HOLD_BARS` | 8 | 8 | 最小持有 bars（**eviction 侧保护**） |
| `ROTATION_DEEP_LOSS_ATR` | 1.5 | 1.5 | 深亏豁免倍数 |
| `MAX_HOLD_BARS` | — | 0（禁用） | 到期强平（已关闭） |
| `POST_EXIT_LOCK_HOURS` | 4 | 4 | 平仓后锁定 |
| `SHORT_EXIT_COOLDOWN_HOURS` | 2 | 2 | TP/SL 后冷却 |
| `FLIP_LOCK_HOURS` | — | 2 | 反手后锁定 |

**加载优先级（全局铁律）**：`CLI > run.env > config profile > 代码默认`；`config_oanda.py:56-57` 用 `load_dotenv(..., override=False)` 依次加载 `.env`、`run.env`（进程环境已设的值不被覆盖）。

### 3.4 生产生效配置快照（Effective Config Snapshot，2026-12-30）

> 来源：`run.env` 现值 + 代码/profile；用于替代 `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md §6` 的过期快照。

| 键 | run.env 现值 | 代码默认 | 生效? | 备注 |
|---|---|---|---|---|
| `MAX_ENTRIES` | 注释（`run.env:66`）→ 1 | 1 | ✅ 1 | CLI > run.env > 默认；profile `MAX_ENTRIES_THIS_RUN` 不咨询 |
| `MAX_OPEN` | 10（覆盖） | profile 基值 6 | ✅ 10（基值，动态可再调） | 优先级 CLI > run.env > profile；`run.env:56` 把 profile 的 6 覆盖为 10；动态调整 `MAX_OPEN_DYNAMIC`（默认 `PROFILE_ID in (2,3)`=ON，`OPT_MAX_OPEN_DYNAMIC` 覆盖）→ wide/extreme 档 `base−2`（地板 1） |
| `ROUTER_FLIP_EXEMPT` | 1 | 0 | ✅ 1 | `run.env:75` |
| `ROUTER_CONFLICT_KEEP_BEST` | 0 | 0 | ❌ 旧行为 | `run.env:83`（D3 未生效） |
| `MIN_SIGNAL_PERSIST_BARS` | 2 | 0 | ✅ 2 | `run.env:96` |
| `MIN_SIGNAL_PERSIST_SHADOW` | 0 | 1 | ✅ 实仓拦截 | `run.env:97` 影子明细仍写 |
| `MAX_PER_CURRENCY` | 3 | 0(关) | ✅ 3 | `run.env:211` |
| `CCY_DIR_GUARD` | 1 | 0(关) | ✅ | `run.env:227` |
| `ROTATION_ENABLED/DELTA/MIN_HOLD_BARS` | 1/25/8 | — | ✅ | `run.env:118-121` |
| `MAX_HOLD_BARS` | 0 | 12 | ✅ 禁用到期强平 | `run.env:108` |
| `USE_TOP_PAIRS_ONLY` | 代码默认 True | True | ✅ 预筛 | `v685:475` |

> 与总结 §6 的过期差异：`ROUTER_FLIP_EXEMPT` 0→**实 1**；`MIN_SIGNAL_PERSIST_BARS` 0→**实 2**；`MIN_SIGNAL_PERSIST_SHADOW` 1→**实 0**；`quote_ts_ms` "恒 null"→ **已填充（本机采集时刻）**；`MAX_ENTRIES` profile=3 / run.env=10 → **统一 1**；`MAX_OPEN` 口径由"代码默认 10"更正为"profile 基值 6 / run.env 覆盖 10 / 动态调整 ON（profile 2/3）"。

---

## 4. 目标架构

### 4.1 分层
```
utils/entry_arbitration.py      ← 纯核心（无 I/O、无副作用、可单测）
    rank_candidates()           # 排序（补丁）
    apply_persistence_gate()    # 计数作为入参，返回更新后的计数
    apply_exposure_limits()     # 方向守卫 + 币种桶，单次遍历
    truncate_to_cap()           # 仅截断新开仓
    reserve_rotation_slot()     # 补丁
    arbitrate()                 # 单一入口，返回 approved / flips / rejected

main()（fx_trade_bot_v685.py）  ← 薄编排（状态文件与 Broker 副作用）
    读持续期计数 → arbitrate() → 每周期仅写回一次
    执行批准的反手 → 按实际持仓重跑敞口限制
    轮换（broker 平仓）→ reserve_rotation_slot，再执行批准的新开仓
```

### 4.2 数据流
```
signal_eval_pairs ──► all_candidates ──► arbitrate() ──► approved（有界）
                                              │
                                              └──► audit（每候选入选/淘汰原因，落日志/JSONL）
approved ──► exec loop（Top-K 硬约束，flip 不占新名额）──► open_oanda_order()
```

---

## 5. 决策流水线（权威顺序）

> 顺序即契约，禁止在别处再插入"半套"过滤。

| 步骤 | 名称 | 规则 | 现状 |
|---|---|---|---|
| S0 | 单对硬过滤与候选收集 | 数据/白名单/冷却/持仓 | 现有 `:3577-3644` |
| S1 | 排序 | `FINAL` 降序，同分保扫描序 | 补丁 |
| S2 | 持续期闸门 | **所有**候选先更新计数，再过滤 | 新增，默认关 |
| S3 | 敞口仲裁 | 先反手，后新开仓 | 合并 D3+B2+D1 |
| S3b | 反手执行 | 执行批准的反手，再按**实际**持仓对新开仓重跑 S3 | 现有 `:4604`，前移 |
| S4 | 轮换 | 仅当仍有新开名额；触发者须已通过 S2、S3；不得换出本轮反手过的 pair；平仓后按新持仓重跑 S3 | 现有 `:4465-4529`，改造 |
| S5 | 名额截断 | 仅新开仓：`min(剩余名额, MAX_OPEN 空位)` | 新增 |
| S6 | 执行 | 批准的新开仓 | 现有 `:4604`，改造 |

---

## 6. 规则细节

### 6.1 排序（S1）
- 规则：`sorted(candidates, key=lambda c: c[0])`（`c[0]=-FINAL` 升序 = FINAL 降序）。
- 稳定性：Python `sorted` 稳定，**同分保持扫描顺序**（可复现）。
- 依据补丁 `utils/candidate_ranking.py::rank_candidates`。

### 6.2 币种敞口仲裁（S3）——本次重点
**按 `FINAL` 降序单次遍历；候选两项检查全部通过后才计入敞口。**

1. **方向守卫**（base/quote 带符号敞口）：在共享币种上与现有或本轮已接受敞口相反 → `REJECTED: CCY_DIR_CONFLICT`。方向未知的持仓保守视为冲突。
2. **币种桶**（`MAX_PER_CURRENCY`，方向无关）：纳入后任一币种超限 → `REJECTED: CCY_BUCKET`。**已持仓 pair 的反手不重复计数，跳过本项检查。**

**同 quote 冲突无需单独规则。** 同一计价币种上的反向即敞口反向，守卫已保留高分者。当 `ROUTER_CONFLICT_KEEP_BEST=1` 且 `CCY_DIR_GUARD=1` 时跳过"整组清空"；其他组合保留旧行为。

必须单次遍历：分两次遍历时，被第二项淘汰的候选可能已在第一项中挡掉了别人。

### 6.3 轮换槽位归属（S4）
- 触发条件（维持现状）：`MAX_OPEN` 满额、存在未持仓候选 `FINAL ≥ 最弱持仓 FINAL + ROTATION_DELTA`、持有 ≥ `ROTATION_MIN_HOLD_BARS`、非深亏豁免。
- **槽位归属**：释放的槽位**只给触发轮换的候选**（`reserve_rotation_slot`），同时剔除被换出 pair 的本轮候选。反手此时已执行完毕（S3b）。
- **无替代则不换出**：仅当 `cap - entries_this_run >= 1` 时轮换。

### 6.4 反手（flip）名额语义（**已拍板：不占新名额**）

**机制说明（为什么不占）**
- 反手是同一 pair 上"先平后开"的换向，持仓笔数不变，故不应消耗 `MAX_ENTRIES` 新开名额。**但带符号的币种敞口发生了反转**，因此不能豁免方向守卫。例：持有 `LONG USD_JPY` 与 `LONG EUR_JPY`（均做空 JPY），将 `USD_JPY` 反手做空后，账户同时做多和做空 JPY。
- 若把反手计入名额，会出现两类副作用：① `live cap=1` 时，一次反手就把当轮**唯一名额**用掉，真正的新信号被挤掉；② 反手是**风险处置动作**（趋势反转时主动换向），把它与"择优选新仓"放进同一名额池竞争，会让风控动作被节流——与"趋势反转期优先控风险"的初衷相悖。
- 与 `MAX_OPEN` 的关系：反手"一进一出"占用一个槽位，天然不违反容量（[`_flip_exec_plan` 已用 `open_pos_count - 1` 计入释放的槽位](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2537)）。

**现状缺陷（需修）**
- `:4761` / `:4778` 对 `_action` **无差别**执行 `entries_this_run += 1` → FLIP 也自增。
- `_flip_exec_plan()` 的 `max_entries` 闸门（[`:2540`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2540)）当前对 FLIP 同样返回 SKIP。
- 后果：反手挤占新开名额；`live cap=1` 时当轮无法再开任何新仓。

**目标语义（已拍板，附三条实现约束）**
1. **名额闸门只对 OPEN 生效（`ROUTER_FLIP_EXEMPT=1` 时）**：反手永不因 `max_entries` 被 SKIP；保留 `MAX_OPEN` 闸门及"先确认反向单可执行、再平仓"保护。

   **反手的守卫检查**：先从持仓敞口中移除该 pair 的旧方向再判定。通过则记入新方向后再评估后续候选；不通过则**默认保留原仓、不平不反**（见 12.2 第 5 项）。
2. **计数分离**：新增 `flip_count_this_run`（**纯审计，不参与任何 cap**）；[`:4761`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4761)/[`:4778`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4778) 改自增它；[`:4700`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4700) 保持自增 `entries_this_run`。cap 判定只看 `entries_this_run >= cap`；反手**永不因 cap 被拦**。
3. **同轮顺序 + churn 告警**：所有 FLIP 最先执行（S3b），早于轮换与新开仓。反手失败（平仓失败、反向单失败且已恢复原仓、或账户变为空仓）时，须按实际持仓重跑 S3 后才可继续开仓。`ROUTER_FLIP_EXEMPT=1` 时同轮多笔 FLIP **不设硬上限**（`FLIP_LOCK_HOURS=2` 已跨轮节流），日志打印 `flip_count` **计数告警**。
- 审计字段 `was_flip` / `counts_toward_cap` 落盘（见第 8 节），用于事后核验豁免是否被滥用。

### 6.5 单轮名额（S5）
- `cap = MAX_ENTRIES`（恒为正数，见 7.2）。
- 候选分为 `flips`（该 pair 已持仓）与 `new`。
- **`ROUTER_FLIP_EXEMPT=1`**：反手不占名额。`剩余名额 = cap - entries_this_run`，仅 OPEN 自增 `entries_this_run`。
- **`ROUTER_FLIP_EXEMPT=0`**：cap 同时覆盖反手与新开仓。反手优先占名额（现状为按列表顺序）；装不下的反手保留原仓。剩余名额为反手之后的余量。
- `approved_new = new[:max(0, min(剩余名额, MAX_OPEN - 当前持仓数))]`。
- 名额是**单轮**的：每 15 分钟一轮时，live=1 仍可在约 2.5 小时内开到 10 仓。

- **失败可见性（强制）**：第一名下单失败须落 `reason = ORDER_FAILED`，本轮名额**留空**，并输出 **Telegram/日志告警**——不得静默消耗一轮名额后无任何动作。
- 补位规则（明确）：**默认不允许**被截断的候选在更高分候选下单失败后补位（**赢家通吃**、避免"静默降级"）。未来若开放补位，单独加 `ALLOW_FILL_IN=False`（**默认关**），**不与 cap 逻辑混写**。

### 6.6 最短持续期闸门（S2，默认关）
- 新增 env `MIN_SIGNAL_PERSIST_BARS`（整数，默认 `0`=关）。
- 语义：同 pair、同方向须在**连续 N 个决策周期**出现方可开仓。每周期最多计一次；漏跑或跳过一个周期则重置为 1，相邻周期之间的重启不影响。状态文件 `logs/signal_persist_{profile}_{env}.json`，须排除在日志轮转之外。
- **反手豁免**：风控换向不受本闸门延迟。
- **影子开关**：`MIN_SIGNAL_PERSIST_SHADOW`（默认 1）。`N>0` 时，`1` 只记录将被拦截者、不拦截；`0` 实际拦截。`N=0` 时闸门关闭。
- 与现有机制区分（三者边界，互不替代）：本闸门是**入场前的"信号龄"**；`ROTATION_MIN_HOLD_BARS=8` 是 **eviction 侧的持有保护**；`set_cooldown`/post-exit lock 是**事后**冷却。
- **先验值（已同意）**：`N=2`（2×15m=30min 确认窗），先 `shadow` 记录不拦截。
- **实现要点 1（持久化）**：保存 pair、方向、计数、上次决策周期时间戳（参照 `cooldown_state.json` 写法）。
- **实现要点 2（先影子攒样本）**：影子阶段**先只落计数、不拦截**；攒够样本（建议 **≥20 个被闸门拦截的候选**对照事后走势）再开启默认值。

### 6.7 保留项（不动）
- `USE_TOP_PAIRS_ONLY` 预筛：**保留**，但日志与审计须显式标注"候选池为 Top-N 预筛子集，非全市场"。是否改全池另案。
- `watchdog`/`MAX_HOLD_BARS=0`/scale-out：不动。

---

## 7. 配置矩阵

> **[勘误 2026-12-29 · 已由实现取代 superseded]** 本节 7.0–7.2（及附录 #4/#5）描述的是**早期方案**：新增 `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO` 两个环境标量、按 `--live` 分轴。
> **该方案最终未采用**。实现为：**删除 live/demo 分轴与 profile 的 `MAX_ENTRIES_THIS_RUN` 轴，两腿统一默认 `MAX_ENTRIES=1`**，优先级 `CLI -m/--max-entries > run.env[MAX_ENTRIES] > 代码默认 1`，**任何路径不回落 `MAX_OPEN`**。
> 代码依据：`fx_trade_bot_v685.py` 的 `_resolve_max_entries()`（`MAX_ENTRIES_LIVE/DEMO` 从未实现）；运行时生效值见 `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md §7`。
> 下方 7.0–7.2 仅作为决策过程留档，**不得再据此验收**。

### 7.0 关键修正：demo/live 共用同一 profile（历史方案，见上方勘误）

核查 `launch_dual_bot.sh:123-131`：**demo 与 live 两条腿使用同一个 `-p <PROFILE>`，仅 live 腿加 `--live`**。因此：

> **"demo=3、live=1" 无法用 profile 级 `MAX_ENTRIES_THIS_RUN` 表达**（同一 profile 被两腿共用），也无法用 run.env 单独表达（同样共享）。

→ 必须用**环境轴（`--live` 标志）**区分。方案：新增两个环境标量 `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO`，由 `--live` 选择。

### 7.1 变更项
| 项 | 旧 | 新 | 作用域 | 回滚 |
|---|---|---|---|---|
| `run.env:MAX_ENTRIES` | `10` | **删除该行** | 全局 | 恢复该行（作为旧版回退项读取，见 7.2） |
| `run.env:MAX_ENTRIES_LIVE`（新增） | — | **1** | live 腿 | 删行（代码默认 1） |
| `run.env:MAX_ENTRIES_DEMO`（新增） | — | **3** | demo 腿 | 删行（代码默认 3） |
| `clear_cd_and_run.sh` 的 `--max-entries 10` | 10 | **删除该参数** | 脚本 | 恢复 |
| `MIN_SIGNAL_PERSIST_BARS`（新增） | — | `0`（关） | 全局 | 设 0 |
| `MIN_SIGNAL_PERSIST_SHADOW`（新增） | — | `1`（仅记录） | 全局 | 设 1 |
| `ROUTER_CONFLICT_KEEP_BEST`（新增） | — | `0`（关=整组清空） | 全局 | 设 0 |
| `ROUTER_FLIP_EXEMPT`（新增） | — | `0`（关=反手计名额，同现状） | 全局 | 设 0 |

> **为何删除 run.env 的 `MAX_ENTRIES`**：它把 profile 的 3 顶成 10，是 D4 的根因。
> **为何删除 `clear_cd_and_run.sh` 的 `--max-entries 10`**：CLI 优先级最高，脚本里这个参数会**再次**覆盖为 10；不改它，前面所有 profile/env 设定全部失效。
> **为何 live=1**：`live`（`--live`，账户 `-003`）单轮只放行 1 个新开仓（严格 Top-1）；`demo` 允许 3 用于观察与压力测试。

### 7.2 优先级（修订）
```
MAX_ENTRIES:  CLI(--max-entries) > MAX_ENTRIES_LIVE|DEMO（按 --live）> MAX_ENTRIES（旧版）> 代码默认（live 1，demo 3）
MIN_SIGNAL_PERSIST_BARS:  run.env > config profile > 默认 0
ROUTER_FLIP_EXEMPT:       run.env > 默认 0
MIN_SIGNAL_PERSIST_SHADOW: run.env > 默认 1
ROUTER_CONFLICT_KEEP_BEST: run.env > 默认 0
```

任何路径都不回落到 `MAX_OPEN`；0 或负值视为未设置。

**无需新代码的过渡节流**：应用排序补丁，`run.env` 设 `MAX_ENTRIES=3`，并在 cron 的 `--live` 行加 `--max-entries 1`。

### 7.3 启动日志要求（可排查性）
启动时必须同时打印每个名额相关量的 **有效值 + 来源**（现有 `MAX_OPEN`/`MIN_GAP` 已这么做，`MAX_ENTRIES` 扩展到 `MAX_ENTRIES_LIVE/DEMO` 后须同样处理），避免排查时拿错配置当依据：
```
🔢 MAX_ENTRIES: <值> (source: <CLI | MAX_ENTRIES_LIVE | MAX_ENTRIES_DEMO | MAX_ENTRIES | default>)
```

> **dry-run 核查**：切 `--live` 轴后，须确认 **DEMO=3 在 `DRY_RUN=1` 下不产生任何真实订单副作用**（仅打印命令、不下单）。

---

## 8. 审计字段

每个候选一行 JSONL（`logs/entry_arbitration_{profile}.jsonl`；demo/live **同文件**），字段：

> **口径（PATH UNIFICATION）**：路径**只带 profile 后缀，不带 env 后缀**——demo/live 是同一条运行逻辑，写同一文件；环境/账户差异由记录内的 `env` / `account_id` 字段区分，而非拆文件。

| 字段 | 说明 |
|---|---|
| `ts` / `snapshot_run_id` | 时间 / 本轮 ID |
| `env` / `account_id` | 运行环境（`live`/`demo`）/ OANDA 账户号——两腿写同一文件，用这两个字段区分来源 |
| `pair` / `oanda` / `direction` | 身份 |
| `final` | 原 `FINAL` |
| `rank` | S1 排序名次 |
| `base_ccy` / `quote_ccy` | 币种拆分 |
| `net_exposure_after` | 若接受，接受后的多币种净敞口 |
| `decision` | `APPROVED` / `REJECTED` |
| `reject_reason` | `CCY_BUCKET` / `CCY_DIR_CONFLICT` / `QUOTE_DIR_CONFLICT`（仅旧清组逻辑）/ `QUOTA_EXCEEDED` / `PERSIST_BARS_NOT_MET` / `STRENGTH_MISSING` / `ORDER_FAILED` 等 |
| `sl_pips` / `spread` | 2.2 要求，Stage A 起落盘 |
| `score_parts` | `S, R, G, A, X, M` |
| `was_flip` | 是否反手（用于 cap 语义核验） |
| `counts_toward_cap` | 是否计入单轮名额 |
| `quote_ts_ms` | **本机采集时刻**（ms）——live 路径取 `time.time()`，回退取最后一根数据行 DatetimeIndex（不再恒为 `null`）。**注：非报价源时间戳，不能证明跨 pair 快照对齐** |
| `persist_count` / `would_block` | Stage C 持续期证据：本轮该 `pair`/`direction` 的连续周期计数 / 若强制拦截是否会被拦（候选在 strength 处即被弃时为 `null`） |
| `persist_bars` / `persist_shadow` | 生成该行的开关取值（`MIN_SIGNAL_PERSIST_BARS` / `MIN_SIGNAL_PERSIST_SHADOW`） |
| `ccy_dir_guard` / `router_flip_exempt` | 生成该行的开关取值（`CCY_DIR_GUARD` / `ROUTER_FLIP_EXEMPT`） |
| `max_entries` | 本轮单轮名额（`MAX_ENTRIES`）——用于离线复算截断 |
| `order_result` | `OK` / `FAILED` / `DRY_RUN` / `SKIP`（执行回填） |

---

## 9. 开发阶段与验收

### Stage A — 排序与名额语义（最小可逆步）
| 项 | 内容 |
|---|---|
| 改动 | （排序补丁已应用）反手名额分离（`ROUTER_FLIP_EXEMPT`）及反手守卫检查；反手先行（S3b）；轮换前名额检查；**审计 JSONL 写入**（含 `sl_pips`、`spread`、`score_parts`）；新增环境名额 |
| 文件 | `utils/entry_arbitration.py`(或沿用补丁 `utils/candidate_ranking.py`)、`fx_trade_bot_v685.py`、`tests/` |
| 开关 | `ROUTER_FLIP_EXEMPT`（默认 0）。排序补丁属缺陷修复，无开关，回滚即 revert |
| 验收 | 见 10 中 A1-A8 及 D2 |

### Stage B — 敞口仲裁收敛（D3 修复）
| 项 | 内容 |
|---|---|
| 改动 | 纯核心内单次遍历的守卫+币种桶；开关开启时跳过整组清空；缺失强弱值标记无效 |
| 开关 | 沿用 `MAX_PER_CURRENCY` / `CCY_DIR_GUARD`；新增 `ROUTER_CONFLICT_KEEP_BEST`（默认 0=旧整组清空） |
| 验收 | 见 10 中 B1-B6 |

### Stage C — 最短持续期与观测
| 项 | 内容 |
|---|---|
| 改动 | `MIN_SIGNAL_PERSIST_BARS` 闸门及影子开关 |
| 开关 | `MIN_SIGNAL_PERSIST_BARS`（默认 0）、`MIN_SIGNAL_PERSIST_SHADOW`（默认 1） |
| 验收 | 见 10 中 C1-C3 |

### 9.1 影子模式度量（放量前置门槛）
仅"产出对比日志"不足以判定好坏，须定义指标后再放量：
- **拦截率** = `REJECTED / (APPROVED + REJECTED)`；
- **被拦候选事后胜率**（用未来 N bar 的价格/FINAL 回看，判断被拦是否"拦对了"）；
- **误杀率**（被拦但事后为赢的比例）——尤其 B2/D1 在震荡期可能误挡新仓；
- **反手豁免影响** = 放行新开数在开启/关闭 flip 豁免下的差异。

**落盘（`MIN_SIGNAL_PERSIST_BARS` 闸门，实仓与影子解耦）**：只要 `MIN_SIGNAL_PERSIST_BARS>0`，每个候选一行写入 `logs/persist_shadow_{profile}.jsonl`（与 audit 同为 **append-only 单文件**，demo/live 两腿并发追加、由行内 `env` 区分），字段 `ts / cycle_ts / env / account_id / pair / oanda / direction / final / count / min_bars / shadow / is_flip / would_block / enforced`。该落盘**与 `MIN_SIGNAL_PERSIST_SHADOW` 无关**（后者只决定 `would_block` 是否变成 `enforced`），故可"**实仓拦截 + 影子明细**"同时进行：

> **两腿同时运行（demo + live + shadow）**：持续期计数状态 `logs/signal_persist_{profile}.json` 仍为**单文件**（PATH UNIFICATION），但 demo/live 的计数各存 `env` 子键；保存走 **`flock` 独占锁 + `tmp`+`os.replace` 的 merge-on-save**（只替换本 env 子键，不覆盖另一腿），故两腿同一时刻运行不会互相覆盖计数（与 `_save_scale_out_state` 同一 F7 模式）。
- **拦截率** = `Σenforced / 总行数`（本闸门口径）；
- **误杀率 / 被拦候选事后胜率** = 取 `would_block=true` 的行 join 未来 N bar 价格离线计算。

门槛：误杀率低于阈值、且被拦候选事后胜率显著低于放行候选，方可从 shadow 放量到微仓实盘。

### 9.2 测试基线
仓库存在**既有失败的测试**（非本次引入）。本次改动的验收口径为"**新增用例全过 + 无新增失败**"，并对既有失败项标注（修复或标 expected-failure），避免长期以"无新增失败"兜底而掩盖回归。

---

## 10. 验收与测试用例（确定性）

**A. 排序与名额**
- A1 升序扫描 `EUR_USD(52)`、`GBP_JPY(61)`、`AUD_JPY(88)` → 排序为 `AUD_JPY, GBP_JPY, EUR_USD`。
- A2 同分保持扫描序。
- A3 `cap=1` 时执行路径**只开 1 个**（且为最高分）。
- A4 `ROUTER_FLIP_EXEMPT=1` 时反手**不占**名额；`OPEN` 占。
- A5 高名次候选下单失败 → 默认**不补位**。
- A6 持有 `LONG USD_JPY` 与 `LONG EUR_JPY` 时，`USD_JPY` 反手 SELL 被拒且原仓不平。
- A7 `ROUTER_FLIP_EXEMPT=0`、`cap=1`、满仓、一笔反手加一个轮换触发者：反手执行，**不换出任何持仓**。
- A8 反手失败且原仓仍在：与之冲突的新开仓被拒。

**B. 敞口仲裁**
- B1 两开关均开时，同 quote 双向信号 → 保留最高分，另一个标 `CCY_DIR_CONFLICT`。
- B2 `MAX_PER_CURRENCY=3` 且已持有三个 `SHORT` JPY 交叉盘（`EUR_JPY`、`AUD_JPY`、`USD_JPY`）时，`SHORT GBP_JPY` 被 `CCY_BUCKET` 拦截。
- B3 已有 `LONG USD_JPY` 时，`SHORT EUR_JPY` 触发 `CCY_DIR_CONFLICT`（方向守卫生效）。
- B4 缺失强弱值时：候选标记无效（不当中性 0），落 `STRENGTH_MISSING`。改的是候选构造处的 gap 计算，不改 `calc_weighted_score`。
- B5 被币种桶淘汰的候选，不得经方向守卫挡掉后续候选。
- B6 某币种已达 `MAX_PER_CURRENCY` 时，该币种已持仓 pair 的反手不被 `CCY_BUCKET` 拒绝。

**C. 持续期**
- C1 `MIN_SIGNAL_PERSIST_BARS=2`、`SHADOW=0`：首次出现 → 不入选；下一周期复现 → 入选。反手立即入选。
- C2 开关=0 时行为与旧版一致。
- C3 `SHADOW=1`：记录将被拦截，候选仍入选。

**D. 回放/确定性**
- D1 相同输入重复调用 `arbitrate()` 输出完全一致。
- D2 审计 JSONL 字段完整、可复算每个候选的最终名次与原因。

---

## 11. 回滚预案
- 新行为由 env 开关控制，默认等于旧行为（排序补丁除外）。恢复旧名额还需恢复脚本与 cron 参数。
- Stage A/B/C 各自可独立回滚（`ROUTER_FLIP_EXEMPT=0`、`ROUTER_CONFLICT_KEEP_BEST=0`、`MIN_SIGNAL_PERSIST_BARS=0`）。
- 灰度顺序：先 `shadow`（只记录不拦截）→ 微仓 `live` 验证 → 全量。
- 严禁在实盘与 demo 并发运行同一账户实例。

---

## 12. 裁定状态 / 开放问题

### 12.1 已裁定（Owner 拍板，2026-12-29）
| # | 议题 | 裁定 | 落地约束 |
|---|---|---|---|
| R1 | 反手是否占单轮名额 | **不占**（净额零） | 见 6.4 三条实现约束 |
| R2 | `live=1` 是否含"替换类"下单 | **仅新开仓计名额**，反手不计 | 6.4 |
| R3 | `MIN_SIGNAL_PERSIST_BARS` 先验值 | **N=2**，先 shadow 后放量 | 6.6 两实现要点 |
| R4 | 配置机制（demo/live 共用同一 profile） | **同意全部变更** | 第 7 节；优先级链不含已删的 run.env 层级 |
| R5 | `HIGH_CORRELATION` | **Deferred，非本迭代** | spec 三处同步收敛（枚举 / 测试 / 影子日志契约） |
| R6 | SL/TP 空间、R:R、点差入排名 | **非目标，延后下一迭代** | 2.2；先补 `sl_pips` / `spread` 落盘 |
| R7 | 反手是否受方向守卫 | **受**（反手翻转带符号敞口） | 6.4；判定时先移除旧方向 |
| R8 | 持续期闸门位置 | **移至 S2**（仲裁/轮换/截断之前）；所有候选先计数再过滤 | 第 5 节 |
| R9 | 同 quote 冲突处理 | **不另设消解器**，方向守卫覆盖；守卫 + 币种桶单次遍历 | 6.2 |
| R10 | 名额开关 | **删 `ROUTER_ENFORCE_CAP`，加 `ROUTER_FLIP_EXEMPT`**（默认 0=旧行为） | 第 7 节 |
| R11 | 持续期计数重置 | **漏跑一个决策周期即重置为 1** | 6.6 |
| R12 | 反手与币种桶/持续期闸门 | **两者均豁免** | 6.2、6.6 |
| R13 | 执行顺序 | **反手 → 轮换 → 新开仓** | 第 5 节 |

### 12.2 待定项（均已给默认处理，不阻塞开发）
1. **`USE_TOP_PAIRS_ONLY` 重复计权**：`gap` 同时进入预筛、共识票和 `S` 项。**决定：本迭代两者都不改，先记录 `score_parts` 再评估。** 依据：`S` 是否"几乎无区分度"尚未验证（最小 gap 0.93 时 `S` 仍约 27–100）；且降 `W_S` 会使 `FINAL` 相对信念阈值与 `ROTATION_DELTA` 整体偏移。数据到位后再在方案 A（降 `W_S`）/ B（去预筛）间选。
2. **`ROUTER_ORDER_LEGACY` 旧顺序 A/B 开关**：**默认不加**（对照用，低优先）。
3. **`_rank_limit` 日志字段**：**默认保留**作审计（不再作唯一约束）。
4. **`fx_trade_bot.py`（历史遗留）清理**：**只改 v685**；建议同步把 `Dockerfile` CMD 指向 v685（另案）。
5. **反手被守卫拒绝时**：默认**保留原仓、不平不反**（6.4）；若日后改"只平不反"另立开关。
6. **实盘每日开仓上限**：因名额按单轮计（live=1 约 2.5h 可开满 10 仓），**列入观察**，先靠 `score_parts`/影子日志评估，本迭代**不加硬上限**。

### 12.3 观察项（不改代码，记入影子日志）
- **FINAL 跨 pair 可比性**：排序 `c[0]=-FINAL` 降序成立的前提是 `FINAL` 跨 pair 可比；若不同 regime 下权重口径漂移，排序仍可用但解释力下降——记入影子日志观察即可，本迭代不改代码。
- **强弱缺失值语义**：本迭代不引入新强弱矩阵；但现有 `build_top_pairs` 已在消费强弱值，文档须写明既有 **"Top-N 为空 → 回退全池扫描"** 路径的缺失值语义，避免把 v0 模板问题错误类推为"本系统不存在该问题"。

---

## 附录 A：决策清单（中英对照 Decision Register）

| # | 决策 Decision | 取值 Choice | 状态 Status |
|---|---|---|---|
| 1 | 目标形态 Form | 收敛现有四段为单一仲裁入口 Converge existing four stages into one arbiter | 已同意 Agreed |
| 2 | 全市场强弱矩阵 Full strength matrix | 不引入 Not introduced | 已同意 Agreed |
| 3 | 并发容量 Max capacity | 维持 10 Keep 10 | 已同意 Agreed |
| 4 | 单轮名额 Entries/run | ~~live=1, demo=3（按轮 per run）~~ → **统一 live=demo=1（实现取代，见 §7 勘误）** | 已被取代 Superseded |
| 5 | 名额控制位置 Where | ~~环境轴（`MAX_ENTRIES_LIVE/DEMO` + `--live`），非 profile/CLI~~ → **单一 `MAX_ENTRIES`（CLI > run.env > 默认 1），非 profile/CLI** | 已被取代 Superseded |
| 6 | 最短持续期 Min persist | 新增 `MIN_SIGNAL_PERSIST_BARS`（默认关，先验 N=2） | 已同意 Agreed |
| 7 | 反手名额 Flip quota | 不占新名额，但受方向守卫约束 Exempt from quota, not from guard | 已同意 Agreed |
| 8 | 冲突消解 Conflict | 经方向守卫保留最高分兼容者 Keep best via direction guard | 已同意 Agreed |
| 9 | 相关性拦截 Correlation (`HIGH_CORRELATION`) | Deferred，非本迭代 Deferred, out of scope | 已同意 Agreed |
| 10 | SL/TP·R:R·点差入排名 Cost/RR in ranking | 非目标，延后下一迭代 Deferred to next iteration | 已同意 Agreed |
| 11 | `USE_TOP_PAIRS_ONLY` 重复计权 Double-count | 本迭代不改；先记录 `score_parts` 再选 A/B Deferred | 延后 Deferred |
