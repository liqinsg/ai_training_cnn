# C2 开发计划 · 交易宇宙 8→28（分支 `feat/c2-28pairs`）

- **日期**：2026-12-31
- **分支**：`feat/c2-28pairs`（从 `v2026d29 @ 988d199` 切出，已 push 远端）
- **性质**：**开发计划 / 新 session 交接文档**。本文不改任何代码 / 参数 / cron / 配置。
- **适用**：本 session 已过长；**C2 开发在新 session 进行，从 [C2_DEVELOPMENT_SPEC_v2_20261231.md](./C2_DEVELOPMENT_SPEC_v2_20261231.md) 起步**（实施细节以 v2 为准；本文与其冲突处以 v2 为准，见 v2 §10）。
- **关联归档**（详见 §10）：
  - [C2_DEVELOPMENT_SPEC_v2_20261231.md](./C2_DEVELOPMENT_SPEC_v2_20261231.md)（**实施文档，取代 v1**；W1–W7 工作分解 + 阶段编排）
  - [28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) §9.4（真实工程硬前置）
  - [ENTRY_SUPPLY_ATTRIBUTION_20261231.md](../entry_arbitration/ENTRY_SUPPLY_ATTRIBUTION_20261231.md)（供给侧归因）
  - [BUCKET_GRAY_SHADOW_T1_T2_20261231.md](../entry_arbitration/BUCKET_GRAY_SHADOW_T1_T2_20261231.md)（桶灰度影子回放）
  - [C1_ENTRY_SUPPLY_BLOCKED_20261231.md](../entry_arbitration/C1_ENTRY_SUPPLY_BLOCKED_20261231.md)（C1 指标实施）
  - [STRENGTH28_PORTING_PLAN_20261230.md](../STRENGTH28_PORTING_PLAN_20261230.md)（强弱层移植方案）
  - [STRENGTH28_SHARED_CORE_PLAN_20261230.md](../STRENGTH28_SHARED_CORE_PLAN_20261230.md)（共享核方案）

---

## 0. TL;DR

1. **Dola 的 Phase 0–6 路线骨架是合理的**（分阶段放开、每步留审计、老 8 对基线常驻），**作为"激活闸门"采用**。
2. **但它有两处必须纠正**：
   - **(a) 口径错**：通篇 "SHADOW ONLY / SHADOW first" 是 **shadow-only 思路**，与既定纪律冲突。正确的是 **一份主代码、三线同台**（见 §2）。闸门管的是**激活范围**，不是**代码住在哪**。
   - **(b) 视野窄**：它把 C2 当成"列 28 对 + 补数据 + 跑回测"的普通扩品种，**漏掉了本项目已审计定死的 6 项硬前置**（§4）——尤其"**13/28 对当前连打分都进不去**"这个阻断级事实，以及"候选源被截断到 ≤18 对"这个结构性坑。
3. **真正的杠杆不是"对数变多"，而是"方向变散"**：影子已证明把桶上限 3→5 收益近乎一次性用完（3→4 释放 ~99%），因为被放行的供给 **96% 是同向 SELL**（`EUR_USD`/`GBP_USD`/`AUD_JPY` SELL = **做多 USD 和 JPY**，即做空 EUR/GBP/AUD）。扩宇宙若只增加**做多 USD 和 JPY**的腿，**不解决问题**。成功判据必须是**新增放行的方向分散度**，而非开仓数量。
4. **C2 与 C1 观测期解耦但不脱钩**：C2 是否立项、先做"阶梯 1（精细化配额）"还是直接扩宇宙，由 C1 连续 2–3 个交易日的实盘阻塞画像（分支 ①②③）决定（见 §7）。

---

## 1. 目标与非目标

**目标**
- 把**评估宇宙**从当前登记 13 对（`DEFAULT_PAIRS`；白名单桶 8 或 13 对）扩到 **28 对（真实新增 NZD / CAD 及全部交叉盘）**，缓解 `CCY_BUCKET` 单币种桶瓶颈（C1 测得占高分供给 **79%**）。
- 全程遵守 **一份主代码、三线同台**；不改动老 8 对的行为等价性（在 8 对子集上与被冻结基线：候选集/排名序/桶计算一致；分数绝对值自 **P3.5** 重定标起有意改变，见 §5/§6）。

**非目标**
- 不在本阶段追求"多开仓"；不以"成交笔数上升"为成功。
- 不改动交易语义之外的东西（不重构无关模块、不动 exit/SL/TP）。
- 不新增第二份 28 对定义 / 第二套强弱实现（与 `global_portfolio_router.py` 孤儿、`currency_strength` 共享核的关系见 §4-⑦、§8）。

