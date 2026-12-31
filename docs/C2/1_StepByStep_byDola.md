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
