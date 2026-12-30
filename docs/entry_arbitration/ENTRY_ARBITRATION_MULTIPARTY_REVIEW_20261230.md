# Entry Arbitration — 多方评审结论与实施计划（正式合并 · 中英双语）
# Entry Arbitration — Consolidated Multi-Party Review & Implementation Plan (Bilingual)

| 项 / Item | 值 / Value |
|---|---|
| 版本 / Version | 2.1（合并正式版 · Consolidated；修 编号/`MAX_OPEN`/验收门槛/链接 后 · Owner 决策稿） |
| 日期 / Date | 2026-12-30 |
| 类型 / Type | 评审 + 实施计划（**非**实现变更 / Review + plan, **no** code change） |
| 入口 / Entry | `fx_trade_bot_v685.py` |
| 权威规格 / Authoritative spec | `docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md`(v1.4 ZH) + `..._EN.md` |
| 已交付 / Delivered | `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md`（Stage A/B/C 实现总结） |
| 审核方 / Reviewers | TRAE → ChatGPT → CodeGPT → Dola |
| 核验范围 / Scope | `run.env`、`fx_trade_bot_v685.py`、`utils/entry_arbitration.py`、`utils/candidate_ranking.py`、设计/总结文档（**未查 / not examined**：`Dockerfile`、`strategy_decision.py`） |
| 风格 / Style | 工程评审；发现 / 计划 / 验收 / 风险 分离；可审计 / Engineering review; findings / plan / acceptance / risk separated; audit-friendly |
| 链接 / Links | 本文档内链接均为**仓库相对路径**（便于归档；相对 `docs/entry_arbitration/`） |

---
---

# 第一部分 · 中文版（Part 1 · Chinese）

## 1. 设计演进链（Evolution chain）

| # | 产出（相对 `docs/entry_arbitration/`） | 相对地位与要点 |
|---|---|---|
| 1 | `Multi_pair_portfolio_router_v0.md` + `Multi_Pair_Portfolio_Router_Implementation_Spec.md` | **提案层**。全量 PortfolioRouter：货币强弱矩阵 + 快照屏障 + 相关性去重。 |
| 2 | `../review_multi_pair_entry_selection.md` | **现状审查层**。对现有实盘代码的 P1/P2/P3 评审；结论："已有 扫描→算分→排序→下单 雏形，缺 最终仲裁层"。 |
| 3 | `ENTRY_ARBITRATION_FINAL_DESIGN.md`(v1.4 ZH) + `..._EN.md` | **权威规格层**。把 #1 收敛为单一 `arbitrate()` 入口 + 名额/容量解耦 + 最短持续期闸门；相关性/强弱矩阵与快照屏障标 Deferred。 |
| 4 | `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md` | **实现层**。Stage A/B/C 实现总结，含反手安全修复（`ROTATION_AFTER_FLIP`/`POST_FLIP_QUERY_FAILURE`）。 |
| 5 | 本文档（多方交叉审核 → 结论收敛） | **评审与计划层**。TRAE（初评）→ ChatGPT（一次修正）→ CodeGPT（二次核验）→ Dola（正式合并规格）。 |

> 阅读顺序：#1 提案 → #2 现状差距 → #3 规格 → #4 实现 → #5 评审与计划。

## 2. 发现表 F1–F8