---

## 2. 三线同台纪律（纠正 Dola 的 "SHADOW ONLY"）

> 这是**第一原则**，先于任何工程步骤。

| 线 | 角色 | 回答什么 |
|---|---|---|
| **shadow** | **离线分析** | 同一份代码的**离线回放**：回测、分数分布、MC、对账 |
| **demo** | **运行体感** | 实时行情 + 券商 API + 虚拟资金，看"实际跑起来什么样" |
| **live** | **一致性与体感** | ① 校验与 demo **是否一致**；② 真金白银才有"心动的感觉"，demo 看久了眼睛花、没体感 |

**铁律**
- **同一段主代码**被三线调用，**不加 `shadow` 开关**（C1 已如此落地，见 [C1 报告](../entry_arbitration/C1_ENTRY_SUPPLY_BLOCKED_20261231.md) §3.1）。
- **"只读" ≠ "shadow-only"**：只读描述"读写什么"（不发单/不改决策），三线描述"跑在哪"。
- **"三线" ≠ "会下单"**：影子只做离线分析，不产生订单；风控由**配置 / 闸门**表达，**不靠"把工程关进影子"来躲避**。
- **闸门管激活范围、不管代码归属**：C2 可以用"先在 demo 生效、live 暂不放行新对"的闸门，但那份代码**必须就是 live 将来要跑的那份**，只差一个开关/白名单，而非另写一份影子原型。

---

## 3. 对 Dola Phase 0–6 的评审

### 3.1 保留（合理）
- **分阶段 gate + 每步留书面审计**（Phase 0–6 的骨架）。
- **老 8 对基线常驻可比**（Phase 0 步 1、Phase 5 步 3）。
- **feature flag + 灰度放行**（Phase 4 步 1、Phase 6 步 1）。
- **Phase 5 = 与基线只读并行、不下新单**——这正是"三线同台"的 live 一致性用法，方向对。

### 3.2 视野缺口（必须补/改）

| # | Dola 的写法 | 缺口 | 依据 |
|---|---|---|---|
| A | 通篇 "SHADOW ONLY" | 违反三线同台纪律；把"闸门"误写成"代码藏进影子" | §2 |
| B | Phase 1 "把 28 对写进 `forex_pairs.json`" 即算定义宇宙 | **不够**：还须扩 `ALL_PAIRS` + `YAHOO_TO_OANDA`，否则含 NZD/CAD 的符号被**静默丢弃** | [审计 §9.3①](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) |
| C | 未提"13/28 对无法打分" | 阻断级：强弱引擎只覆盖 6 币，**缺 NZD/CAD**，`gap=None` 进不了评分 | [审计 §2.3](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) |
| D | Phase 2 "FCV2 OOD 评估" 泛化 | 需说清：**XGB 是单一全局模型、无 pair 特征**（新对非"模型 OOD"）；真正的 OOD 在 **S（强弱）与 M（MC）**；且扩池会**改变老 8 对的横截面上下文** | [审计 §2.2/§3.5/§3.6](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) |
| E | Phase 3 "算新 CCY_BUCKET 占比，与 Phase-0 基线比" | **分母口径错**：8→28 后候选集变了，原始占比不可直接比；须固定 pair 子集对比（见 §6） | 本文 §6 |
| F | 默认"扩宇宙 ⇒ 去 USD/JPY 集中" | **无机制**：扩池若不带来反向/中性高分候选，桶照样满；影子已证缺点 | [桶灰度 §四](../entry_arbitration/BUCKET_GRAY_SHADOW_T1_T2_20261231.md) |
| G | 未提候选源截断 | `build_top_pairs` 只产"最强 3 币 × 最弱 3 币"（≤18 对），**永远给不出全 28**；"评估宇宙=28"必须改候选源 | [审计 §9.3②](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) |
| H | 未提 `X==0.0` 回退 bug | 真实空头概率恰为 0.0 时被误判"模型缺失"→错误回退；**正确性缺陷，一行修** | [审计 §9.3③](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) |
| I | 未提 S 顶格饱和 / 阈值重定标 | S 除数 3.5 过小 → 38%+ 样本 S=100，"强候选间失去分辨率"；须与 `MIN_CONVICTION` 等**同批**重定标 | [审计 §3.1/§9.4⑤](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) |
| J | 未提"评估宇宙 vs 执行权限"语义拆分 | 白名单应从"谁能被打分"降格为"本轮允许下单的执行闸"，两件事分开 | [审计 §9.2/§9.4⑥](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) |
| K | 未提既有"共享核"工程 | 强弱层应落在 `currency_strength` 共享核上（in-progress），**不要新增第三份实现** | [共享核方案](../STRENGTH28_SHARED_CORE_PLAN_20261230.md) |

