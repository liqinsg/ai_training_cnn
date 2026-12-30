# Entry Arbitration — 多方评审结论与实施计划（正式合并 · 中英双语）
# Entry Arbitration — Consolidated Multi-Party Review & Implementation Plan (Bilingual)

| 项 / Item | 值 / Value |
|---|---|
| 版本 / Version | 2.3（按代码复核修订 · 待 Owner 决定 / code-checked revision, pending Owner decisions） |
| 日期 / Date | 2026-12-30 |
| 类型 / Type | 评审 + 实施计划（**非**行为级变更 / Review + plan, **no behavioural** code change；Stage D 允许注释级改动） |
| 入口 / Entry | `fx_trade_bot_v685.py` |
| 权威规格 / Authoritative spec | `docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md`(v1.4 ZH) + `..._EN.md` |
| 已交付 / Delivered | `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md`（Stage A/B/C 实现总结） |
| 审核方 / Reviewers | TRAE → ChatGPT → CodeGPT → Dola → Claude（代码复核 / code check） |
| 核验范围 / Scope | 分支 `v2026d29` @ `3efe2ee`：`run.env`、`fx_trade_bot_v685.py`、`utils/entry_arbitration.py`、`utils/candidate_ranking.py`、设计/总结文档、`Dockerfile`、crontab、`tests/test_entry_arbitration.py`。三个仲裁相关测试文件 53 项通过（占位 Gemini key）；**未跑全量套件 / full suite not run** |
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
| 5 | 本文档（多方交叉审核 → 结论收敛） | **评审与计划层**。TRAE（初评）→ ChatGPT（一次修正）→ CodeGPT（二次核验）→ Dola（正式合并规格）→ Claude（代码复核修订）。 |

> 阅读顺序：#1 提案 → #2 现状差距 → #3 规格 → #4 实现 → #5 评审与计划。

## 2. 发现表 F1–F13

