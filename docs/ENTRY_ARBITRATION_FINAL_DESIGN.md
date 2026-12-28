# 单轮入场仲裁（Entry Arbitration）最终设计与开发文档

| 项目 | 内容 |
|---|---|
| 版本 | v1.1（多数裁定已确认；待 `USE_TOP_PAIRS_ONLY` 方案拍板后定稿） |
| 日期 | 2026-12-29 |
| 状态 | **DRAFT — 待英文版外部审核（Claude）+ 剩余方案拍板后定稿；未定稿前不进入编码** |
| 适用入口 | `fx_trade_bot_v685.py`（唯一实盘入口）；`config_profile.json`；`run.env`；`utils/` |
| 关联文档 | `Multi_pair_portfolio_router_v0.md`、`Multi_Pair_Portfolio_Router_Implementation_Spec.md`、`review_multi_pair_entry_selection.md`、`candidate-ranking-fix.patch` |

> 原则：**文档先行、范围最小、行为可逆、可审计**。凡新增逻辑必须有对应 env 开关（默认关或等于旧行为），一键回滚。

---

## 1. 背景与问题定义

当前 `fx_trade_bot_v685.py` 的入场决策已具备"扫描多对 → 算分（`FINAL`）→ 排序 → 依次下单"的雏形，但**缺少一个统一、有界、可审计的最终仲裁层**。具体缺陷（均已在代码中核实）：

| 编号 | 缺陷 | 位置 | 后果 |
|---|---|---|---|
| D1 | 执行循环不消费 `_rank_limit` | `fx_trade_bot_v685.py:4533` 计算，`:4604` 循环全量遍历、无 `break` | `FINAL` 排序只影响"先开哪几笔"，不影响"开几笔"；单轮几乎开满 |
| D2 | 候选按扫描顺序执行 | `:4604` 循环按 `all_candidates` 列表序 | `MAX_OPEN/MAX_ENTRIES` 可能让弱信号先占位 |
| D3 | 币种冲突"整组清空" | `:4327-4359` | 同 quote 组出现双向信号时，强弱候选一起被丢弃，不保留最高分兼容者 |
| D4 | 单轮名额被 run.env 顶到 10 | `run.env:56` `MAX_ENTRIES=10` 覆盖 profile 的 3 | 与"择优/节流"目标冲突 |

> 说明：审查报告中"已有持仓未纳入敞口仲裁"在**当前版本已部分成立/部分过时**——B2 币种桶（`:4367`）与 D1 方向守卫（`:4397`）**确实读取了持仓**，但二者**默认关闭**，且仅做"计数/方向"，**未使用 `risk_usd` 做金额上限**。

**核心命题**：把现有四段串行逻辑（conflict / B2 / D1 / rotation）**收敛为单一仲裁入口**，并让执行路径**真正只开被批准的候选、且数量受单轮名额硬约束**。

---

## 2. 目标与非目标

### 2.1 目标
1. **单一仲裁入口**：`all_candidates` 构建后 → 一个纯函数完成排序 + 敞口仲裁 + 名额截断，返回 `(approved, rejected_with_reason, audit)`。
2. **容量与节流解耦**：`MAX_OPEN`（并发容量，维持 10 不动）≠ `MAX_ENTRIES`（单轮新开名额）。
3. **环境化名额**：`live(profile 3) = 1`，`demo(profile 1/2) = 1~3`，由 **profile 静态控制**，不在 CLI 传。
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
- **测试须用真实 11 元 schema**：补丁测试用了 5 元伪元组（只用 `c[0]`/`c[3]` 能跑通），但真实元组是 11 字段，存在 schema 漂移风险；本次单测必须构造真实 11 元元组。

> **LIVE 入口确认（已核实 shell 脚本）**：实盘/演示唯一入口均为 **`fx_trade_bot_v685.py`**（`clear_cd_and_run.sh:26`、`launch_dual_bot.sh:79`、`launch_fcv2_demo.sh:18`）。`fx_trade_bot.py` 为**历史遗留、不在运行路径**。故本文所有改动与验收**仅以 v685 为准**；补丁同时改两个文件属冗余，落地时只改 v685（避免改到死代码）。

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
| `MAX_ENTRIES` | profile `MAX_ENTRIES_THIS_RUN`=3 | **10** | 单轮新开名额（**本次要改**） |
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

