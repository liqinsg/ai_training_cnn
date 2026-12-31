# 🚀 C2 (feat/c2‑28pairs) STEP‑BY‑STEP DEVELOPMENT PROMPT
> Branch: `feat/c2‑28pairs`
> Core principle: **ONE main codebase, THREE equal perspectives: SHADOW (offline replay & analysis) → DEMO (real‑time run‑time behaviour) → LIVE (consistency & real‑market体感). No separate bypass branch.**
> Current baseline: C1 is fully committed and still actively collecting real blocking observations. C2 development does NOT touch production live trading until all gates are passed.

```
# C2 DEVELOPMENT ROADMAP — feat/c2‑28pairs
# Objective: Expand trading universe from 8 → 28 currency pairs to de‑concentrate USD/JPY CCY_BUCKET bottleneck

## PHASE 0 — PRE‑FLIGHT (SAFETY & BASELINE LOCK)
1. Lock the current main branch (C1 committed) as the immutable golden baseline for comparison.
2. Verify and document the current C1 real blocking ratios over at least 2–3 full trading days. This is our before‑C2 benchmark.
3. Confirm: NO live order execution is modified at this stage. All new code must be fully feature‑flagged.
4. Maintain the existing three‑line discipline:
   - SHADOW = offline replay, backtest, Monte‑Carlo, signal audit
   - DEMO = real‑time broker API, virtual funds, runtime behaviour validation
   - LIVE = only used for consistency cross‑checking, NO new C2 trades until full gate sign‑off

## PHASE 1 — DATA PIPELINE & UNIVERSE DEFINITION (SHADOW ONLY)
1. Define the complete 28‑pair universe list explicitly inside forex_pairs.json.
2. Backfill historical OHLC / tick / feature data for all new pairs (NZD, CAD, full AUD, GBP, EUR cross pairs).
3. Run feature engineering (FCV2 33 features) across the expanded universe.
4. Critical audit: check for missing bars, timezone alignment, and look‑ahead bias on newly added instruments.
5. Deliverable: a complete, cleaned expanded dataset ready for model evaluation.

## PHASE 2 — FCV2 MODEL OUT‑OF‑DISTRIBUTION (OOD) EVALUATION
> The original FCV2 model was trained only on the old 8 pairs. The new pairs are OOD.
1. Run the existing FCV2 CNN directly on the new pairs in SHADOW replay mode only.
2. Measure:
   - Signal distribution differences
   - Score drift
   - Win rate, profit factor, max drawdown for new pairs
3. Decision gate:
   - If OOD performance is acceptable → proceed with incremental fine‑tuning
   - If OOD performance is poor → design targeted retraining / feature supplementation before moving forward
4. Deliverable: OOD evaluation report + optionally a retrained / fine‑tuned FCV2‑28pairs model bundle.

## PHASE 3 — MONTE CARLO & BACKTEST BUNDLE (SHADOW ONLY)
1. Run full backtest across the full 28‑pair universe.
2. Run regime‑aware Monte‑Carlo resampling on the expanded trade population.
3. Compute the new expected CCY_BUCKET blocking ratio — this is the core metric we are trying to improve.
4. Compare against our Phase‑0 C1 baseline blocking percentage.
5. Deliverable: complete C2 backtest / Monte‑Carlo report showing whether the USD/JPY concentration bottleneck is genuinely relieved.

## PHASE 4 — RUNTIME INTEGRATION & DEMO VALIDATION
1. Merge the expanded universe, new data loader, and (if applicable) retrained model into the main bot code behind a strict feature flag.
2. Run on DEMO account only: real‑time market feed, broker API, virtual money.
3. Audit every cycle:
   - entry_supply_blocked C1 metric (now for full 28 pairs)
   - signal generation parity vs shadow replay
   - order construction, position accounting, bucket calculation
4. Watch carefully for runtime edge cases: missing instrument metadata, API rate limits, new spread / slippage behaviour on less liquid crosses.
5. Deliverable: multi‑week DEMO forward test parity report.

## PHASE 5 — LIVE CONSISTENCY CROSS‑CHECK (NO NEW TRADES YET)
1. Run the C2 expanded bot in passive read‑only mode side‑by‑side against the golden baseline live bot.
2. Compare signal scores, candidate lists, bucket blocking calculations, and entry_supply_blocked metrics.
3. Confirm that on the original 8 pairs, the behaviour is identical to the golden baseline.
4. This is purely a consistency audit. C2 must NOT generate or send any new live orders at this stage.

## PHASE 6 — GRADUAL LIVE ROLLOUT (FINAL GATE)
Only after all previous phases fully pass review:
1. Phased activation: initially enable only a small subset of the new pairs.
2. Continue strict parallel monitoring of C1 entry_supply_blocked, P&L, drawdown, win rate.
3. Full 28‑pair live deployment only after sustained stable observation.

## NON‑NEGOTIABLE RULES
✅ SHADOW first, then DEMO, then very gradual LIVE
✅ Every step must produce a written audit report
✅ The original 8‑pair golden baseline must always remain available for direct comparison
❌ NEVER directly push untrained / unvalidated new pairs into live execution
❌ Do not skip Monte‑Carlo / OOD evaluation
```