| # | 级别 | 核验结论 | 证据（文件:行） |
|---|---|---|---|
| F1 | 高 | `ROUTER_CONFLICT_KEEP_BEST=0` → 旧"同 quote 组整组清空"仍执行且**先于** S3 方向守卫；**`ROUTER_CONFLICT_KEEP_BEST` 修复（把旧整组清空交由方向守卫保优）未生效** | [run.env:83](../../run.env#L83) · [v685:4667-4710](../../fx_trade_bot_v685.py#L4667-L4710) |
| F2 | 高（**部分解决**） | Stage F（`3efe2ee`）抽出 4 个纯函数并加了场景测试。但 `_run_flip_stage` 是手写的 S3b 副本，不含首轮 S3、旧整组清空、S4–S6；`ROTATION_AFTER_FLIP` 与 `NET_EXPOSURE_COUNTERFACTUAL` 只调用纯函数。按 §4 的"行为级"定义尚未达标；总结 §10 的"归零"表述偏满 | `tests/test_entry_arbitration.py` |
| F3 | 中（**本修订已修 · resolved**） | 文档漂移：设计正文勘误未回写（§2.1.3 `demo=3`、§3.3 `MAX_ENTRIES=10`）；总结快照过期（§6 表、§7.2/§10 `quote_ts_ms=null`）。**截至本修订（2026-12-30）已全部回写/刷新，见 §3** | [设计:54](ENTRY_ARBITRATION_FINAL_DESIGN.md#L54) · [:99](ENTRY_ARBITRATION_FINAL_DESIGN.md#L99) · [总结:104-113](ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md#L104-L113) |
| F4 | 中 | 影子指标只覆盖 S2 持续期闸门（`persist_shadow_*.jsonl`）；守卫/桶/截断的"误杀率"只进仲裁 JSONL，缺离线口径 | [v685:4656](../../fx_trade_bot_v685.py#L4656) |
| F5 | 中 | `USE_TOP_PAIRS_ONLY=True` 评分前预筛 pair；审计**无 `candidate_pool`** → 无法仅凭日志区分全量/Top-N | [v685:475](../../fx_trade_bot_v685.py#L475) · [:3079](../../fx_trade_bot_v685.py#L3079) |
| F6 | 低 | 旧整组清空（else 分支）与 `arbitrate_exposure` 并存 → **这是 KEEP_BEST 的一键回滚路径**，非缺陷 | [v685:4663-4675](../../fx_trade_bot_v685.py#L4663-L4675) |
| F7 | 低 | `reserve_rotation_slot` 的 `held` 分支不可达（`_new_pending` 已排除 `_flip_ids`）→ **防御性保留**，非缺陷 | [candidate_ranking.py:13-27](../../utils/candidate_ranking.py#L13-L27) |
| F8 | —（**撤销**） | `Dockerfile` CMD 已是 `fx_trade_bot_v685.py`，并注明不得用该镜像交易 → v2.2 的"CMD 仍指 `fx_trade_bot.py`"不成立 | [Dockerfile:19-25](../../Dockerfile#L19-L25) |
| F9 | 高 | 首轮 S3 用"反手前"账本淘汰的新开仓，反手后不会找回（重跑只看幸存者）。`test_stage_f_post_flip_s3_rerun_uses_post_flip_book` 跳过首轮，断言 GBP_JPY 通过；实测按 `main()` 顺序它被 `CCY_DIR_CONFLICT` 淘汰 | [v685:4739](../../fx_trade_bot_v685.py#L4739) · [:5213](../../fx_trade_bot_v685.py#L5213) |
| F10 | 中 | 反手单 `FAILED`/`REDUCED` 时未写拒因，审计显示 `NOT_SELECTED` | [v685:5180-5203](../../fx_trade_bot_v685.py#L5180-L5203) |
| F11 | 中 | 审计行无入场价/SL/TP，误杀率无法仅凭审计复算；候选的 `current` 在 BUY 时也取 bid | [v685:3828](../../fx_trade_bot_v685.py#L3828) |
| F12 | 中 | 本 bot 自有的同向重复信号在信号循环即 `SKIP DUPLICATE`，到不了 `arbitrate_exposure`；能走 S3 跳过分支的是"品种有持仓但非本 bot 所有" | [v685:4227](../../fx_trade_bot_v685.py#L4224-L4227) · [:5094](../../fx_trade_bot_v685.py#L5094) |
| F13 | 低（潜在） | 加仓（pyramid）在信号循环内直接下单，绕过 S2/S3/S5；默认关闭 | [v685:1657](../../fx_trade_bot_v685.py#L1657) · [:4137](../../fx_trade_bot_v685.py#L4137) |

**核验结论汇总 / Verification summary**：F1、F4–F7 成立；F3 已解决；F2 部分解决；F8 撤销；F9–F13 为本修订新增。

**编号约定 / Naming convention**：`F1–F13` **仅用于发现编号**。Stage F 的**测试场景**一律使用名字，避免与发现编号混淆：
`ROTATION_AFTER_FLIP`、`POST_FLIP_QUERY_FAILURE`、`NET_EXPOSURE_COUNTERFACTUAL`、`POST_FLIP_S3_RERUN`、`CCY_DIR_GUARD_SAME_QUOTE`、`HELD_DUPLICATE_SIGNAL`、`KEEP_BEST_SWITCH`。

**决定编号约定 / Decision-ID convention**：本轮 L2/L3 决定编号为 `D-1`–`D-4`（见 §5）。文中 **"`ROUTER_CONFLICT_KEEP_BEST` 修复"** 专指把旧整组清空交由方向守卫保优的修复路径（F1 所指），**不是** `D-3`（Stage C 维持实仓拦截的决定）；两者不得混用。

**审方补充（更正）**：v2.2 认为"已持仓但非反手的候选绕过 S3"指同向重复信号；实际情形见 F12（自有同向重复信号在信号循环即被 `SKIP DUPLICATE`）。[entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) · [v685:5044-5048](../../fx_trade_bot_v685.py#L5044-L5048)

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
| `ROUTER_CONFLICT_KEEP_BEST` | 0 | 0 | ❌ 旧行为 | [:83](../../run.env#L83)（该项修复未生效，Stage E 才翻） |
| `MIN_SIGNAL_PERSIST_BARS` | 2 | 0 | ✅ 2 | [:96](../../run.env#L96) |
| `MIN_SIGNAL_PERSIST_SHADOW` | 0 | 1 | ✅ 实仓拦截 | [:97](../../run.env#L97) 影子明细仍写 |
| `MAX_PER_CURRENCY` | 3 | 0(关) | ✅ 3 | [:211](../../run.env#L211) |
| `CCY_DIR_GUARD` | 1 | 0(关) | ✅ | [:227](../../run.env#L227) |
| `ROTATION_ENABLED/DELTA/MIN_HOLD_BARS` | 1/25/8 | — | ✅ | [:118-121](../../run.env#L118-L121) |
| `MAX_HOLD_BARS` | 0 | 12 | ✅ 禁用到期强平 | [:108](../../run.env#L108) |
| `USE_TOP_PAIRS_ONLY` | 代码默认 True | True | ✅ 预筛 | [v685:475](../../fx_trade_bot_v685.py#L475) |
| `DRY_RUN` | false | true | ✅ **实际发单** | [run.env:41](../../run.env#L41)；CLI 可覆盖 |

> 与总结 §6 的过期差异：`ROUTER_FLIP_EXEMPT` 0→**实 1**；`MIN_SIGNAL_PERSIST_BARS` 0→**实 2**；`MIN_SIGNAL_PERSIST_SHADOW` 1→**实 0**；`quote_ts_ms` "恒 null"→ **已填充（本机采集时刻）**；`MAX_OPEN` 快照口径由"代码默认 10"更正为"profile 基值 6 / run.env 覆盖 10 / 动态调整 ON（profile 2/3）"。

## 4. 分阶段工作分解（Stage D → F → [E 门控] → G → H）

### Stage D — 文档收口（**已完成** · 文档 + 注释级，无逻辑改动）
- ① ~~回写设计勘误：§2.1.3、§3.3 对齐"统一 1 / 旧值已被取代"~~ **已完成**（旧方案 §7.0-7.2、附录 #4/#5 保留并标"历史决策，已被取代"）。
- ② ~~更新总结快照：§6 表、§7.2、§10 生效值 → 采用 §3 口径~~ **已完成**。
- ③ ~~语义收紧：设计 §8 `quote_ts_ms` 追加限定句~~ **已完成**。
- ④ ~~防误删标注（`v685` KEEP_BEST else / `candidate_ranking.py` `held`）~~ **已完成**。
- ⑤ ~~新增 **Effective Config Snapshot** 小节~~ **已完成**（见本文 §3）。
- **余项**：总结 §10 的 "source-assertion only 归零" 改为"部分解决"（F2）。

### Stage F — 行为级验证加固（**进行中 · 未达标**）
- **目标**：把对**反手安全修复**的**静态 AST/源码断言**替换为**可复现的行为级场景测试**。
- **"行为级"的定义**：断言对象是**经过执行编排（orchestration）后的可观察状态**（下单/平仓调用、持仓/账本集合、拒绝记录 `reject_sink`、审计行），而非源码文本、AST 结构或局部变量。
- **执行编排要求**：测试须驱动 `main()` 实际使用的**同一段代码**，含 **首轮 S3 →（旧整组清空开关）→ S3b → 重跑 S3 → S4–S6**。仅镜像 S3b 的手写编排（现 `_run_flip_stage`）**不满足**。实现方式见 §5 O-5。
- **必须经过执行编排的场景**（风险在执行路径，仅测纯函数无法覆盖）：`ROTATION_AFTER_FLIP`、`POST_FLIP_QUERY_FAILURE`、`POST_FLIP_S3_RERUN`、`NET_EXPOSURE_COUNTERFACTUAL`、`HELD_DUPLICATE_SIGNAL`。
- **可只测纯函数的场景**：`CCY_DIR_GUARD_SAME_QUOTE`（方向守卫/币种桶的排序与拒绝判定；`arbitrate_exposure` 为纯函数，直接喂候选元组即可断言拒因）。

| 场景 Scenario | 输入 Input | 预期状态变化 Expected state change | 拒绝原因 Reject reason | 断言边界 Assertion boundary | 现状 Status |
|---|---|---|---|---|---|
| `ROTATION_AFTER_FLIP` | 持仓数 ≥ `MAX_OPEN`；P 的 FINAL 最低且本轮反手成功；Q 次弱、持有 ≥ 8 bar、未深亏；新候选 FINAL ≥ Q + 25 | 平掉 Q、不平 P；P 仍在账本 | 轮换池排除 P（不产生 churn） | 编排后轮换池 `_rot_pool` 不含 P；P 仍在账本 [v685:5239-5241](../../fx_trade_bot_v685.py#L5239-L5241) | 仅测纯函数 |
| `POST_FLIP_QUERY_FAILURE` | 原仓平仓成功 → 反手单 `FAILED`/`REDUCED` 且恢复未成 → 查询抛异常或返回 `ERROR` | **本地账本**保留原方向与计数（账户实际可能已空仓）；出现 `FLIP-RECOVERY FAILED` 告警。对照：返回 `NONE` 才释放 | 现为 `NOT_SELECTED`（F10） | 持仓未被清空；存在"保守留仓/复核实际持仓"日志 [v685:5042-5043](../../fx_trade_bot_v685.py#L5042-L5043) | 部分（手写编排） |
| `POST_FLIP_S3_RERUN` (a) | 持 USD_JPY 多；反手为空 + 新开 GBP_JPY 空 | 首轮即拒 `CCY_DIR_CONFLICT`，反手后**不找回**（按 O-1 选项 a） | `CCY_DIR_CONFLICT` | 拒因与"反手前"敞口一致（不对齐 post-flip） | 现测试断言相反（F9） |
| `POST_FLIP_S3_RERUN` (b) | 持 EUR_USD 多；反手为空 + 新开 USD_JPY 空 | 首轮通过，重跑时拒 `CCY_DIR_CONFLICT` | `CCY_DIR_CONFLICT` | 重跑后 `reject_sink` 拒因与"反手后"敞口一致（非"反手前"） | 缺 |
| `NET_EXPOSURE_COUNTERFACTUAL` | 预执行账本 `_pre_run_open` + 本轮候选（含反手） | 审计行 `net_exposure_after` 等于手算值 | —（审计字段） | 手算的逐候选反事实净敞口 == 审计值 [v685:4723-4727](../../fx_trade_bot_v685.py#L4723-L4727) · [:5364](../../fx_trade_bot_v685.py#L5364) · [:5397](../../fx_trade_bot_v685.py#L5397) | 仅测纯函数 |
| `CCY_DIR_GUARD_SAME_QUOTE` | 持 EUR_USD 多 + GBP_USD 买(90)、AUD_USD 卖(70) | 较弱者被拒 | `CCY_DIR_CONFLICT` | `reject_sink[id(c)] == "CCY_DIR_CONFLICT"` [entry_arbitration.py:178-187](../../utils/entry_arbitration.py#L178-L187) | 通过 |
| `HELD_DUPLICATE_SIGNAL` (a) | 自有持仓 + 同向信号（pyramid 关） | 信号循环跳过：不入候选、无审计行、无下单 | 无 | 该候选不入 S3（见 F12） | 缺 |
| `HELD_DUPLICATE_SIGNAL` (b) | 品种有持仓但非本 bot 所有 + 信号 | S3 不复核；执行阶段 SKIP duplicate；不下单、不平仓 | 无（`kept.append`） | 该候选不被 S3 拒；与反手候选（`_flip_ids`）区分 [entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) | 仅部分 |
| `KEEP_BEST_SWITCH` | 空账本：EUR_USD 买(90)、AUD_USD 卖(80)；开关分别取 0、1 | 0：两者 `QUOTE_DIR_CONFLICT`；1：保留 EUR_USD，AUD_USD 拒 `CCY_DIR_CONFLICT` | `QUOTE_DIR_CONFLICT` / `CCY_DIR_CONFLICT` | 两态下 `reject_sink` 拒因符合规则 | 缺（Stage E 翻的正是它） |

### Stage E — 激活 Stage B（**DEFERRED · 硬门控**）
- **硬门槛**：§4 上表**全部通过**后方可提交 L2 审批；当前保持 `ROUTER_CONFLICT_KEEP_BEST=0`。
- **仅翻 demo 腿**：`run.env` 保持 0，只在 demo 的 cron 行前加 `ROUTER_CONFLICT_KEEP_BEST=1`（`run.env` 以 `override=False` 载入，进程环境优先）；两腿共读 `run.env`，改文件会同时翻 live。
- **灰度门槛（可复核，须同时满足）**：demo 腿**连续 ≥ 96 个 15 分钟决策周期**（= 24h）**且**实际观察到 **≥ N 次同 quote 冲突**（O-4，建议 N=5）；节假日/薄流动性时段不计。
- **检查项**：① `CCY_DIR_CONFLICT`/`CCY_BUCKET` 计数与候选分布预期一致；② 每 quote 组"保留结果"符合"方向守卫 + 币种桶"规则；③ **无** naked/stranded-flat 事件；④ **无** `FLIP-RECOVERY FAILED`；⑤ **无**新增审计写入错误。
- 满足以上后先翻 **demo 腿**，live 腿观察再翻；回滚 = 删除 cron 前缀 / 置 0，下一轮生效。

### Stage G / Stage H — **保持 Deferred（审计价格字段除外，见 O-3），本轮不改行为逻辑**
- **G**：审计补 `candidate_pool=topN_subset|full`；定义守卫/桶/截断影子口径。**"误杀率"离线 outcome 定义**（须可复算）：
  - 审计行记录**按方向取价**的入场价、SL、TP；被拦候选在拦后 **8 根 bar** 内：**先触 TP（扣成本后盈利）= 误杀**，**先触 SL = 正确拦截**；**同一 bar 双触 = 正确拦截**；**都未触 = indeterminate（排除）**。
  - **指标**：拦截率、被拦事后胜率、**误杀率 = 误杀数 /（误杀数 + 正确拦截数）**（indeterminate 单列，不入分母）。
  - **取代说明（历史决策）**：v2.2 的 MFE/MAE 阈值法（`fav/adv − threshold` 判越阈）**已被取代**——不利波动一旦超过成本即计一侧越阈，多数样本会成 tie，分辨力不足。
- **H**：cost/RR/spread 入排名、`HIGH_CORRELATION` 相关性、快照屏障、全量货币强弱矩阵。

## 5. 四项 L2/L3 最终决定（本轮结论）

| # | 决定 | 落地 |
|---|---|---|
| D-1 | **Stage D**（文档 + 注释级对齐 + Effective Config Snapshot） | **已完成** |
| D-2 | **Stage F 升为高优先级**（AST 断言 → 可复现 fake-broker 场景，覆盖 `ROTATION_AFTER_FLIP`/`POST_FLIP_QUERY_FAILURE`/`NET_EXPOSURE_COUNTERFACTUAL`） | 见 §4 / §6 |
| D-3 | **Stage C 维持实仓拦截（`SHADOW=0`）**——⚠️ 与总结 §10"先观察真实运行再从影子转拦截"冲突，**待 O-2 确认** | 现网暂不变 |
| D-4 | **本文件正式双语化**（中/英合并），对齐重大决策惯例 | 即本文档 |

**附加固定决定**：Stage E **DEFERRED**，硬门控见 §4；`ROUTER_CONFLICT_KEEP_BEST` **保持 0**。

### 待 Owner 决定（Open decisions for the Owner）

| # | 问题 | 建议 |
|---|---|---|
| O-1 | F9：(a) 保留保守行为并写明；(b) 从首轮 S3 前的列表重跑（改行为） | (a) |
| O-2 | Stage C：退回影子，或书面记录豁免与风险 | 退回影子 |
| O-3 | 现在就给审计加入场价/SL/TP、给反手失败写拒因（小改代码） | 是 |
| O-4 | 灰度最少同 quote 冲突次数 N | 5 |
| O-5 | 编排测试方式：把 S3→S6 抽成一个函数，或用 fake 导入 bot | 抽函数 |

## 6. 每阶段验收标准（Acceptance criteria）

| Stage | 验收（可测） | 通过判据 |
|---|---|---|
| **D** | §4 Stage D 余项完成 | 无自相矛盾；被取代项均有"历史决策"标记；**不改逻辑/行为代码**（仅允许已列出的**注释级**改动） |
| **F** | §4 表中**全部场景**，经 `main()` 实际代码路径（纯函数场景除外） | 全部通过；每个场景**逐条**给出 输入 / 预期状态变化 / 拒绝原因 / 断言边界；总结 §10 的 "source-assertion only" 归零；相对基线无**新增**失败 |
| **E** | F 全绿 → L2 → demo cron 覆盖 → live | §4 灰度门槛与检查项**全部**满足；`CCY_DIR_CONFLICT` 计数与预期一致；回滚（=0）可即时生效 |
| **G / H** | 本轮延后 | 无验收（Deferred）；G 的"误杀率"口径已按 §4 定义待实现 |

## 7. Stage E 门控风险说明（Risk notes · gated rollout）

1. **门控不可绕过**：F 全部行为测试通过前，**不得**提交 Stage E 的 L2 审批；`KEEP_BEST` 维持 0。
2. **回滚 ≠ 无损失**：置 0 可即时恢复旧整组清空，但"**误保优**"造成的实际亏损**不会随回滚消失**——故必须先有行为测试背书。
3. **数据缺口**：Stage C 已实仓拦截，而审计缺价格字段（F11）期间，被拦候选的 outcome 只能事后从 K 线近似重建。
4. **规则交互**：开启后结果受**方向守卫 + 币种桶**两条规则共同决定（非独立 quote 组仲裁器）；币种桶不重复计入候选自身持仓。
5. **灰度门槛（可复核）**：以 §4 Stage E 为准（**≥ 96 周期且 ≥ 24h**，同一观察窗口，两者**同时**满足；另需 ≥ N 次同 quote 冲突）。
6. **可观测前置**：建议在 Stage E 前至少有审计 `candidate_pool` 标记（Stage G），否则无法判断候选池是全量还是 Top-N 子集。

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
| 5 | This document (multi-party review → consolidated) | **Review & plan layer.** TRAE (initial) → ChatGPT (revision) → CodeGPT (verification) → Dola (consolidation spec) → Claude (code-checked revision). |

> Reading order: #1 proposal → #2 gap → #3 spec → #4 implementation → #5 review & plan.

## 2. Findings F1–F13

| # | Severity | Verified conclusion | Evidence (file:line) |
|---|---|---|---|
| F1 | High | `ROUTER_CONFLICT_KEEP_BEST=0` → the legacy whole-quote-group clearing still runs **before** the S3 direction guard; **the `ROUTER_CONFLICT_KEEP_BEST` fix (delegating the legacy group-clear to the direction guard's keep-best) is not active** | [run.env:83](../../run.env#L83) · [v685:4667-4710](../../fx_trade_bot_v685.py#L4667-L4710) |
| F2 | High (**partly resolved**) | Stage F (`3efe2ee`) extracted 4 pure seams and added scenarios. But `_run_flip_stage` is a hand-written copy of S3b without the first S3 pass, legacy group-clear or S4–S6; `ROTATION_AFTER_FLIP` and `NET_EXPOSURE_COUNTERFACTUAL` call pure helpers only. The §4 definition of "behaviour-level" is not yet met; "down to zero" in summary §10 overstates it | `tests/test_entry_arbitration.py` |
| F3 | Med (**resolved by this revision**) | Doc drift: design erratum not written back (§2.1.3 `demo=3`, §3.3 `MAX_ENTRIES=10`); summary snapshot stale (§6 table, §7.2/§10 `quote_ts_ms=null`). **All written back / refreshed as of this revision (2026-12-30) — see §3** | [design:54](ENTRY_ARBITRATION_FINAL_DESIGN.md#L54) · [:99](ENTRY_ARBITRATION_FINAL_DESIGN.md#L99) · [summary:104-113](ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md#L104-L113) |
| F4 | Med | Shadow metrics cover only the S2 gate (`persist_shadow_*.jsonl`); guard/bucket/truncation "misfire rate" only enters the audit JSONL, no offline contract | [v685:4656](../../fx_trade_bot_v685.py#L4656) |
| F5 | Med | `USE_TOP_PAIRS_ONLY=True` pre-screens pairs before scoring; the audit has **no `candidate_pool`** → cannot tell full vs Top-N subset from the log alone | [v685:475](../../fx_trade_bot_v685.py#L475) · [:3079](../../fx_trade_bot_v685.py#L3079) |
| F6 | Low | Legacy group-clear (else branch) coexists with `arbitrate_exposure` → **this is KEEP_BEST's one-key rollback path**, not a defect | [v685:4663-4675](../../fx_trade_bot_v685.py#L4663-L4675) |
| F7 | Low | `reserve_rotation_slot`'s `held` branch is unreachable (`_new_pending` already excludes `_flip_ids`) → **defensive retention**, not a defect | [candidate_ranking.py:13-27](../../utils/candidate_ranking.py#L13-L27) |
| F8 | — (**withdrawn**) | The `Dockerfile` CMD already runs `fx_trade_bot_v685.py`, with a warning not to trade from the image → v2.2's "CMD still points to `fx_trade_bot.py`" does not hold | [Dockerfile:19-25](../../Dockerfile#L19-L25) |
| F9 | High | New entries dropped by the first S3 pass on the **pre-flip** book never come back (the re-run sees survivors only). `test_stage_f_post_flip_s3_rerun_uses_post_flip_book` skips that pass and asserts GBP_JPY passes; in `main()` order it is rejected `CCY_DIR_CONFLICT` | [v685:4739](../../fx_trade_bot_v685.py#L4739) · [:5213](../../fx_trade_bot_v685.py#L5213) |
| F10 | Med | A `FAILED`/`REDUCED` reverse gets no reject reason; the audit shows `NOT_SELECTED` | [v685:5180-5203](../../fx_trade_bot_v685.py#L5180-L5203) |
| F11 | Med | Audit rows have no entry price/SL/TP, so the misfire rate cannot be recomputed from the audit; `current` is the bid even for BUY | [v685:3828](../../fx_trade_bot_v685.py#L3828) |
| F12 | Med | An owned same-direction duplicate hits `SKIP DUPLICATE` in the signal loop and never reaches `arbitrate_exposure`; the S3 bypass is reached by a position the bot does not own | [v685:4227](../../fx_trade_bot_v685.py#L4224-L4227) · [:5094](../../fx_trade_bot_v685.py#L5094) |
| F13 | Low (latent) | Pyramid add-ons order directly from the signal loop, bypassing S2/S3/S5; off by default | [v685:1657](../../fx_trade_bot_v685.py#L1657) · [:4137](../../fx_trade_bot_v685.py#L4137) |

**Verification summary**: F1 and F4–F7 hold; F3 resolved; F2 partly resolved; F8 withdrawn; F9–F13 are new in this revision.

**Naming convention**: `F1–F13` are **finding IDs only**. Stage F **test scenarios** always use names, to avoid colliding with finding IDs:
`ROTATION_AFTER_FLIP`, `POST_FLIP_QUERY_FAILURE`, `NET_EXPOSURE_COUNTERFACTUAL`, `POST_FLIP_S3_RERUN`, `CCY_DIR_GUARD_SAME_QUOTE`, `HELD_DUPLICATE_SIGNAL`, `KEEP_BEST_SWITCH`.

**Decision-ID convention**: this round's L2/L3 decisions are `D-1`–`D-4` (§5). The phrase **"the `ROUTER_CONFLICT_KEEP_BEST` fix"** refers specifically to the fix that delegates the legacy group-clear to the direction guard's keep-best (what F1 points at), **not** `D-3` (the decision to keep Stage C in real-blocking mode); the two must not be conflated.

**Reviewer addendum (corrected)**: v2.2 read "held but not a flip" as a same-direction duplicate signal; see F12 for the actual case (an owned duplicate is `SKIP DUPLICATE`d in the signal loop). [entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) · [v685:5044-5048](../../fx_trade_bot_v685.py#L5044-L5048)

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
| `ROUTER_CONFLICT_KEEP_BEST` | 0 | 0 | ❌ legacy | [:83](../../run.env#L83) (this fix inactive; flipped only at Stage E) |
| `MIN_SIGNAL_PERSIST_BARS` | 2 | 0 | ✅ 2 | [:96](../../run.env#L96) |
| `MIN_SIGNAL_PERSIST_SHADOW` | 0 | 1 | ✅ real block | [:97](../../run.env#L97) shadow detail still written |
| `MAX_PER_CURRENCY` | 3 | 0(off) | ✅ 3 | [:211](../../run.env#L211) |
| `CCY_DIR_GUARD` | 1 | 0(off) | ✅ | [:227](../../run.env#L227) |
| `ROTATION_ENABLED/DELTA/MIN_HOLD_BARS` | 1/25/8 | — | ✅ | [:118-121](../../run.env#L118-L121) |
| `MAX_HOLD_BARS` | 0 | 12 | ✅ expiry-off | [:108](../../run.env#L108) |
| `USE_TOP_PAIRS_ONLY` | code default True | True | ✅ pre-screen | [v685:475](../../fx_trade_bot_v685.py#L475) |
| `DRY_RUN` | false | true | ✅ **orders are sent** | [run.env:41](../../run.env#L41); CLI can override |

> Deltas vs the work-summary §6 (stale): `ROUTER_FLIP_EXEMPT` 0→**1**; `MIN_SIGNAL_PERSIST_BARS` 0→**2**; `MIN_SIGNAL_PERSIST_SHADOW` 1→**0**; `quote_ts_ms` "always null"→ **populated (local capture time)**; `MAX_OPEN` snapshot wording corrected from "code default 10" to "profile base 6 / run.env override 10 / dynamic ON (profiles 2/3)".

## 4. Staged work breakdown (Stage D → F → [E gated] → G → H)

### Stage D — Document alignment (**done** · docs + comment-only, no logic change)
- ① design erratum written back (§2.1.3, §3.3 aligned to "unified 1 / superseded"): **done** (old plan §7.0-7.2, Appendix #4/#5 kept and tagged "historical decision, superseded").
- ② summary snapshot refreshed (§6 table, §7.2, §10) to the §3 values: **done**.
- ③ semantics tightened (design §8 `quote_ts_ms` caveat): **done**.
- ④ anti-deletion notes added (`v685` KEEP_BEST else / `candidate_ranking.py` `held`): **done**.
- ⑤ **Effective Config Snapshot** section added: **done** (see §3 here).
- **Remaining**: change "source-assertion only down to zero" in summary §10 to "partly resolved" (F2).

### Stage F — Behaviour-level verification (**in progress · not met**)
- **Goal**: replace the **static AST/source assertions** for the **flip safety fixes** with **reproducible behaviour-level scenario tests**.
- **Definition of "behaviour-level"**: the assertion target is the **observable state after the execution orchestration** (order/close calls, position/ledger sets, the `reject_sink` record, audit rows), **not** source text, AST structure or local variables.
- **Orchestration requirement**: tests must drive the **same code `main()` runs**: **first S3 → (legacy-clear switch) → S3b → S3 re-run → S4–S6**. A hand-written orchestrator that mirrors S3b only (today's `_run_flip_stage`) does **not** qualify. See O-5 in §5.
- **Scenarios that must run through orchestration** (risk lives on the execution path; pure helpers cannot cover it): `ROTATION_AFTER_FLIP`, `POST_FLIP_QUERY_FAILURE`, `POST_FLIP_S3_RERUN`, `NET_EXPOSURE_COUNTERFACTUAL`, `HELD_DUPLICATE_SIGNAL`.
- **Scenario that may test the pure function only**: `CCY_DIR_GUARD_SAME_QUOTE` (the direction-guard / bucket ordering & rejection decision; `arbitrate_exposure` is pure — feed candidate tuples and assert the reject reason).

| Scenario | Input | Expected state change | Reject reason | Assertion boundary | Status |
|---|---|---|---|---|---|
| `ROTATION_AFTER_FLIP` | open count ≥ `MAX_OPEN`; P has the lowest FINAL and flips successfully; Q is next weakest, held ≥ 8 bars, not in deep loss; new candidate FINAL ≥ Q + 25 | Q is closed, P is not; P stays on the book | rotation pool excludes P (no churn) | post-orchestration `_rot_pool` excludes P; P still in ledger [v685:5239-5241](../../fx_trade_bot_v685.py#L5239-L5241) | pure helper only |
| `POST_FLIP_QUERY_FAILURE` | close succeeds → reverse `FAILED`/`REDUCED` and recovery fails → query raises or returns `ERROR` | the **local book** keeps the original side and count (the account may really be flat); `FLIP-RECOVERY FAILED` alert. Contrast: only `NONE` releases | currently `NOT_SELECTED` (F10) | position not cleared; "conservative keep / re-check actual book" log present [v685:5042-5043](../../fx_trade_bot_v685.py#L5042-L5043) | partial (hand-written orchestrator) |
| `POST_FLIP_S3_RERUN` (a) | long USD_JPY held; flip to short + new SELL GBP_JPY | rejected `CCY_DIR_CONFLICT` in the first pass, **not restored** after the flip (O-1 option a) | `CCY_DIR_CONFLICT` | reason matches the **pre-flip** exposure (not aligned to post-flip) | current test asserts the opposite (F9) |
| `POST_FLIP_S3_RERUN` (b) | long EUR_USD held; flip to short + new SELL USD_JPY | passes first, rejected `CCY_DIR_CONFLICT` on re-run | `CCY_DIR_CONFLICT` | post-re-run `reject_sink` reasons match the **post-flip** exposure (not the pre-flip one) | missing |
| `NET_EXPOSURE_COUNTERFACTUAL` | pre-run book `_pre_run_open` + this-run candidates incl. a flip | audit-row `net_exposure_after` equals the hand-computed value | — (audit field) | hand-computed per-candidate counterfactual == audit value [v685:4723-4727](../../fx_trade_bot_v685.py#L4723-L4727) · [:5364](../../fx_trade_bot_v685.py#L5364) · [:5397](../../fx_trade_bot_v685.py#L5397) | pure helper only |
| `CCY_DIR_GUARD_SAME_QUOTE` | long EUR_USD held + BUY GBP_USD (90), SELL AUD_USD (70) | the weaker one is rejected | `CCY_DIR_CONFLICT` | `reject_sink[id(c)] == "CCY_DIR_CONFLICT"` [entry_arbitration.py:178-187](../../utils/entry_arbitration.py#L178-L187) | passes |
| `HELD_DUPLICATE_SIGNAL` (a) | owned position + same-direction signal (pyramid off) | skipped in the signal loop: no candidate, no audit row, no order | none | the candidate never enters S3 (see F12) | missing |
| `HELD_DUPLICATE_SIGNAL` (b) | position on the instrument not owned by the bot + signal | not re-checked by S3; SKIP duplicate at execution; no order, no close | none (`kept.append`) | candidate not rejected by S3; distinguished from flip candidates (`_flip_ids`) [entry_arbitration.py:171-173](../../utils/entry_arbitration.py#L171-L173) | partial |
| `KEEP_BEST_SWITCH` | empty book: BUY EUR_USD (90), SELL AUD_USD (80); switch at 0 and 1 | 0: both `QUOTE_DIR_CONFLICT`; 1: EUR_USD kept, AUD_USD `CCY_DIR_CONFLICT` | `QUOTE_DIR_CONFLICT` / `CCY_DIR_CONFLICT` | `reject_sink` reasons follow the rules under both switch states | missing (this is what Stage E flips) |

### Stage E — Activate Stage B (**DEFERRED · hard gate**)
- **Hard gate**: every row above passes before L2 submission; keep `ROUTER_CONFLICT_KEEP_BEST=0` for now.
- **Demo leg only**: keep `run.env` at 0 and prefix the demo cron lines with `ROUTER_CONFLICT_KEEP_BEST=1` (`run.env` loads with `override=False`, so the process environment wins). Both legs read `run.env`, so editing the file would flip live too.
- **Canary gate (verifiable, both required)**: the demo leg for **≥ 96 consecutive 15-minute decision cycles** (= 24h) **and** **≥ N same-quote conflicts actually observed** (O-4, proposed N=5); holiday/thin-liquidity periods do not count.
- **Checks**: ① `CCY_DIR_CONFLICT` / `CCY_BUCKET` counts match the candidate-distribution expectation; ② the per-quote-group "kept" result follows the "direction guard + bucket" rule; ③ **no** naked/stranded-flat events; ④ **no** `FLIP-RECOVERY FAILED`; ⑤ **no** new audit-write errors.
- After that, flip the **demo leg** first, then the live leg after observation; rollback = remove the cron prefix / set 0, effective next cycle.

### Stage G / Stage H — **remain Deferred (except the audit price fields, see O-3); no behavioural logic changes now**
- **G**: add `candidate_pool=topN_subset|full` to the audit; define guard/bucket/truncation shadow metrics. **Offline "misfire rate" outcome definition** (must be recomputable):
  - Audit rows record the **side-correct** entry price, SL and TP; within **8 bars** after a candidate is blocked: **TP first (profitable after costs) = misfire**, **SL first = correct block**; **both in one bar = correct block**; **neither = indeterminate (excluded)**.
  - **Metrics**: block rate, post-hoc win rate of blocked candidates, **misfire rate = misfires / (misfires + correct blocks)** (indeterminate reported separately, not in the denominator).
  - **Superseded (historical decision)**: v2.2's MFE/MAE threshold method (`fav/adv − threshold`) is **superseded** — any adverse move beyond cost counts as one side crossing, so most samples would tie, giving poor resolution.
- **H**: cost/RR/spread into ranking, `HIGH_CORRELATION`, snapshot barrier, full strength matrix.

## 5. Four L2/L3 final decisions (this round)

| # | Decision | Landing |
|---|---|---|
| D-1 | **Stage D** (docs + comment-only alignment + Effective Config Snapshot) | **done** |
| D-2 | **Stage F promoted to high priority** (AST → reproducible fake-broker scenarios, covering `ROTATION_AFTER_FLIP`/`POST_FLIP_QUERY_FAILURE`/`NET_EXPOSURE_COUNTERFACTUAL`) | §4 / §6 |
| D-3 | **Stage C stays in real-blocking mode (`SHADOW=0`)**. ⚠️ Conflicts with summary §10 (observe real runs before moving from shadow to enforce); **pending O-2** | production unchanged for now |
| D-4 | **This document is formally bilingual** (ZH/EN consolidated) | this document |

**Additional fixed decision**: Stage E **DEFERRED** (hard gate, §4); `ROUTER_CONFLICT_KEEP_BEST` **stays 0**.

### Open decisions for the Owner

| # | Question | Recommendation |
|---|---|---|
| O-1 | F9: (a) keep the conservative behaviour and document it; (b) re-run from the pre-S3 list (behaviour change) | (a) |
| O-2 | Stage C: return to shadow, or record the waiver and its risk | return to shadow |
| O-3 | Add entry price/SL/TP to the audit and a reason for failed flips now (small code change) | yes |
| O-4 | Minimum same-quote conflicts N for the canary | 5 |
| O-5 | How to drive orchestration: extract S3→S6 into one function, or import the bot with fakes | extract |

## 6. Acceptance criteria per stage

| Stage | Testable acceptance | Pass criterion |
|---|---|---|
| **D** | the remaining Stage D item in §4 | no self-contradiction; every superseded item tagged "historical"; **no logic/behaviour code changed** (only the **comment-level** edits already listed) |
| **F** | **every scenario** in the §4 table, on the code path `main()` runs (except the pure-function one) | all pass; each scenario states input / expected state change / reject reason / assertion boundary **item by item**; §10 "source-assertion only" eliminated; **no new** failures against baseline |
| **E** | F green → L2 → demo cron override → live | every §4 canary condition and check met; `CCY_DIR_CONFLICT` counts as expected; rollback (=0) immediate |
| **G / H** | deferred this round | no acceptance (Deferred); G's misfire-rate contract defined in §4, pending implementation |

## 7. Stage E gated-rollout risk notes

1. **Gate is not bypassable**: before all Stage F behavioural tests pass, Stage E **must not** be submitted for L2; `KEEP_BEST` stays 0.
2. **Rollback ≠ no loss**: setting 0 restores legacy group-clear instantly, but losses from **"keeping the wrong best"** do **not** vanish with the switch — hence the behavioural-test prerequisite.
3. **Data gap**: Stage C already blocks real entries, while the audit lacks prices (F11); outcomes of blocked candidates can only be approximated later from candles.
4. **Rule interaction**: once enabled, results depend on **both** the direction guard and the currency bucket (not an independent quote-group arbiter); the bucket does not double-count a candidate's own position.
5. **Canary gate (verifiable)**: as defined in §4 Stage E (**≥ 96 cycles AND ≥ 24h**, same observation window, **both** satisfied; plus ≥ N same-quote conflicts).
6. **Observability prerequisite**: Stage G (`candidate_pool` flag) is advisable before Stage E, otherwise full-vs-Top-N cannot be told from the log.

---

## 归档说明 / Archival note

本文档仅记录**结论与计划**；Stage D 的正文改动另起，遵循"文档先行、范围最小、行为可逆、可审计"。This document records **conclusions and plan only**; the Stage D edits are done separately, under "docs first, minimal scope, reversible, auditable".