---

## 4. 目标架构

### 4.1 分层
```
utils/entry_arbitration.py      ← 纯核心（无 I/O、无副作用、可单测）
    rank_candidates()           # 排序（已有补丁）
    resolve_quote_conflicts()   # 合并 D3：同 quote 冲突保留最优
    apply_currency_bucket()     # B2：币种计数上限
    apply_direction_guard()     # D1：方向敞口守卫
    truncate_to_cap()           # 名额截断（新）
    reserve_rotation_slot()     # 轮换槽位归属（已有补丁）
    arbitrate()                 # 单一入口：按固定顺序调用上述并返回 audit

main()（fx_trade_bot_v685.py）  ← 薄编排（仅 Broker 副作用：平仓/下/挂单）
    Step: 构建 all_candidates（现有，不动）
    Step: arbitrate(all_candidates, open_pos, held_scores, cfg) -> approved/audit
    Step: rotation（需 broker 平仓）→ reserve_rotation_slot → 再次 arbitrate
    Step: 执行循环仅消费 approved（替换 :4604 的 all_candidates 遍历）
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

| 步骤 | 名称 | 输入 | 输出 | 现状 |
|---|---|---|---|---|
| S0 | 候选收集 | 各 pair 特征 | `all_candidates` | 现有 `:3577+` |
| S1 | 排序 | `all_candidates` | 按 `FINAL` 降序（稳定，tie 保扫描序） | 补丁新增 |
| S2 | 单对硬过滤 | — | 数据/白名单/冷却/已持仓 | 现有 `:3588-3644` |
| S3 | 币种敞口仲裁 | 候选 + 持仓 | 去重后候选 | **合并 D3+B2+D1** |
| S4 | 轮换 | 满额时 | 平最弱仓，槽位归属触发者 | 现有 `:4465-4529`，改造 |
| S5 | 名额截断 | 候选 | `approved`（长度 ≤ cap） | **新增** |
| S6 | 最短持续期闸门 | 候选 | 过滤未达龄候选 | **新增（默认关）** |
| S7 | 执行 | `approved` | 下单 | 现有 `:4604`，改造为只遍历 approved |

---

## 6. 规则细节

### 6.1 排序（S1）
- 规则：`sorted(candidates, key=lambda c: c[0])`（`c[0]=-FINAL` 升序 = FINAL 降序）。
- 稳定性：Python `sorted` 稳定，**同分保持扫描顺序**（可复现）。
- 依据补丁 `utils/candidate_ranking.py::rank_candidates`。

### 6.2 币种敞口仲裁（S3）——本次重点
**统一为"先冲突消解、再计数上限、再方向守卫"三段，且全部保留最高分兼容者。**

**(a) 同 quote 冲突（替换 D3"整组清空"）**
- 旧行为：同 quote 组同时出现 `BUY`/`SELL` → 整组删除。
- 新行为：对同 quote 组内**方向相反**的候选，**保留 `FINAL` 最高者**，其余标 `REJECTED: QUOTE_DIR_CONFLICT`。只有当组内某方向**没有任何**候选能通过后续校验时才整体让位。

**(b) 币种桶计数上限（B2，方向无关）**
- 计数 = 已持仓币种出现次数 + 本轮已接受候选；同一 pair 已在持仓则不再计（反手不增敞口）。
- 逐候选按 `FINAL` 降序纳入，纳入后若任一币种计数 `> MAX_PER_CURRENCY` → 标 `REJECTED: CCY_BUCKET`。

**(c) 方向守卫（D1，方向感知）**
- 以 base/quote 带符号净敞口为准：候选在某共享币种上的方向与现有净敞口相反 → 标 `REJECTED: CCY_DIR_CONFLICT`（方向未知的持仓币种保守视为冲突）。
- 优先级：**方向冲突 > 计数上限 > 同 quote 冲突**（更严格者先判，避免歧义）。

> 三段均**含现有持仓**与**本轮已接受候选**（消除"只看本轮"的偏差）。

### 6.3 轮换槽位归属（S4）
- 触发条件（维持现状）：`MAX_OPEN` 满额、存在未持仓候选 `FINAL ≥ 最弱持仓 FINAL + ROTATION_DELTA`、持有 ≥ `ROTATION_MIN_HOLD_BARS`、非深亏豁免。
- **槽位归属**：释放的槽位**只给触发轮换的候选**（`reserve_rotation_slot`），同时剔除被换出 pair 的本轮候选；已有持仓的反手候选保留在触发者之后（其不占新名额）。目的：防止弱候选在触发者下单失败后"捡漏占位"。

### 6.4 反手（flip）名额语义（**已拍板：不占新名额**）

**机制说明（为什么不占）**
- 反手是"先平后开"的**一对一换向**：平掉 `USD_JPY LONG` 后立刻开 `USD_JPY SHORT`。对组合而言**币种集合与数量不变**（敞口方向翻转但净额结构不变），因此它本质**不是"新增一个仓"**，不应消耗 `MAX_ENTRIES` 单轮新开名额。
- 若把反手计入名额，会出现两类副作用：① `live cap=1` 时，一次反手就把当轮**唯一名额**用掉，真正的新信号被挤掉；② 反手是**风险处置动作**（趋势反转时主动换向），把它与"择优选新仓"放进同一名额池竞争，会让风控动作被节流——与"趋势反转期优先控风险"的初衷相悖。
- 与 `MAX_OPEN` 的关系：反手"一进一出"占用一个槽位，天然不违反容量（[`_flip_exec_plan` 已用 `open_pos_count - 1` 计入释放的槽位](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2537)）。

**现状缺陷（需修）**
- `:4761` / `:4778` 对 `_action` **无差别**执行 `entries_this_run += 1` → FLIP 也自增。
- `_flip_exec_plan()` 的 `max_entries` 闸门（[`:2540`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2540)）当前对 FLIP 同样返回 SKIP。
- 后果：反手挤占新开名额；`live cap=1` 时当轮无法再开任何新仓。

**目标语义（已拍板，附三条实现约束）**
1. **闸门只对 OPEN 生效**：`max_entries` 闸门改为只对 `_action == "OPEN"` 判定；FLIP **不**因此 SKIP（`MAX_OPEN` 闸门保留，且仍走 `_flip_exec_plan` 的"**先确认反向单可执行、再平仓**"保护，防 naked-short）。
2. **计数分离**：新增 `flip_count_this_run`（**纯审计，不参与任何 cap**）；[`:4761`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4761)/[`:4778`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4778) 改自增它；[`:4700`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4700) 保持自增 `entries_this_run`。cap 判定只看 `entries_this_run >= cap`；反手**永不因 cap 被拦**。
3. **同轮顺序 + churn 告警**：同轮处理**先 FLIP 后 OPEN**（风控动作不被择新仓挤占）；同轮多笔 FLIP **不设硬上限**（`FLIP_LOCK_HOURS=2` 已跨轮节流），但日志打印 `flip_count` **计数告警**，便于发现震荡期 churn。
- 审计字段 `was_flip` / `counts_toward_cap` 落盘（见第 8 节），用于事后核验豁免是否被滥用。

### 6.5 单轮名额（S5）
- `cap = MAX_ENTRIES if MAX_ENTRIES > 0 else MAX_OPEN`。
- `approved = 去重后候选[:cap]`（**硬截断**，执行循环只遍历 `approved`）。
- **失败可见性（强制）**：第一名下单失败须落 `reason = ORDER_FAILED`，本轮名额**留空**，并输出 **Telegram/日志告警**——不得静默消耗一轮名额后无任何动作。
- 补位规则（明确）：**默认不允许**被截断的候选在更高分候选下单失败后补位（**赢家通吃**、避免"静默降级"）。未来若开放补位，单独加 `ALLOW_FILL_IN=False`（**默认关**），**不与 cap 逻辑混写**。

### 6.6 最短持续期闸门（S6，默认关）
- 新增 env `MIN_SIGNAL_PERSIST_BARS`（整数，默认 `0`=关）。
- 语义：每个候选需在**连续 N 个决策周期**内重复出现（同 pair、同方向）方可开仓。计数落盘于 `logs/signal_persist_{profile}_{env}.json`（provider 复用现有状态文件风格，避免新增本地状态文件）。
- 与现有机制区分（三者边界，互不替代）：本闸门是**入场前的"信号龄"**；`ROTATION_MIN_HOLD_BARS=8` 是 **eviction 侧的持有保护**；`set_cooldown`/post-exit lock 是**事后**冷却。
- **先验值（已同意）**：`N=2`（2×15m=30min 确认窗），先 `shadow` 记录不拦截。
- **实现要点 1（持久化）**：计数**必须持久化到 state 文件**（参照 `cooldown_state.json` 写法），key 含 **pair + 方向**；cron 漏跑/重启**不得清零或误累积**。
- **实现要点 2（先影子攒样本）**：影子阶段**先只落计数、不拦截**；攒够样本（建议 **≥20 个被闸门拦截的候选**对照事后走势）再开启默认值。

### 6.7 保留项（不动）
- `USE_TOP_PAIRS_ONLY` 预筛：**保留**，但日志与审计须显式标注"候选池为 Top-N 预筛子集，非全市场"。是否改全池另案。
- `watchdog`/`MAX_HOLD_BARS=0`/scale-out：不动。

---

## 7. 配置矩阵

### 7.0 关键修正：demo/live 共用同一 profile

核查 `launch_dual_bot.sh:123-131`：**demo 与 live 两条腿使用同一个 `-p <PROFILE>`，仅 live 腿加 `--live`**。因此：

> **"demo=3、live=1" 无法用 profile 级 `MAX_ENTRIES_THIS_RUN` 表达**（同一 profile 被两腿共用），也无法用 run.env 单独表达（同样共享）。

→ 必须用**环境轴（`--live` 标志）**区分。方案：新增两个环境标量 `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO`，由 `--live` 选择。

### 7.1 变更项
| 项 | 旧 | 新 | 作用域 | 回滚 |
|---|---|---|---|---|
| `run.env:MAX_ENTRIES` | `10` | **删除该行** | 全局 | 恢复该行 |
| `run.env:MAX_ENTRIES_LIVE`（新增） | — | **1** | live 腿 | 删行 |
| `run.env:MAX_ENTRIES_DEMO`（新增） | — | **3** | demo 腿 | 删行 |
| `clear_cd_and_run.sh` 的 `--max-entries 10` | 10 | **删除该参数** | 脚本 | 恢复 |
| `MIN_SIGNAL_PERSIST_BARS`（新增） | — | `0`（关） | 全局 | 设 0 |
| `ROUTER_ENFORCE_CAP`（新增） | — | `0`（关=旧行为，循环不截断） | 全局 | 设 0 |

> **为何删除 run.env 的 `MAX_ENTRIES`**：它把 profile 的 3 顶成 10，是 D4 的根因。
> **为何删除 `clear_cd_and_run.sh` 的 `--max-entries 10`**：CLI 优先级最高，脚本里这个参数会**再次**覆盖为 10；不改它，前面所有 profile/env 设定全部失效。
> **为何 live=1**：`live`（`--live`，账户 `-003`）单轮只放行 1 个新开仓（严格 Top-1）；`demo` 允许 3 用于观察与压力测试。

### 7.2 优先级（修订）
```
MAX_ENTRIES:  CLI(-m) > (MAX_ENTRIES_LIVE(=1) if --live else MAX_ENTRIES_DEMO(=3)) > MAX_OPEN
MIN_SIGNAL_PERSIST_BARS:  run.env > config profile > 默认 0
ROUTER_ENFORCE_CAP:       run.env > 默认 0
```

### 7.3 启动日志要求（可排查性）
启动时必须同时打印每个名额相关量的 **有效值 + 来源**（现有 `MAX_OPEN`/`MIN_GAP` 已这么做，`MAX_ENTRIES` 扩展到 `MAX_ENTRIES_LIVE/DEMO` 后须同样处理），避免排查时拿错配置当依据：
```
🔢 MAX_ENTRIES: <值> (source: <CLI -m | MAX_ENTRIES_LIVE | MAX_ENTRIES_DEMO | MAX_OPEN>)
```

> **dry-run 核查**：切 `--live` 轴后，须确认 **DEMO=3 在 `DRY_RUN=1` 下不产生任何真实订单副作用**（仅打印命令、不下单）。

---

## 8. 审计字段

每个候选一行 JSONL（`logs/entry_arbitration_{profile}_{env}.jsonl`），字段：

| 字段 | 说明 |
|---|---|
| `ts` / `snapshot_run_id` | 时间 / 本轮 ID |
| `pair` / `oanda` / `direction` | 身份 |
| `final` | 原 `FINAL` |
| `rank` | S1 排序名次 |
| `base_ccy` / `quote_ccy` | 币种拆分 |
| `net_exposure_after` | 若接受，接受后的多币种净敞口 |
| `decision` | `APPROVED` / `REJECTED` |
| `reject_reason` | `QUOTE_DIR_CONFLICT` / `CCY_BUCKET` / `CCY_DIR_CONFLICT` / `QUOTA_EXCEEDED` / `PERSIST_BARS_NOT_MET` / `STALE_GAP...` 等 |
| `was_flip` | 是否反手（用于 cap 语义核验） |
| `counts_toward_cap` | 是否计入单轮名额 |
| `quote_ts_ms` | 行情时间戳（未来快照对齐预留） |
| `order_result` | `OK` / `FAILED` / `DRY_RUN` / `SKIP`（执行回填） |

---

## 9. 开发阶段与验收

### Stage A — 排序与名额语义（最小可逆步）
| 项 | 内容 |
|---|---|
| 改动 | 落库补丁 `rank_candidates` + `reserve_rotation_slot`；执行循环改为只遍历 `approved`；`entries_this_run` 仅 OPEN 自增 |
| 文件 | `utils/entry_arbitration.py`(或沿用补丁 `utils/candidate_ranking.py`)、`fx_trade_bot_v685.py`、`tests/` |
| 开关 | `ROUTER_ENFORCE_CAP`（默认 0=旧行为） |
| 验收 | 见 10 中 A1-A5 |

### Stage B — 敞口仲裁收敛（D3 修复）
| 项 | 内容 |
|---|---|
| 改动 | `resolve_quote_conflicts` 替换"整组清空"；B2/D1 迁移入纯核心，语义不变 |
| 开关 | 沿用 `MAX_PER_CURRENCY` / `CCY_DIR_GUARD`；新增 `ROUTER_CONFLICT_KEEP_BEST`（默认 0=旧整组清空） |
| 验收 | 见 10 中 B1-B4 |

### Stage C — 最短持续期与观测
| 项 | 内容 |
|---|---|
| 改动 | `MIN_SIGNAL_PERSIST_BARS` 闸门（先 shadow）；审计 JSONL 落盘 |
| 开关 | `MIN_SIGNAL_PERSIST_BARS`（默认 0） |
| 验收 | 见 10 中 C1-C2 |

### 9.1 影子模式度量（放量前置门槛）
仅"产出对比日志"不足以判定好坏，须定义指标后再放量：
- **拦截率** = `REJECTED / (APPROVED + REJECTED)`；
- **被拦候选事后胜率**（用未来 N bar 的价格/FINAL 回看，判断被拦是否"拦对了"）；
- **误杀率**（被拦但事后为赢的比例）——尤其 B2/D1 在震荡期可能误挡新仓；
- **反手豁免影响** = 放行新开数在开启/关闭 flip 豁免下的差异。

门槛：误杀率低于阈值、且被拦候选事后胜率显著低于放行候选，方可从 shadow 放量到微仓实盘。

### 9.2 测试基线
仓库存在**既有失败的测试**（非本次引入）。本次改动的验收口径为"**新增用例全过 + 无新增失败**"，并对既有失败项标注（修复或标 expected-failure），避免长期以"无新增失败"兜底而掩盖回归。

---

## 10. 验收与测试用例（确定性）

**A. 排序与名额**
- A1 升序扫描 `EUR_USD(52)`、`GBP_JPY(61)`、`AUD_JPY(88)` → 排序为 `AUD_JPY, GBP_JPY, EUR_USD`。
- A2 同分保持扫描序。
- A3 `cap=1` 时执行路径**只开 1 个**（且为最高分）。
- A4 反手候选**不占** `MAX_ENTRIES` 名额；`OPEN` 占。
- A5 高名次候选下单失败 → 默认**不补位**（`approved` 已截断）。

**B. 敞口仲裁**
- B1 同 quote 双向信号 → 保留最高分，其余标 `QUOTE_DIR_CONFLICT`。
- B2 已有 `SHORT EUR_JPY` 时，同轮 `SHORT GBP_JPY` 触发 `CCY_BUCKET` 被拦（`MAX_PER_CURRENCY` 生效）。
- B3 已有 `LONG USD_JPY` 时，`SHORT EUR_JPY` 触发 `CCY_DIR_CONFLICT`（方向守卫生效）。
- B4 缺失强弱值时：候选标记无效（不当中性 0 处理），落 `reject_reason`。

**C. 持续期**
- C1 `MIN_SIGNAL_PERSIST_BARS=2`：第 1 轮首次出现 → 不入选；第 2 轮复现 → 入选。
- C2 开关=0 时行为与旧版一致。

**D. 回放/确定性**
- D1 相同输入重复调用 `arbitrate()` 输出完全一致。
- D2 审计 JSONL 字段完整、可复算每个候选的最终名次与原因。

---

## 11. 回滚预案
- 全部新行为由 env 开关控制，默认等于旧行为；`run.env` 单文件即可回滚。
- Stage A/B/C 各自可独立回滚（`ROUTER_ENFORCE_CAP=0`、`ROUTER_CONFLICT_KEEP_BEST=0`、`MIN_SIGNAL_PERSIST_BARS=0`）。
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

### 12.2 仍待裁定
1. **`USE_TOP_PAIRS_ONLY` 重复计权**：`gap` 同时进入 ①`build_top_pairs()` 硬门槛（按 `gap_abs` 排序）②共识票 `strength_dir` ③ FINAL 的 `S=|gap|/3.5×100×W_S`；预筛池内 gap 已被 `min_gap` 压到同一区间，`S` 区分度很低却仍占权重。**推荐方案 A**：保留预筛，FINAL 中 `W_S` 置 0 或减半（`S` 只作门槛、不作区分项），权重改动进 `run.env` 开关、默认可回退旧行为。备选方案 B：彻底去预筛，先实测全池拉取/打分耗时再切。无论选哪条，6.7 的"标注非全市场"必须保留。
2. **`ROUTER_ORDER_LEGACY` 旧顺序 A/B 开关**：是否新增（用于新旧顺序对照）。低优先。
3. **`_rank_limit` 日志字段**：是否保留（作审计，不再作唯一约束）。
4. **`fx_trade_bot.py`（历史遗留）是否清理**：建议**只改 v685**，忽略旧文件。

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
| 4 | 单轮名额 Entries/run | live=1, demo=3 | 已同意 Agreed |
| 5 | 名额控制位置 Where | 环境轴（`MAX_ENTRIES_LIVE/DEMO` + `--live`），非 profile/CLI Env-axis, not profile/CLI | 已同意 Agreed |
| 6 | 最短持续期 Min persist | 新增 `MIN_SIGNAL_PERSIST_BARS`（默认关，先验 N=2） | 已同意 Agreed |
| 7 | 反手名额 Flip quota | 不占新名额 Does not consume new-entry quota | 已同意 Agreed |
| 8 | 冲突消解 Conflict | 保留最高分兼容者 Keep best compatible | 已同意 Agreed |
| 9 | 相关性拦截 Correlation (`HIGH_CORRELATION`) | Deferred，非本迭代 Deferred, out of scope | 已同意 Agreed |
| 10 | SL/TP·R:R·点差入排名 Cost/RR in ranking | 非目标，延后下一迭代 Deferred to next iteration | 已同意 Agreed |
| 11 | `USE_TOP_PAIRS_ONLY` 重复计权 Double-count | 方案 A（保留预筛 + FINAL 中降权 S）/ B | 待审批 Pending |