# 🎯 First immediate task for `feat/c2‑28pairs`
> **Start with Phase 1**: write out the complete 28‑pair universe definition and begin auditing / backfilling the missing historical data for NZD / CAD and all the new cross pairs, while continuing to collect the real C1 blocking baseline from main.

---

<!-- ================= REVIEW & COMMENT (append) ================= -->

## 📝 Review & Comment（评审意见 · 2026-12-31 · ai_training_cnn 侧）

> **结论：骨架采用，内容重写。** 本方案的分阶段 gate、每步留书面审计、老 8 对基线常驻可比、feature flag + 灰度，**保留**；以下为**缺陷/缺口**，逐条列出。
> 落地顺序、修正路线与代码锚点见同目录 [C2_DEVELOPMENT_PLAN_20261231.md](./C2_DEVELOPMENT_PLAN_20261231.md)。

### A. 口径缺陷（第一原则）— "SHADOW ONLY" 用错
- Phase 1/2/3 标题均标 `(SHADOW ONLY)`，NON‑NEGOTIABLE 又写 `SHADOW first, then DEMO, then LIVE` —— 这是 **shadow-only 思路**，把"激活闸门"误写成"代码藏进影子"。
- 正确定义：**一份主代码、三线同台**。`shadow`=离线分析、`demo`=运行体感、`live`=一致性与体感（真金白银的体感）。**闸门管的是"激活范围"，不是"代码住在哪"**：C2 可以"demo 先生效、live 暂不放行新对"，但那份代码**就是 live 将来要跑的那一份**，只差一个开关/白名单，**不是另写一份影子原型**。
- 自相矛盾点：开头 `Core principle` 一句其实**已写对**（`ONE main codebase, THREE equal perspectives`），但 Phase 标题与 NON‑NEGOTIABLE 与之冲突。