| # | 级别 | 核验结论 | 证据（文件:行） |
|---|---|---|---|
| F1 | 高 | `ROUTER_CONFLICT_KEEP_BEST=0` → 旧"同 quote 组整组清空"仍执行且**先于** S3 方向守卫；**D3 修复未生效** | [run.env:83](../../run.env#L83) · [v685:4667-4710](../../fx_trade_bot_v685.py#L4667-L4710) |
| F2 | 高 | 安全修复（场景 `ROTATION_AFTER_FLIP` / `POST_FLIP_QUERY_FAILURE` / `NET_EXPOSURE_COUNTERFACTUAL`）**仅被源码/AST 断言覆盖**，无端到端场景（bot 不可 import） | [总结 §10:183-187](ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md#L183-L187) |
| F3 | 中 | 文档漂移：设计正文勘误未回写（§2.1.3 `demo=3`、§3.3 `MAX_ENTRIES=10`）；总结快照过期（§6 表、§7.2/§10 `quote_ts_ms=null`） | [设计:54](ENTRY_ARBITRATION_FINAL_DESIGN.md#L54) · [:99](ENTRY_ARBITRATION_FINAL_DESIGN.md#L99) · [总结:104-113](ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md#L104-L113) |
| F4 | 中 | 影子指标只覆盖 S2 持续期闸门（`persist_shadow_*.jsonl`）；守卫/桶/截断的"误杀率"只进仲裁 JSONL，缺离线口径 | [v685:4656](../../fx_trade_bot_v685.py#L4656) |
| F5 | 中 | `USE_TOP_PAIRS_ONLY=True` 评分前预筛 pair；审计**无 `candidate_pool`** → 无法仅凭日志区分全量/Top-N | [v685:475](../../fx_trade_bot_v685.py#L475) · [:3079](../../fx_trade_bot_v685.py#L3079) |
| F6 | 低 | 旧整组清空（else 分支）与 `arbitrate_exposure` 并存 → **这是 KEEP_BEST 的一键回滚路径**，非缺陷 | [v685:4663-4675](../../fx_trade_bot_v685.py#L4663-L4675) |
| F7 | 低 | `reserve_rotation_slot` 的 `held` 分支不可达（`_new_pending` 已排除 `_flip_ids`）→ **防御性保留**，非缺陷 | [candidate_ranking.py:13-27](../../utils/candidate_ranking.py#L13-L27) |
| F8 | 低 | `Dockerfile` CMD 仍指 `fx_trade_bot.py`；`strategy_decision.py` 非实盘路径 → **另案，未逐条验证** | — |

**核验结论汇总 / Verification summary**：8 项发现中 **F1–F7 共 7 项已核实成立**；**F8 未核实、暂不纳入成立项**（`Dockerfile` 与 `strategy_decision.py` 不在本次核验范围）。

**编号约定 / Naming convention**：`F1–F8` **仅用于发现编号**。Stage F 的**测试场景**一律使用名字，避免与发现编号混淆：
`ROTATION_AFTER_FLIP`、`POST_FLIP_QUERY_FAILURE`、`NET_EXPOSURE_COUNTERFACTUAL`、`POST_FLIP_S3_RERUN`、`CCY_DIR_GUARD_SAME_QUOTE`、`HELD_DUPLICATE_SIGNAL`。

**审方补充**：`arbitrate_exposure` 对**已持仓候选**直接 `kept.append` 跳过检查，而上游 `_flip_ids = _pending_flips.get(...) is not None OR open_pos_by_oanda.get(...)` → **"已持仓但非反手"的候选也绕过 S3**（当前语义大概率正确，须由 Stage F 的 `HELD_DUPLICATE_SIGNAL` 锁定）。[entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) · [v685:5044-5048](../../fx_trade_bot_v685.py#L5044-L5048)

**表述收紧（三方共识）**：
- Stage B 生效面 = **KEEP_BEST 关、旧整组清空仍在**；方向守卫（`CCY_DIR_GUARD=1`）与币种桶（`MAX_PER_CURRENCY=3`）在后续仲裁生效；Stage C 持续期闸门**实仓拦截**。
- `quote_ts_ms` **不可当作市场快照时间**：live 路径为本机 `time.time()`，回退为最后一根数据行 DatetimeIndex；**不能**证明跨 pair 快照对齐。
- F1 预期行为 = `arbitrate_exposure` 按 FINAL 降序一次遍历、**同时**校验方向守卫与币种桶，**非**独立 quote 组仲裁器。
- 现状措辞 = **"Top-N 预筛子集内的排序与仲裁"**；"全市场择优"仅作 Deferred 目标。

## 3. 当前生产生效配置快照（Effective Config Snapshot）

> 来源：`run.env` 现值 + 代码/profile；用于替代总结 §6 的过期快照。

| 键 Key | run.env 现值 | 代码默认 | 生效? | 来源/备注 |
|---|---|---|---|---|
| `MAX_ENTRIES` | 注释（[:66](../../run.env#L66)）→ 1 | 1 | ✅ 1 | CLI > run.env > 默认；profile `MAX_ENTRIES_THIS_RUN` 不咨询 |
| `MAX_OPEN` | 10（覆盖值） | **profile 基值 6**（非"代码默认 10"） | ✅ 10（基值，动态可再调） | 优先级 CLI > run.env > profile；[run.env:56](../../run.env#L56) 把 profile 的 6 覆盖为 10。**动态调整** `MAX_OPEN_DYNAMIC`（默认 `PROFILE_ID in (2,3)`=ON，`OPT_MAX_OPEN_DYNAMIC` 覆盖）→ wide/extreme 档 `base−2`（地板 1）。[v685:359-368](../../fx_trade_bot_v685.py#L359-L368) · [:1637](../../fx_trade_bot_v685.py#L1637) |
| `ROUTER_FLIP_EXEMPT` | 1 | 0 | ✅ 1 | [:75](../../run.env#L75) |
| `ROUTER_CONFLICT_KEEP_BEST` | 0 | 0 | ❌ 旧行为 | [:83](../../run.env#L83)（D3 未生效，Stage E 才翻） |
| `MIN_SIGNAL_PERSIST_BARS` | 2 | 0 | ✅ 2 | [:96](../../run.env#L96) |
| `MIN_SIGNAL_PERSIST_SHADOW` | 0 | 1 | ✅ 实仓拦截 | [:97](../../run.env#L97) 影子明细仍写 |
| `MAX_PER_CURRENCY` | 3 | 0(关) | ✅ 3 | [:211](../../run.env#L211) |
| `CCY_DIR_GUARD` | 1 | 0(关) | ✅ | [:227](../../run.env#L227) |
| `ROTATION_ENABLED/DELTA/MIN_HOLD_BARS` | 1/25/8 | — | ✅ | [:118-121](../../run.env#L118-L121) |
| `MAX_HOLD_BARS` | 0 | 12 | ✅ 禁用到期强平 | [:108](../../run.env#L108) |
| `USE_TOP_PAIRS_ONLY` | 代码默认 True | True | ✅ 预筛 | [v685:475](../../fx_trade_bot_v685.py#L475) |

> 与总结 §6 的过期差异：`ROUTER_FLIP_EXEMPT` 0→**实 1**；`MIN_SIGNAL_PERSIST_BARS` 0→**实 2**；`MIN_SIGNAL_PERSIST_SHADOW` 1→**实 0**；`quote_ts_ms` "恒 null"→ **已填充（本机采集时刻）**；`MAX_OPEN` 快照口径由"代码默认 10"更正为"profile 基值 6 / run.env 覆盖 10 / 动态调整 ON（profile 2/3）"。

## 4. 分阶段工作分解（Stage D → F → [E 门控] → G → H）

### Stage D — 文档收口（**立即启动 · 0 代码**）
- ① 回写设计勘误：§2.1.3、§3.3 对齐"统一 1 / 旧值已被取代"；旧方案（§7.0-7.2、附录 #4/#5）**保留并标"历史决策，已被取代"**。
- ② 更新总结快照：§6 表、§7.2、§10 的 `quote_ts_ms` 与三个开关生效值 → 采用 §3 口径。
- ③ 语义收紧：设计 §8 `quote_ts_ms` 追加"本机采集时刻／非报价源时间戳／不构成跨 pair 快照对齐证明"。
- ④ 防误删标注：`v685:4663` else 注"=KEEP_BEST 回滚路径，验证期后移除"；`candidate_ranking.py` `held` 注"防御性保留"。
- 新增 **Effective Config Snapshot** 小节（照搬 §3）。

### Stage F — 行为级验证加固（**高优先级工程项**）
- **目标**：把对**反手安全修复**（`ROTATION_AFTER_FLIP`、`POST_FLIP_QUERY_FAILURE`、`NET_EXPOSURE_COUNTERFACTUAL`）的**静态 AST/源码断言**替换为**可复现的行为级场景测试**。
- **"行为级"的定义**：测试断言的对象是**经过执行编排（orchestration）后的可观察状态**（持仓/账本集合、拒绝记录 `reject_sink`、审计字段），而非源码文本或 AST 结构。
  - **必须经过可运行执行编排的场景**（驱动真实调用链，覆盖执行路径风险）：`ROTATION_AFTER_FLIP`、`POST_FLIP_QUERY_FAILURE`、`POST_FLIP_S3_RERUN`、`NET_EXPOSURE_COUNTERFACTUAL`、`HELD_DUPLICATE_SIGNAL`。其风险在执行路径（反手→重跑 S3、反手后查询异常、预执行快照反事实），**仅测抽出的纯函数无法覆盖**。
  - **可只测抽出纯函数的场景**：`CCY_DIR_GUARD_SAME_QUOTE`（方向守卫/币种桶的排序与拒绝判定；`arbitrate_exposure` 为纯函数，直接喂候选元组即可断言拒因）。此场景风险集中在判定逻辑本身，不涉及执行副作用。
- **每场景的断言边界**（输入 / 预期状态变化 / 拒绝原因 / 断言边界）：

| 场景 Scenario | 输入 Input | 预期状态变化 Expected state change | 拒绝原因 Reject reason | 断言边界 Assertion boundary |
|---|---|---|---|---|
| `ROTATION_AFTER_FLIP` | 同轮先反手 pair P，再触发跨对轮换 | P 保留，不被换出 | 轮换池排除 P（不产生 churn） | 编排后轮换池 `_rot_pool` 不含 P；P 仍在账本 [v685:5239-5241](../../fx_trade_bot_v685.py#L5239-L5241) |
| `POST_FLIP_QUERY_FAILURE` | 反手已执行，随后查询抛异常/返回空 | 保守留仓，不裸平 | `POST_FLIP_QUERY_FAILURE`（保守） | 持仓未被清空；存在"保守留仓/复核实际持仓"日志 [v685:5042-5043](../../fx_trade_bot_v685.py#L5042-L5043) |
| `POST_FLIP_S3_RERUN` | 反手已执行，本轮仍有后续新开候选 | 对后续新开仓按"反手后"真实账本重跑 S3 | 与初跑相同的 `CCY_DIR_CONFLICT`/`CCY_BUCKET` | 重跑后 `reject_sink` 拒因与"反手后"敞口一致（非"反手前"） |
| `NET_EXPOSURE_COUNTERFACTUAL` | 预执行快照 `_pre_run_open` + 本轮候选 | 审计 `net_exposure_after` = 反事实净敞口 | —（审计字段） | 手算的逐候选反事实净敞口 == 审计值 [v685:4723-4727](../../fx_trade_bot_v685.py#L4723-L4727) · [:5364](../../fx_trade_bot_v685.py#L5364) · [:5397](../../fx_trade_bot_v685.py#L5397) |
| `CCY_DIR_GUARD_SAME_QUOTE` | 同 quote 组双向候选（显式设 `MAX_PER_CURRENCY`/初始持仓/候选顺序） | 较弱方向被拒 | `CCY_DIR_CONFLICT` | `reject_sink[id(c)] == "CCY_DIR_CONFLICT"` [entry_arbitration.py:178-187](../../utils/entry_arbitration.py#L178-L187) |
| `HELD_DUPLICATE_SIGNAL` | 已持仓且同向重复信号（**非**反手） | 跳过 S3 直接保留 | 无（`kept.append`） | 该候选不被 S3 拒；与反手候选（`_flip_ids`）区分 [entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) |

### Stage E — 激活 Stage B（**DEFERRED · 硬门控**）
- **硬门槛：Stage E 只有在 Stage F 全部行为测试通过后，方可提交 L2 审批。当前保持 `ROUTER_CONFLICT_KEEP_BEST=0`。**
- 通过后：设 `ROUTER_CONFLICT_KEEP_BEST=1`。**灰度门槛（可复核）**：
  - **最低运行周期**：demo 腿**连续 ≥ 96 个 15 分钟决策周期**（≈ 1 个交易日），且期间至少经历 **1 次波动率档切换**（若有）。
  - **观察时长**：**≥ 24 小时**（与周期数取先到者）。
  - **检查的日志结果**：① `CCY_DIR_CONFLICT` / `CCY_BUCKET` 计数与候选分布预期一致；② 每 quote 组"保留结果"符合"方向守卫 + 币种桶"规则；③ **无** naked/stranded-flat 事件；④ **无**新增审计写入错误。
  - 满足以上后先翻 **demo 腿**，live 腿观察再翻；回滚 = 置 0（即时生效）。

### Stage G / Stage H — **保持 Deferred，本轮不改代码**
- **G**：审计补 `candidate_pool=topN_subset|full`；定义守卫/桶/截断影子口径。**"误杀率"离线 outcome 定义**（须可复算，见下）：
  - **观察窗口 W**：被拦候选被拦后 **8 根 bar**（与决策周期一致，可参数化）。
  - **胜负口径**：以被拦候选的**方向**为准，取窗口 W 内该 `pair` 的价格变动；**方向正确（本可盈利）= 误杀**，**方向错误（本会亏损）= 正确拦截**。判定用 MFE/MAE：以拦截时点入场价 `current`（候选元组 `c[5]`）为基准。
  - **是否计成本**：**计入** spread + 交易成本后再判胜负（与实盘口径一致）。
  - **join 方式**：以被拦候选的 `(pair, oanda, quote_ts_ms)` 关联后续行情 bar（注：`quote_ts_ms` 为本机采集时刻，仅用于对齐本地 bar，**不**作为报价源时间戳）。
  - **指标**：拦截率、被拦事后胜率、误杀率 = 误杀数 / 被拦总数（均在 W 与"计成本"口径下）。
- **H**：cost/RR/spread 入排名、`HIGH_CORRELATION` 相关性、快照屏障、全量货币强弱矩阵。

## 5. 四项 L2/L3 最终决定（本轮结论）

| # | 决定 | 落地 |
|---|---|---|
| D-1 | **Stage D 立即启动**（零代码文档对齐 + Effective Config Snapshot） | 见 §4 / §6 |
| D-2 | **Stage F 升为高优先级**（AST 断言 → 可复现 fake-broker 场景，覆盖 `ROTATION_AFTER_FLIP`/`POST_FLIP_QUERY_FAILURE`/`NET_EXPOSURE_COUNTERFACTUAL`） | 见 §4 / §6 |
| D-3 | **Stage C 维持实仓拦截（`SHADOW=0`）为既定行为**；纯影子攒样本留待后续迭代 | 现网不变 |
| D-4 | **本文件正式双语化**（中/英合并），对齐重大决策惯例 | 即本文档 |

**附加固定决定**：Stage E **DEFERRED**，硬门控见 §4；`ROUTER_CONFLICT_KEEP_BEST` **保持 0**。

## 6. 每阶段验收标准（Acceptance criteria）

| Stage | 验收（可测） | 通过判据 |
|---|---|---|
| **D** | ① 设计正文 §2.1.3/§3.3 与"统一 1"一致；② 总结 §6/§7.2/§10 与 §3 快照一致；③ §8 `quote_ts_ms` 含限定句；④ 两处"回滚/防御"注释存在；⑤ 新增 Effective Config Snapshot 小节 | 全文无自相矛盾；被取代方案均有"历史决策"标记；`git diff --check` clean；**不改任何代码** |
| **F** | 行为级场景测试覆盖 §4 列出的 6 个命名场景（`ROTATION_AFTER_FLIP` / `POST_FLIP_QUERY_FAILURE` / `POST_FLIP_S3_RERUN` / `NET_EXPOSURE_COUNTERFACTUAL` / `CCY_DIR_GUARD_SAME_QUOTE` / `HELD_DUPLICATE_SIGNAL`）；其中"必须经执行编排"的 5 个场景须驱动真实调用链，不得用纯函数替代 | 6 个场景**全部通过**；每个场景**逐条**给出 输入 / 预期状态变化 / 拒绝原因 / 断言边界；总结 §10 的 "source-assertion only" 归零；全量套件无**新增**失败 |
| **E** | F 全绿后提交 L2；获批后翻开关 | **门控**：F 未全绿不得提交；翻后 demo 腿达 §4 灰度门槛（≥ 96 周期或 ≥ 24h、检查 4 类日志无异常）；`CCY_DIR_CONFLICT` 计数与预期一致；回滚（=0）可即时生效 |
| **G / H** | 本轮延后 | 无验收（Deferred）；G 的"误杀率"口径已按 §4 定义待实现 |

## 7. Stage E 门控风险说明（Risk notes · gated rollout）

1. **门控不可绕过**：F 全部行为测试通过前，**不得**提交 Stage E 的 L2 审批；`KEEP_BEST` 维持 0。
2. **回滚 ≠ 无损失**：置 0 可即时恢复旧整组清空，但"**误保优**"造成的实际亏损**不会随回滚消失**——故必须先有行为测试背书。
3. **规则交互**：开启后结果受**方向守卫 + 币种桶**两条规则共同决定（非独立 quote 组仲裁器）；币种桶不重复计入候选自身持仓。
4. **灰度门槛（可复核）**：demo 腿**≥ 96 周期或 ≥ 24h**（先到者）方翻 live 腿；期间检查 `CCY_DIR_CONFLICT`/`CCY_BUCKET` 计数、每 quote 组保留结果、naked/stranded-flat 事件、审计写入错误（见 §4）。
5. **可观测前置**：建议在 Stage E 前至少有审计 `candidate_pool` 标记（Stage G），否则无法判断候选池是全量还是 Top-N 子集。

---
---

# Part 2 · English Version

## 1. Design evolution chain

| # | Artifact (under `docs/entry_arbitration/`) | Role & key points |
|---|---|---|
| 1 | `Multi_pair_portfolio_router_v0.md` + `Multi_Pair_Portfolio_Router_Implementation_Spec.md` | **Proposal layer.** Full PortfolioRouter: currency strength matrix + snapshot barrier + correlation de-dup. |
| 2 | `../review_multi_pair_entry_selection.md` | **As-is review layer.** P1/P2/P3 review of the live code; conclusion: "a scan→score→sort→order skeleton exists, but the final arbitration layer is missing". |
| 3 | `ENTRY_ARBITRATION_FINAL_DESIGN.md`(v1.4 ZH) + `..._EN.md` | **Authoritative spec layer.** Narrows #1 to a single `arbitrate()` entry + quota/capacity decoupling + shortest-persistence gate; correlation / strength matrix / snapshot barrier marked Deferred. |
| 4 | `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md` | **Implementation layer.** Stage A/B/C summary incl. the flip safety fixes (`ROTATION_AFTER_FLIP` / `POST_FLIP_QUERY_FAILURE`). |
| 5 | This document (multi-party review → consolidated) | **Review & plan layer.** TRAE (initial) → ChatGPT (revision) → CodeGPT (verification) → Dola (consolidation spec). |

> Reading order: #1 proposal → #2 gap → #3 spec → #4 implementation → #5 review & plan.

## 2. Findings F1–F8

| # | Severity | Verified conclusion | Evidence (file:line) |
|---|---|---|---|
| F1 | High | `ROUTER_CONFLICT_KEEP_BEST=0` → the legacy whole-quote-group clearing still runs **before** the S3 direction guard; **the D3 fix is not active** | [run.env:83](../../run.env#L83) · [v685:4667-4710](../../fx_trade_bot_v685.py#L4667-L4710) |
| F2 | High | The safety fixes (scenarios `ROTATION_AFTER_FLIP` / `POST_FLIP_QUERY_FAILURE` / `NET_EXPOSURE_COUNTERFACTUAL`) are **covered by source/AST assertions only**; no end-to-end scenario (bot is not importable in tests) | [Summary §10:183-187](ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md#L183-L187) |
| F3 | Med | Doc drift: design erratum not written back (§2.1.3 `demo=3`, §3.3 `MAX_ENTRIES=10`); summary snapshot stale (§6 table, §7.2/§10 `quote_ts_ms=null`) | [design:54](ENTRY_ARBITRATION_FINAL_DESIGN.md#L54) · [:99](ENTRY_ARBITRATION_FINAL_DESIGN.md#L99) · [summary:104-113](ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md#L104-L113) |
| F4 | Med | Shadow metrics cover only the S2 gate (`persist_shadow_*.jsonl`); guard/bucket/truncation "misfire rate" only enters the audit JSONL, no offline contract | [v685:4656](../../fx_trade_bot_v685.py#L4656) |
| F5 | Med | `USE_TOP_PAIRS_ONLY=True` pre-screens pairs before scoring; the audit has **no `candidate_pool`** → cannot tell full vs Top-N subset from the log alone | [v685:475](../../fx_trade_bot_v685.py#L475) · [:3079](../../fx_trade_bot_v685.py#L3079) |
| F6 | Low | Legacy group-clear (else branch) coexists with `arbitrate_exposure` → **this is KEEP_BEST's one-key rollback path**, not a defect | [v685:4663-4675](../../fx_trade_bot_v685.py#L4663-L4675) |
| F7 | Low | `reserve_rotation_slot`'s `held` branch is unreachable (`_new_pending` already excludes `_flip_ids`) → **defensive retention**, not a defect | [candidate_ranking.py:13-27](../../utils/candidate_ranking.py#L13-L27) |
| F8 | Low | `Dockerfile` CMD still points to `fx_trade_bot.py`; `strategy_decision.py` is not the live path → **separate case, not itemized** | — |

**Verification summary**: of the 8 findings, **F1–F7 (7 items) are verified as holding**; **F8 is unverified and is not counted as a holding item** (`Dockerfile` and `strategy_decision.py` are outside this review's scope).

**Naming convention**: `F1–F8` are **finding IDs only**. Stage F **test scenarios** always use names, to avoid colliding with finding IDs:
`ROTATION_AFTER_FLIP`, `POST_FLIP_QUERY_FAILURE`, `NET_EXPOSURE_COUNTERFACTUAL`, `POST_FLIP_S3_RERUN`, `CCY_DIR_GUARD_SAME_QUOTE`, `HELD_DUPLICATE_SIGNAL`.

**Reviewer addendum**: `arbitrate_exposure` `kept.append`s **already-held candidates** without re-checking, while upstream `_flip_ids = _pending_flips.get(...) is not None OR open_pos_by_oanda.get(...)` → **a held-but-not-a-flip candidate also bypasses S3** (likely correct now; Stage F's `HELD_DUPLICATE_SIGNAL` must lock it). [entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) · [v685:5044-5048](../../fx_trade_bot_v685.py#L5044-L5048)

**Wording tightening (consensus)**:
- Stage B scope = **KEEP_BEST off, legacy group-clear still runs**; direction guard (`CCY_DIR_GUARD=1`) and currency bucket (`MAX_PER_CURRENCY=3`) act in the later arbitration; Stage C gate **blocks for real**.
- `quote_ts_ms` is **not a market-snapshot time**: live path is local `time.time()`; fallback is the last data-row DatetimeIndex; it **cannot** prove cross-pair snapshot alignment.
- F1 expected behaviour = `arbitrate_exposure` traverses once in FINAL-desc order, checking **both** the direction guard and the bucket; **not** an independent quote-group arbiter.
- Current wording = **"ranking & arbitration within a top-N pre-screened subset"**; "whole-market best" is a Deferred goal only.

## 3. Live production Effective Config Snapshot

> Source: current `run.env` + code/profile; replaces the stale §6 snapshot in the work summary.

| Key | run.env now | Code default | Active? | Source / note |
|---|---|---|---|---|
| `MAX_ENTRIES` | commented ([:66](../../run.env#L66)) → 1 | 1 | ✅ 1 | CLI > run.env > default; profile `MAX_ENTRIES_THIS_RUN` not consulted |
| `MAX_OPEN` | 10 (override) | **profile base 6** (not "code default 10") | ✅ 10 (base; dynamic may adjust) | Priority CLI > run.env > profile; [run.env:56](../../run.env#L56) overrides the profile's 6 to 10. **Dynamic adjustment** `MAX_OPEN_DYNAMIC` (default `PROFILE_ID in (2,3)` = ON, overridable via `OPT_MAX_OPEN_DYNAMIC`) → `base−2` in wide/extreme tiers (floor 1). [v685:359-368](../../fx_trade_bot_v685.py#L359-L368) · [:1637](../../fx_trade_bot_v685.py#L1637) |
| `ROUTER_FLIP_EXEMPT` | 1 | 0 | ✅ 1 | [:75](../../run.env#L75) |
| `ROUTER_CONFLICT_KEEP_BEST` | 0 | 0 | ❌ legacy | [:83](../../run.env#L83) (D3 inactive; flipped only at Stage E) |
| `MIN_SIGNAL_PERSIST_BARS` | 2 | 0 | ✅ 2 | [:96](../../run.env#L96) |
| `MIN_SIGNAL_PERSIST_SHADOW` | 0 | 1 | ✅ real block | [:97](../../run.env#L97) shadow detail still written |
| `MAX_PER_CURRENCY` | 3 | 0(off) | ✅ 3 | [:211](../../run.env#L211) |
| `CCY_DIR_GUARD` | 1 | 0(off) | ✅ | [:227](../../run.env#L227) |
| `ROTATION_ENABLED/DELTA/MIN_HOLD_BARS` | 1/25/8 | — | ✅ | [:118-121](../../run.env#L118-L121) |
| `MAX_HOLD_BARS` | 0 | 12 | ✅ expiry-off | [:108](../../run.env#L108) |
| `USE_TOP_PAIRS_ONLY` | code default True | True | ✅ pre-screen | [v685:475](../../fx_trade_bot_v685.py#L475) |

> Deltas vs the work-summary §6 (stale): `ROUTER_FLIP_EXEMPT` 0→**1**; `MIN_SIGNAL_PERSIST_BARS` 0→**2**; `MIN_SIGNAL_PERSIST_SHADOW` 1→**0**; `quote_ts_ms` "always null"→ **populated (local capture time)**; `MAX_OPEN` snapshot wording corrected from "code default 10" to "profile base 6 / run.env override 10 / dynamic ON (profiles 2/3)".

## 4. Staged work breakdown (Stage D → F → [E gated] → G → H)

### Stage D — Document alignment (**start immediately · zero code**)
- ① Write the erratum back into the design: §2.1.3, §3.3 aligned to "unified 1 / old value superseded"; keep the old plan (§7.0-7.2, Appendix #4/#5) with a clear **"historical decision, superseded"** tag.
- ② Refresh the summary snapshot: §6 table, §7.2, §10 `quote_ts_ms` and the three switch values → use §3.
- ③ Tighten semantics: design §8 `quote_ts_ms` gets "local capture time / not the quote-source timestamp / no cross-pair alignment guarantee".
- ④ Anti-deletion notes: `v685:4663` else = "KEEP_BEST rollback path, remove after validation"; `candidate_ranking.py` `held` = "defensive".
- Add an **Effective Config Snapshot** section (mirror §3).

### Stage F — Behaviour-level verification (**high-priority engineering**)
- **Goal**: replace the **static AST/source assertions** for the **flip safety fixes** (`ROTATION_AFTER_FLIP`, `POST_FLIP_QUERY_FAILURE`, `NET_EXPOSURE_COUNTERFACTUAL`) with **reproducible behaviour-level scenario tests**.
- **Definition of "behaviour-level"**: the assertion target is the **observable state after the execution orchestration** (position/ledger sets, the `reject_sink` record, audit fields), **not** source text or AST structure.
  - **Scenarios that must run through executable orchestration** (drive the real call chain, covering execution-path risk): `ROTATION_AFTER_FLIP`, `POST_FLIP_QUERY_FAILURE`, `POST_FLIP_S3_RERUN`, `NET_EXPOSURE_COUNTERFACTUAL`, `HELD_DUPLICATE_SIGNAL`. Their risk lives on the execution path (flip → S3 re-run, post-flip query exception, pre-run snapshot counterfactual); **testing only the extracted pure functions cannot cover it**.
  - **Scenarios that may test the extracted pure function only**: `CCY_DIR_GUARD_SAME_QUOTE` (the direction-guard / bucket ordering & rejection decision; `arbitrate_exposure` is pure — feed candidate tuples and assert the reject reason). Its risk is in the decision logic itself, with no execution side effects.
- **Assertion boundary per scenario** (input / expected state change / reject reason / assertion boundary):

| Scenario | Input | Expected state change | Reject reason | Assertion boundary |
|---|---|---|---|---|
| `ROTATION_AFTER_FLIP` | flip pair P first in the same run, then trigger cross-pair rotation | P is kept, not evicted | rotation pool excludes P (no churn) | post-orchestration `_rot_pool` excludes P; P still in ledger [v685:5239-5241](../../fx_trade_bot_v685.py#L5239-L5241) |
| `POST_FLIP_QUERY_FAILURE` | flip executed, then query raises/returns empty | conservatively keep the position, no naked flat | `POST_FLIP_QUERY_FAILURE` (conservative) | position not cleared; "conservative keep / re-check actual book" log present [v685:5042-5043](../../fx_trade_bot_v685.py#L5042-L5043) |
| `POST_FLIP_S3_RERUN` | flip executed, later new-entry candidates remain in-run | re-run S3 for later new entries against the **post-flip** real book | same `CCY_DIR_CONFLICT`/`CCY_BUCKET` as first run | post-re-run `reject_sink` reasons match the **post-flip** exposure (not the pre-flip one) |
| `NET_EXPOSURE_COUNTERFACTUAL` | pre-run snapshot `_pre_run_open` + this-run candidates | audit `net_exposure_after` = counterfactual net exposure | — (audit field) | hand-computed per-candidate counterfactual == audit value [v685:4723-4727](../../fx_trade_bot_v685.py#L4723-L4727) · [:5364](../../fx_trade_bot_v685.py#L5364) · [:5397](../../fx_trade_bot_v685.py#L5397) |
| `CCY_DIR_GUARD_SAME_QUOTE` | same-quote opposite-direction candidates (set `MAX_PER_CURRENCY`/initial positions/order explicitly) | the weaker direction is rejected | `CCY_DIR_CONFLICT` | `reject_sink[id(c)] == "CCY_DIR_CONFLICT"` [entry_arbitration.py:178-187](../../utils/entry_arbitration.py#L178-L187) |
| `HELD_DUPLICATE_SIGNAL` | already-held same-direction duplicate signal (**not** a flip) | bypasses S3 and is kept | none (`kept.append`) | candidate not rejected by S3; distinguished from flip candidates (`_flip_ids`) [entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) |

### Stage E — Activate Stage B (**DEFERRED · hard gate**)
- **Hard gate: Stage E may only be submitted for L2 approval AFTER all Stage F behavioural tests pass. Keep `ROUTER_CONFLICT_KEEP_BEST=0` for now.**
- Once approved: set `ROUTER_CONFLICT_KEEP_BEST=1`. **Canary gate (verifiable)**:
  - **Minimum run cycles**: the demo leg for **≥ 96 consecutive 15-minute decision cycles** (≈ 1 trading day), including at least **1 volatility-tier switch** (if one occurs).
  - **Observation duration**: **≥ 24 hours** (whichever of cycles/duration comes first).
  - **Log results to check**: ① `CCY_DIR_CONFLICT` / `CCY_BUCKET` counts match the candidate-distribution expectation; ② the per-quote-group "kept" result follows the "direction guard + bucket" rule; ③ **no** naked/stranded-flat events; ④ **no** new audit-write errors.
  - After that, flip the **demo leg** first, then the live leg after observation; rollback = set to 0 (immediate).

### Stage G / Stage H — **remain Deferred, no code changes now**
- **G**: add `candidate_pool=topN_subset|full` to the audit; define guard/bucket/truncation shadow metrics. **Offline "misfire rate" outcome definition** (must be recomputable):
  - **Observation window W**: **8 bars** after a candidate is blocked (aligned to the decision cycle; parameterizable).
  - **Win/loss rule**: take the blocked candidate's **direction**; use the `pair`'s price move over W. **Direction correct (would have profited) = misfire**; **direction wrong (would have lost) = correct block**. Judge via MFE/MAE, benchmarked at the block-time entry price `current` (candidate tuple `c[5]`).
  - **Costs included**: **yes** — subtract spread + trading cost before judging (live-consistent).
  - **Join**: join a blocked candidate to subsequent price bars by `(pair, oanda, quote_ts_ms)` (note: `quote_ts_ms` is local capture time, used only to align local bars — **not** a quote-source timestamp).
  - **Metrics**: block rate, post-hoc win rate of blocked candidates, misfire rate = misfires / total blocked (all under W and the cost-inclusive rule).
- **H**: cost/RR/spread into ranking, `HIGH_CORRELATION`, snapshot barrier, full strength matrix.

## 5. Four L2/L3 final decisions (this round)

| # | Decision | Landing |
|---|---|---|
| D-1 | **Start Stage D immediately** (zero-code alignment + Effective Config Snapshot) | §4 / §6 |
| D-2 | **Stage F promoted to high priority** (AST → reproducible fake-broker scenarios, covering `ROTATION_AFTER_FLIP`/`POST_FLIP_QUERY_FAILURE`/`NET_EXPOSURE_COUNTERFACTUAL`) | §4 / §6 |
| D-3 | **Stage C stays in real-blocking mode (`SHADOW=0`) by design**; pure-shadow sampling reserved for a later iteration | production unchanged |
| D-4 | **This document is formally bilingual** (ZH/EN consolidated) | this document |

**Additional fixed decision**: Stage E **DEFERRED** (hard gate, §4); `ROUTER_CONFLICT_KEEP_BEST` **stays 0**.

## 6. Acceptance criteria per stage

| Stage | Testable acceptance | Pass criterion |
|---|---|---|
| **D** | ① design §2.1.3/§3.3 consistent with "unified 1"; ② summary §6/§7.2/§10 consistent with §3; ③ §8 `quote_ts_ms` has the caveat sentence; ④ both "rollback/defensive" comments present; ⑤ Effective Config Snapshot section added | no self-contradiction; every superseded item tagged "historical"; `git diff --check` clean; **no code changed** |
| **F** | behaviour-level scenarios covering the 6 named scenarios in §4 (`ROTATION_AFTER_FLIP` / `POST_FLIP_QUERY_FAILURE` / `POST_FLIP_S3_RERUN` / `NET_EXPOSURE_COUNTERFACTUAL` / `CCY_DIR_GUARD_SAME_QUOTE` / `HELD_DUPLICATE_SIGNAL`); the 5 "must run through orchestration" scenarios must drive the real call chain, not a pure-function substitute | all 6 scenarios **pass**; each scenario states input / expected state change / reject reason / assertion boundary **item by item**; §10 "source-assertion only" eliminated; full suite with **no new** failures |
| **E** | submit for L2 after F is fully green; flip the switch once approved | **gate**: not submitted until F green; demo leg meets the §4 canary gate (≥ 96 cycles or ≥ 24h; 4 log checks clean); `CCY_DIR_CONFLICT` counts as expected; rollback (=0) immediate |
| **G / H** | deferred this round | no acceptance (Deferred); G's misfire-rate contract defined in §4, pending implementation |

## 7. Stage E gated-rollout risk notes

1. **Gate is not bypassable**: before all Stage F behavioural tests pass, Stage E **must not** be submitted for L2; `KEEP_BEST` stays 0.
2. **Rollback ≠ no loss**: setting 0 restores legacy group-clear instantly, but losses from **"keeping the wrong best"** do **not** vanish with the switch — hence the behavioural-test prerequisite.
3. **Rule interaction**: once enabled, results depend on **both** the direction guard and the currency bucket (not an independent quote-group arbiter); the bucket does not double-count a candidate's own position.
4. **Canary gate (verifiable)**: flip the live leg only after the demo leg runs **≥ 96 cycles or ≥ 24h** (whichever first); check `CCY_DIR_CONFLICT`/`CCY_BUCKET` counts, the per-quote-group kept result, naked/stranded-flat events, and audit-write errors (§4).
5. **Observability prerequisite**: Stage G (`candidate_pool` flag) is advisable before Stage E, otherwise full-vs-Top-N cannot be told from the log.

---

## 归档说明 / Archival note

本文档仅记录**结论与计划**；Stage D 的正文改动另起，遵循"文档先行、范围最小、行为可逆、可审计"。This document records **conclusions and plan only**; the Stage D edits are done separately, under "docs first, minimal scope, reversible, auditable".