**结论**：**Dola 的"阶梯"留下，Dola 的"内容"按 §4/§5 重写。**

---

## 4. 真实工程硬前置（代码锚点已核验，行号以当前工作树为准）

> 来源：[审计 §9.4](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md)，本文复核并补 ⑦。

| 步 | 内容 | 代码锚点 | 性质 |
|---|---|---|---|
| ① | **新增评估宇宙（不碰执行名单与扫描名单）**：`forex_pairs.json` **新增 `EVAL_UNIVERSE`(28)**；`DEFAULT_PAIRS` / `WHITELIST` / `ALL_PAIRS` **一律不动**——`config_bot` 由同一 list 派生 `WHITELIST` 与 `ALL_PAIRS`（`ALL_PAIRS` 驱动扫描 / 取数 / D-Gate，无开关扩它即偏离基线）；只扩 `YAHOO_TO_OANDA` **映射表** = `DEFAULT_PAIRS ∪ EVAL_UNIVERSE`，**只增不减**（未平仓位需要映射）。**28 对进入评估走 W6 的 `EVAL_PAIRS`（受 `C2_EVAL_ENABLED` 门控），不由本项直接生效** | [fx_trade_bot_v685.py L1894](../../fx_trade_bot_v685.py#L1894) / [L1908](../../fx_trade_bot_v685.py#L1908) / [L1931](../../fx_trade_bot_v685.py#L1931)；[forex_pairs.json](../../forex_pairs.json)；[config_bot.py L36](../../config_bot.py#L36) / [L195-196](../../config_bot.py#L195-L196) | **硬前置**（否则映射缺失的符号在 L1931 后被**静默丢弃**）；**不得**扩 `WHITELIST`/`ALL_PAIRS`，否则 W6 落地前即放开下单 / 偏离基线 |
| ② | **补 NZD/CAD 强弱层（路径 A）**：增加锚对 NZD_USD / USD_CAD / NZD_JPY / CAD_JPY / AUD_NZD / NZD_CAD，但**只给 NZD / CAD 记分，原 6 币的样本与分值逐字段不变**。⚠️ **不可**用"6→8 全量重算"：`build_strength_matrix` 对每个币的锚对取平均 → USD/JPY 等老币分值也会变，**直接违反 P1 的老 8 对等价验收**。⚠️ **币域扩与锚对扩必须同一 commit**：只扩币域不扩锚对 → NZD/CAD 样本数恒 0、强度恒 0.0（幻零）。⚠️ `build_top_pairs` 在 `C2_EXEC_FULL_SCAN` 关时**只对原 6 币排名**，否则 NZD/CAD 会挤掉老币种的 Top3/Bottom3。验收断言 **NZD/CAD 强度样本数 > 0 且符号 / 时间对齐**（`gap != None` 不足以防幻零）。⚖️ 口径不对称，W5 复评 | [utils/strategy_config.py L10](../../utils/strategy_config.py#L10) / [L13](../../utils/strategy_config.py#L13)；[strategy_helpers.py L194](../../utils/strategy_helpers.py#L194) | 阻断级（否则 13/28 对 `gap=None`） |
| ③ | **修 `X==0.0` 回退门控**：仅按**原始 `None`** 门控（在 L2442 覆盖 `xgb_prob` 前记 `_xgb_none = xgb_prob is None`，改 `if _xgb_none:`）；**勿用 `_xgb_missing`**——`XGB_MISSING_NEUTRAL` 关时它恒假 | [fx_trade_bot_v685.py L2441-L2442](../../fx_trade_bot_v685.py#L2441-L2442)、[L2554-L2555](../../fx_trade_bot_v685.py#L2554-L2555) | 正确性，一行 + 测试（**独立先行**） |
| ④ | **候选源改全 universe**（弃"最强 3×最弱 3"）：评估路径在 W6 已全量，本项只加真实开关 `C2_EXEC_FULL_SCAN` 决定**执行路径**（现 `USE_TOP_PAIRS_ONLY` 在 v685 写死 `True`，配置无法关闭） | [build_top_pairs L2274](../../fx_trade_bot_v685.py#L2274)；[L495](../../fx_trade_bot_v685.py#L495) | 结构性（P2） |
| ⑤ | **S 除数 + 阈值联合重定标**（除数 3.5 → 不顶格量级；`MIN_CONVICTION`/`ROTATION_DELTA`/`run.env MIN_GAP=0.9314` 联动） | [S 计算 L2530](../../fx_trade_bot_v685.py#L2530)；[calc_weighted_score L2423](../../fx_trade_bot_v685.py#L2423)；[run.env L47](../../run.env#L47) | 校准（**同批，勿拆**；③ 不属本批） |
| ⑥ | **三集合拆分**：`EXEC_PAIRS`（下单 / 冲突收敛 / 敞口仲裁 / 轮换）/ `EVAL_PAIRS`（取数 / D-Gate / MC / XGB / 打分 / 审计，=28）/ `POSITION_PAIRS`（持仓扫描 / exit / `MAX_OPEN`）；`WHITELIST` 与 `ALLOWED_PAIRS` 语义不变。**随本项提交：审计 `score_parts` 增加 `gap_raw`**（现仅存 S/R/G/A/X/M；S 在 100 处截断，事后无法反推 gap，P3/P3.5 依赖它） | [config_bot.py L195-196](../../config_bot.py#L195-L196)；[fx_trade_bot_v685.py L372](../../fx_trade_bot_v685.py#L372)；[L3911-3913](../../fx_trade_bot_v685.py#L3911-L3913)；[score_parts L4655-4658](../../fx_trade_bot_v685.py#L4655-L4658) | 架构（**P1 最先**：扩白名单即放开下单） |
| ⑦ | **强弱层落在共享核** `currency_strength`（两 bot 同一份实现），`ai_training_cnn` 侧用薄适配 + 开关 | [共享核方案 §7](../STRENGTH28_SHARED_CORE_PLAN_20261230.md) | 架构（防第三份实现漂移） |

**OOD 的真实含义（纠偏 D）**
- XGB 是**单一全局模型**、特征里**无货币对身份** → 新对不是"XGB 的 OOD"，而是"S/M 的 OOD"。
- 真正的风险是**扩池改变横截面上下文**，使**老 8 对的分数分布也偏移** → 必须用"固定 8 对子集"做等价性对账（§6）。
- `M` 内含 regime 乘子（震荡 ×0.7）→ 跨对比较宜用 `M_RAW`。

---

## 5. 修正后的分阶段路线（P0–P6）

> 每阶段：**产出物 / 验收 / 回滚**。全程一份主代码。

| 阶段 | 内容 | 产出物 | 验收 | 回滚 |
|---|---|---|---|---|
| **P0 基线锁定 + 观测接口** | 冻结 `988d199` 为金字基线；等 C1 连续 2–3 交易日画像；读分支判据（§7）。⚠️ 画像在 **post-T2**（cap=5）状态下采集，分支阈值按此口径解读 | 基线 tag + C1 `[S1]~[S3]` 报告 | `[S2]` 桶触顶占比、`[S1]` 拒因分布已出 | — |
| **P1 三集合拆分 + 登记表 + 强弱层 + 共享核**（**W6 最先**） | 做 §4 **⑥→①②⑦**（**W6 前置到第一项**：扩白名单即放开下单，故拆分必须最先）；`WHITELIST` 不动，新对进**评估**但不放行执行 | 28 对可打分；**`EXEC_PAIRS` / `EVAL_PAIRS` / `POSITION_PAIRS` 三集合分离** | 开关关时与基线无差异；**28 对 `gap != None` 且 NZD/CAD 强弱样本数 > 0**（幻零防护见 §4-②验收）；老 8 对候选不变（对账口径：**固定 8 对子集 × 相同行情窗口 × 相同配置 × 同一候选生成代码**，新宇宙结果裁剪到 8 对子集后比对，见 §6） | 关开关 |
| **（独立）W3 正确性修复** | §4③ **先行独立合入**（一行 + 测试，与校准 / 编排解耦；**不受 P0 阻塞**） | ③ 的单测 | ③ 不改变正常路径行为（仅按原始 `None` 门控，**非** `_xgb_missing`——后者 `XGB_MISSING_NEUTRAL` 关时恒假，会让缺模型 SELL 得 X=100） | ③ 独立 revert |
| **P2 候选源全扫描** | §4④：评估路径在 W6 已是全量，本阶段只加真实开关 `C2_EXEC_FULL_SCAN` 决定**执行路径**（默认关） | W4 开关 + L2 归因表 | 原先被 Top 3×3 排除的老对入选属**预期变化**，逐条归因；开关关 → 与基线无差异 | 关开关 |
| **P3 28 对离线回放** | **用同一份代码**离线回放 28 对：分数分布、coverage、`M_RAW`、`alignment`；**产出 28 对分数与 `gap_raw` 分布**（供 P3.5）。⚠️ **回放入口为独立任务**（现文档未指明；`analyze_exit_audit.py` 不输出 gap 分布，须先定义 28 对离线回放入口，见 §9） | OOD / 分布报告 + 影子 MC bundle | 新对分数分布合理、无 look-ahead | 删回放产物 |
| **P3.5 S 校准批次**（**P3 之后、P4 之前**） | §4⑤（S 除数 + `MIN_CONVICTION`/`ROTATION_DELTA`/`run.env MIN_GAP`）**同批**；先用 P3 的 28 对 `gap_raw` 分布定除数（勿用旧 15 对外推） | ⑤ 的校准报告 + 老 8 对分数分布对比 | ⑤ 后老 8 对**排名序**与**校准前同码回放基线**对账：若序变 → **停下诊断**，区分"意图内序变"与"校准 bug"；意图内序变须在校准报告逐条列理由后才可进入 **P4**，不得静默放行 | 同批回滚（保留 tag） |
| **P4 demo 运行** | 仅 demo：`C2_EXEC_EXTRA` = 新对（虚拟资金）；若上线含全扫描则开 `C2_EXEC_FULL_SCAN` | 多日 demo 前向对账 | `entry_supply_blocked`（28 对口径）与 P3 一致；无运行时边缘（缺元数据 / 限速 / 点差 / 耗时） | 清空开关 |
| **P5 live 一致性对账** | 与金字基线**只读并行**：候选表、排名序、桶计算、C1 指标（信号分自 **P3.5** 起已**有意**改变，不在等价判定内；W3 仅影响原 `X=0` 病态样本） | 一致性审计报告 | **在 8 对子集上：候选集、`-FINAL` 排名序、桶计算与 P3.5 后同码回放基线一致**（排名对账对象是**校准后**的同码回放，非冻结的 pre-P3.5 基线；与 **P3.5 校准报告**逐条对账）；分数绝对值偏移须与 **P3.5 校准报告**对账（预期内）；**不下任何新单** | 停并行 |
| **P6 灰度放行新对** | live canary：`C2_EXEC_EXTRA` 放少量新对，持续监控 | 灰度观察报告 | 判据 2 达门槛；**硬性回滚触发（数值在 canary 启动前锁定）**：① canary 新对回撤 > 基线同期回撤 ×1.5（分母 = **账户净值**，见 §8）**且** >3%，或 ② canary 新对连续 ≥10 笔胜率 < 40%，或 ③ **判据 4 瓶颈迁移**：`PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `CCY_DIR_CONFLICT` 三者任一**在拒因分布占比 ≥25% 且较 canary 启动前基线上升 ≥10 个百分点** → 任一触发即**清空 `C2_EXEC_EXTRA`**，已有新对仓仍受 `POSITION_PAIRS` 管理 | 清空开关（持仓仍受管理） |

**顺序要点（写死，勿再歧义）**：P1 的 **W6 / W1 / W2 / W7 是硬前置，必须最先**（**W6 三集合拆分列第一**）；**W3 独立先行合入**（不受 P0 阻塞，不含任何校准）；**P2 只做 W4**（执行路径全扫描，默认关）；**P3 用同一份代码离线回放 28 对并产出分数与 `gap_raw` 分布**；**P3.5 的 W5（S 除数 + 阈值族）必须等 P3 分布出来后再同批校准**，**不得**在样本不足时先拍参数；P3→P4→P5 是"激活闸门"递进，但**不是**"代码逐线重建"。编号 P2/P3/P3.5 以本文为准（对应 v2 实施文档 §4；原 P2.5 即 P3.5）。

---

## 6. 成功判据 & 对比口径（纠偏 E/F）

**核心纠偏：分母不一样，不能裸比占比。**
- 8→28 后候选集规模变了，`CCY_BUCKET 占比` 的**分母也变了**。裸比 79% a→b 无意义。
- **正确做法**：所有对比**固定 pair 子集**——在老 8 对子集上验证"行为等价 / 分数不漂移"；在**全 28 对**上度量"新增放行"的增量。

**成功判据（必须同时满足）**
1. **老 8 对等价性**：与基线在**老 8 对（白名单桶）子集**上**候选集、排名序、桶计算一致**。注意 **P3.5** 有意改变分数绝对值，"逐字段含分数一致"只在 P3.5 之前的对账（P1 验收）成立；P3.5 之后等价性判据降为上述三项，分数漂移对账 **P3.5** 校准报告。登记宇宙口径：`DEFAULT_PAIRS` 13 对、白名单桶 8 或 13 对（见 v2 §1）。
2. **方向分散度上升**：P6 灰度后**连续 ≥20 个交易日**，**新增放行**且 `FINAL ≥ 60`（沿用 C1 `SUPPLY_BLOCK_MIN_FINAL=60`）的单子中，**不增加 USD 多头、也不增加 JPY 多头**的占比 ≥30%（阈值在灰度开始前锁定，不得事后调整）。
   - **"新增放行"定义**：标的 ∈ `C2_EXEC_EXTRA`（canary 新对）、**实际成交**（有 `trade_id`）的单子；"获准未成交"**单独列出**、不计入分子分母。**唯一键** `(cycle_id, instrument, direction)`，同周期重复计 1。
   - **敞口口径**：BUY B/Q → B +1、Q −1；SELL → B −1、Q +1。现拥挤单 `EUR_USD`/`GBP_USD`/`AUD_JPY` SELL 即**做多 USD 和 JPY**（**勿**按 v1 的"非 USD/JPY 同向 SELL"口径，那会把最拥挤的单子全算作"分散"）。
   - ⚖️ **未决**：按此定义 `USD_JPY` 任一方向都计为拥挤；是否例外由 Owner 定。
   - ⚠️ **样本现实**：20 交易日窗口内需 canary 新对 **≥5 笔/日**（≈100 笔）才够判定；若仅 1 笔/日，凑满 100 笔需 **~100 交易日**。故须**尽早**评估 canary 对数能否支撑 5 笔/日（⚖️）；样本 < 100 条则延窗，不降阈值。
3. **桶触顶缓解**：`[S2] buckets_at_cap` 的 USD/JPY 触顶周期占比，相对 **post-T2 基线**（`MAX_PER_CURRENCY=5` 已于 2026-12-31 上线，见下方口径警告）下降。
4. **不触发瓶颈迁移**：监控 `PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `CCY_DIR_CONFLICT` 是否**升为新主力**（见 §7 分支③）。

> 判据 2 是关键：**扩池只增做多 USD 和 JPY（即做空 EUR/GBP/AUD）的腿 = 在同一宏观押注上加杠杆，不算成功。**

> **口径警告（post-T2）**：桶上限 `MAX_PER_CURRENCY` 已于 2026-12-31 由 3 → 5（T2，见桶灰度文档 §六）。C1 观察窗、分支①/②/③ 的判据与成功判据 3 的"下降"，全部以 **post-T2 基线**为对照；cap=3 时代的 79% / 96% SELL / 3→4 断崖等数字**不可**与 T2 后直接比较——否则桶闸放开本身会被误读为"瓶颈已解"，错误触发分支①暂缓 C2。

---

## 7. 与 C1 观测期的接口（决定 C2 立项形态）

C1 连续 2–3 交易日画像出来后，按分支落地方案（Owner 已定义）：

| 分支 | 观测判据 | 对 C2 的含义 |
|---|---|---|
| **① BUCKET 大幅下降** | **量化门槛（观察窗开始前锁定）**：`[S1]` CCY_BUCKET 占比 **< 40%** 且 `[S2]` USD/JPY `buckets_at_cap` 占比 **< 10%**，**连续 ≥3 个交易日**同时满足 | **暂缓 C2**；先并 B1 计数保险丝，转常态监控，精力投向 signal persistence / exit / regime |
| **② BUCKET 仍 ≥70%** | `[S1]` CCY_BUCKET 占比 **≥ 70%** 持续（窗口同上） | **先试阶梯 1（精细化币种配额）**，再视情立项 C2（本文档） |
| **③ PERSIST/DUP/DIR 上位** | `[S1]` CCY_BUCKET 占比 **< 70%**（含 40%–70% 未分类区间），且 `PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `CCY_DIR_CONFLICT` 拦截占比**升为拒因分布首位**（⚠️ 判定窗即**首个 post-T2 数据**，**无同口径历史基线可加**；以"升为拒因首位"为主判据，"+≥10 个百分点"待积累 ≥2 个 post-T2 窗后再启用） | 重新校准 `PERSIST_BARS_NOT_MET`、审视强/弱冲突、评估 scale-out |

**分支判定顺序（消解 40%–70% 未分类区间）**：按 ① → ③ → ② 顺序评估；①（<40% 且触顶 <10%）与 ②（≥70%）之外的中段区间，若 PERSIST/DUP/DIR 已上首位则归 ③，否则归 ② 处理（试阶梯 1）。**三分支**判定**优先级固定**，观察窗开始前锁定。

**观察窗口径（消解"锁定"与既有 C1 数据的关系，对应 v2 实施文档 §7）**：
- **启动判定只用新窗**：分支①/②/③ 的 2–3 交易日**全部落在 `MAX_PER_CURRENCY=5`（T2，2026-12-31）上线之后**的新观察窗内；cap=3 时代的既有 C1 画像**仅作历史参考，不计入达标判定**（否则会把"闸门放开本身"误读为瓶颈下降）。
- **锁定的是判据、不是样本**：观察窗开始前锁定的是**阈值与优先级**（上表数值、①→③→② 顺序）；窗口内不得改阈值。
- **§7 与判据 3 同源**：判据 3 的"相对 post-T2 基线下降"与本节窗口**同一基线口径**。若新窗样本不足 3 个交易日，**延长窗口**而非回退用旧数据。

**接口**：C1 的 `[S1]~[S3]`（`utils/analyze_exit_audit.py`，已入每日审计）就是分支判读的现成读点，无需新工具。

---

## 8. 风险清单

| 风险 | 说明 | 缓解 |
|---|---|---|
| **同向集中** | 被放行供给 96% 为**做多 USD 和 JPY**（即做空 EUR/GBP/AUD）；扩池若不引反向腿，只是加杠杆 | 成功判据 2（方向分散度）硬性要求 |
| **外部聚合仓冲突** | 同账户另一台 `GEMINIAIBOT` 持有反向仓 → `DUP_OWNED`(66 全在 PF-A) / `CCY_DIR_CONFLICT` | 扩宇宙**解决不了**；需"外部仓 vs 自有仓"持续分离 |
| **数据可得性** | ~~`mc_data.yml` 缺 `CHFJPY`~~ **已解决**（commit `151261f` 已补齐，现 28 对全量；MC bundle 亦含 28 对）。真实剩余缺口：**NZD/CAD 无 S 分量历史样本**（6 币强弱引擎从未产出），S 重定标的分位数校准只能先基于 15 对旧样本 + 新对结构推断 | P3 影子期先收集新对 S 分布再定除数；勿用旧 15 对分布直接外推 |
| **分数分布偏移** | 扩池改变横截面上下文 → 老 8 对分数也变 | P5 用 8 对子集做候选集/排名序/桶计算等价性对账（分数绝对值漂移属预期，对账 **P3.5** 校准报告，见 §6 判据 1） |
| **流动性/点差** | 低流动性交叉盘点差/滑点更大 | P4 运行时审计新对点差/滑点 |
| **两份 28 对定义漂移** | `global_portfolio_router.py` 的 `UNIVERSE`(28) 是**孤儿未接线**；移植方案是另一条路 | 单一事实来源：要么接线复用，要么收敛删除；**禁止第三份** |
| **共享核分叉** | 强弱层若各写一份会再次漂移 | 走 `currency_strength` 共享核（§4⑦） |
| **纪律风险** | 无 `shadow` 开关的前提下，误把"三线"当"三条代码" | 本文 §2 为最高约束 |

### 8.1 P6 回滚触发（数值在 canary 启动前锁定）⚖️

任一触发即清空 `C2_EXEC_EXTRA`；老 8 对继续；记录并复盘。清空开关只停新开仓，已有新对仓位按原 SL/TP 与 exit 逻辑处理（是否强平由 Owner 定）。

1. **回撤**：`DD = 累计已实现 P&L 的峰谷差 / canary 启动时账户净值`（canary 与老 8 对同法、同期计算）。触发条件 `DD_canary > 1.5 × DD_baseline` **且** `DD_canary > 3%`。
   - ⚖️ 分母改用账户净值后，3% 是相对净值口径，小手数下可能过宽，须按实际手数重定。
2. **胜率**：canary 新对**最近 ≥10 笔已平仓**胜率 < 40%（不足 10 笔不计，避免小样本误判）。
3. **瓶颈迁移**：`PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `CCY_DIR_CONFLICT` 任一占拒因 **≥25%** **且**较 canary 启动前上升 **≥10 个百分点**（此处基线 = canary 启动前快照，可得，与 §7 分支③不同）。

---

## 9. 首选立即任务（新 session 起点）

> 用户已在新分支 `feat/c2-28pairs`；`docs/C2/` 已建。

0. **实施细节以 [C2_DEVELOPMENT_SPEC_v2_20261231.md](./C2_DEVELOPMENT_SPEC_v2_20261231.md) 为准**（本文与其冲突处，以 v2 为准）。若只看到本文，**须同时读 v2**——若干保护只在 v2：`C2_EVAL_ENABLED`/`C2_CCY8_ENABLED` 开关、仲裁前剔除不可执行候选、P5 隔离（独立检出目录 + 状态副本 + `--dry-run`）。
1. **时序（先看日期）**：T2（cap=5）于 2026-12-31 落地，**post-T2 数据尚不够 2–3 交易日**（预计 1/4–1/6 才有）。**W3 不受此阻塞，可现在先做**（独立先行任务，见 §5）。
2. **数据够了再定分支**：读 `[S1]/[S2]` 落 §7 分支——
   - **分支①** → **C2 暂缓**，转常态化监控；
   - **分支②** → **先试阶梯 1（精细化配额）**，再视情立项 C2；
   - **分支③** → **重新校准持久性 / 冲突**（**≠ 直接立项 C2**）。
   （⚠️ 三分支中**只有 ② 直接导向 C2**；③ 不等于"做 C2"。）
3. **若确定做 C2**：从 **P1 的 ⑥ W6 三集合拆分开始**（**不是**先改登记表）——`WHITELIST`/`DEFAULT_PAIRS`/`ALL_PAIRS`/`ALLOWED_PAIRS` 不动；再 ①（新增 `EVAL_UNIVERSE` + 映射表，**不扩 `WHITELIST`/`ALL_PAIRS`**）→ ②（NZD/CAD 强弱，路径 A）→ ⑦。**不先拆三集合就动登记表 = 新对直接进 live。**
4. **独立任务**：① **P3 离线回放入口**（现无入口，须先定义，见 §5 P3）；② `score_parts` 增加 `gap_raw`（随 W6 提交）。
5. **每一步独立 feature flag + 独立可回滚**；老 8 对基线**始终可比**。
6. 每阶段产出**书面审计**（沿用本项目 `docs/` 命名 `TOPIC_YYYYMMDD.md` 风格）。

---

## 10. 归档引用（一览）

| 文档 | 用途 |
|---|---|
| [C2_DEVELOPMENT_SPEC_v2_20261231.md](./C2_DEVELOPMENT_SPEC_v2_20261231.md) | **首要实施文档（取代 v1）**：W1–W7 工作分解、开关表、阶段编排、三线边界与 P5 隔离、合入清单。**与本文冲突处以它为准** |
| [28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md](../entry_arbitration/28PAIR_COMPOSITE_SCORING_AUDIT_20261230.md) | **C2 工程真相**：13/28 无法打分、S 顶格、X 回退、候选源截断、§9.4 落地顺序 |
| [STRENGTH28_PORTING_PLAN_20261230.md](../STRENGTH28_PORTING_PLAN_20261230.md) | 强弱层移植（路径 A 观察层 / 路径 B 执行层） |
| [STRENGTH28_SHARED_CORE_PLAN_20261230.md](../STRENGTH28_SHARED_CORE_PLAN_20261230.md) | `currency_strength` 共享核（防两份实现漂移） |
| [ENTRY_SUPPLY_ATTRIBUTION_20261231.md](../entry_arbitration/ENTRY_SUPPLY_ATTRIBUTION_20261231.md) | 供给侧归因：主瓶颈=CCY_BUCKET、方向单一 |
| [BUCKET_GRAY_SHADOW_T1_T2_20261231.md](../entry_arbitration/BUCKET_GRAY_SHADOW_T1_T2_20261231.md) | 桶灰度影子回放：3→4 断崖、4→5 白给、96% SELL |
| [C1_ENTRY_SUPPLY_BLOCKED_20261231.md](../entry_arbitration/C1_ENTRY_SUPPLY_BLOCKED_20261231.md) | C1 指标 schema + 三线落地 + 首批数据 |

---

## 11. 只读声明

- 本文为**开发计划产出**：未修改 `fx_trade_bot_v685.py`、`config*`、`run.env`、`forex_pairs.json`、`mc_data.yml`、cron 或任何参数。
- 代码锚点（已核验，行号以当前工作树为准）：[fx_trade_bot_v685.py L1894/L1908/L1931/L2274/L2423/L2530/L2554](../../fx_trade_bot_v685.py)、[utils/strategy_config.py L10/L13](../../utils/strategy_config.py)、[global_portfolio_router.py L68/L78](../../global_portfolio_router.py)、[forex_pairs.json](../../forex_pairs.json)。