### B. 硬前置缺失（照 Phase 1 直接做会踩空）
- **B1 配对登记表未扩**：Phase 1 只说"把 28 对写进 `forex_pairs.json`" —— **不够**。还须扩 `ALL_PAIRS` + `YAHOO_TO_OANDA`，否则含 NZD/CAD 的符号在 [fx_trade_bot_v685.py L1931](../../fx_trade_bot_v685.py#L1931) `_known = set(YAHOO_TO_OANDA.keys())` 之后被**静默丢弃**。
- **B2 "13/28 对无法打分"（阻断级）**：强弱引擎 `CURRENCIES` 只有 6 币、**缺 NZD/CAD**（[utils/strategy_config.py L10](../../utils/strategy_config.py#L10)），任何含 NZD/CAD 的对 `gap=None` → **进不了 `calc_weighted_score`**。本方案**完全未提**，却把 Phase 1/2 建立在"28 对都能评估"之上。
- **B3 候选源被截断**：`build_top_pairs`（[L2274](../../fx_trade_bot_v685.py#L2274)）只产"最强 3 币 × 最弱 3 币"（≤18 对），**永远给不出全 28**；"评估宇宙=28"必须**改候选源**。本方案未提。
- **B4 `X==0.0` 回退是正确性 bug**：[L2554-L2555](../../fx_trade_bot_v685.py#L2554-L2555) `if X == 0.0 or _xgb_missing:` —— 真实空头概率**恰为 0.0** 时被误判"模型缺失" → 错误回退。应仅按 `_xgb_missing` 门控（一行 + 测试）。本方案未提。

### C. 目标 / 机制缺陷
- **C1 对比口径错（分母漂移）**：Phase 3 步 3–4"算新 `CCY_BUCKET` 占比、与 Phase‑0 基线比" —— 8→28 后**候选集分母变了**，裸比占比**无意义**。须**固定 pair 子集**做前/后对比。
- **C2 "扩池 ⇒ 去集中"无机制**：影子回放已证桶上限 3→5 的收益**近乎一次性用完**（3→4 释放 ~99%），因为被放行的供给 **96% 是同向 SELL**。扩池若只增加同向 USD/JPY 腿，**不解决问题、只是在同一宏观押注上加杠杆**。必须把"**方向分散度上升**"设为成功判据，而非开仓数量。
- **C3 S 顶格饱和未处理**：S 除数 3.5 过小（[L2530](../../fx_trade_bot_v685.py#L2530)）→ 38%+ 样本 S=100，"强候选之间失去分辨率"；须与 `MIN_CONVICTION` / `ROTATION_DELTA` 等**同批**重定标。

### D. 语义 / 工程缺口
- **D1 OOD 泛化**：XGB 是**单一全局模型、特征无 pair 身份** → 新对**不是**"XGB 的 OOD"，真正的 OOD 在 **S（强弱）/ M（MC）**；且扩池会改变**横截面上下文**，令**老 8 对分数也漂移**，须做 8 对子集的等价性对账。
- **D2 "评估宇宙 vs 执行权限"未拆分**：白名单应从"谁能被打分"降格为"本轮允许下单的执行闸"（评分资格 ≠ 下单资格）。
- **D3 未接既有"共享核"**：强弱层应落在 `currency_strength` 共享核，**不要新增第三份实现**，否则与 `global_portfolio_router.py`（28 对定义孤儿、未接线）、`gemini_ai` 再次分叉。
- **D4 外部聚合仓冲突未纳入**：同账户另一台 `GEMINIAIBOT` 的反向仓造成 `DUP_OWNED` / `CCY_DIR_CONFLICT`（C1 窗口内 `DUP_OWNED=66` 全在 PF-A）。**扩宇宙解决不了它**，须单独处理"外部仓 vs 自有仓"分离。
- **D5 瓶颈迁移未预期**：放开桶后，主瓶颈可能**转移**到 `PERSIST_BARS_NOT_MET` / `DUP_OWNED` / `CCY_DIR_CONFLICT`（观测分支③）——须纳入监控。

### 总评
| 维度 | 判定 |
|---|---|
| 分阶段 gate 骨架 | ✅ 采用 |
| 每步留审计 / 老 8 对基线常驻 / 灰度 | ✅ 采用 |
| "SHADOW ONLY" 口径 | ❌ 改为"一份主代码·三线同台"（A） |
| Phase 1 起手内容 | ❌ 缺 4 项硬前置（B） |
| 成功判据 / 机制 | ❌ 需重定义（C） |
| 语义 / 工程接续 | ❌ 需补齐（D） |

> 修正后的完整路线见 [C2_DEVELOPMENT_PLAN_20261231.md](./C2_DEVELOPMENT_PLAN_20261231.md)（§2 纪律 / §4 硬前置 / §5 P0–P6 / §6 成功判据）。
