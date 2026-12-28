# Multi Pair Entry Selection: Code Review

Review date: 2026-12-28  
Scope: `fx_trade_bot.py`, `strategy_decision.py`, and scheduled-run configuration  
Conclusion: **The system already scans multiple pairs in one run, scores candidates, and ranks them before order submission. However, it does not yet implement a unified evaluation of the full candidate universe that accounts for portfolio exposure and strictly selects only the best pair.** The main gaps are early candidate-pool pruning by the strength matrix, a ranking score that omits some market and risk quality measures, conflict rules that do not retain the best compatible candidate, and a per-run entry cap that is not enforced through the computed rank limit.

## Findings

### P1 — Order execution does not apply `_rank_limit`

Location: around `fx_trade_bot.py:2838-2842` and `fx_trade_bot.py:2850`

The code computes:

```python
_rank_limit = min(MAX_OPEN - open_pos_count, _cap, len(all_candidates))
```

This appears intended to limit candidates to the remaining capacity. However, the order loop later iterates over the full `all_candidates` list. It does not slice the list to `_rank_limit` or stop after that many candidates. The loop only checks `MAX_OPEN` and `MAX_ENTRIES`.

The current `config_profile.json` sets `MAX_ENTRIES_THIS_RUN` to 3, so the bot may open up to three trades in one run instead of following the example's single-winner policy. `MAX_OPEN` still prevents exceeding the total position limit, but `_rank_limit` currently affects logging only; it does not constrain execution.

**Recommendation:** After ranking, iterate over only the first `_rank_limit` eligible candidates. Decide explicitly whether a lower-ranked candidate can fill the slot if a higher-ranked order fails. For winner-takes-all mode, set the per-run cap to 1 and enforce that cap in the actual order path.

### P1 — The candidate pool is pruned by currency strength before full signal scoring

Location: `build_top_pairs()` call around `fx_trade_bot.py:1897-1914`; function definition around `fx_trade_bot.py:1391-1511`

When `USE_TOP_PAIRS_ONLY` is enabled, the bot first combines the strongest and weakest currencies into a pair list, then fetches data and generates signals. A pair outside those Top-N combinations cannot compete in the later ranking. If the Top-N builder returns no pairs, the code falls back to scanning the full list.

As a result, the final ranking is over a preselected subset, not necessarily the entire market universe. Strength gap also appears in both the early selection and the later score, which can overweight it.

**Recommendation:** If full-universe competition is the goal, generate signals for every allowed, data-valid, non-cooldown pair first, then score and arbitrate them together. If Top-N is retained to reduce computation, describe it in logs and documentation as candidate-pool prefiltering rather than full-market selection.

### P1 — Currency conflicts clear the entire group instead of keeping the highest-scoring candidate

Location: around `fx_trade_bot.py:2800-2835`

Conflict detection groups candidates by quote currency. If a quote group contains both BUY and SELL directions, every candidate in that group is added to `conflict_idx` and removed. For example, when a USD-quote group has mixed directions, both strong and weak candidates are discarded. This does not implement “keep the highest-scoring candidate among overlapping currency exposures.” It also does not account for shared base currencies or the fact that every pair creates exposure to both currencies.

BUY and SELL describe the direction of the pair's base currency. Treating “same quote currency and opposite pair direction” as a conflict is not equivalent to calculating each currency's net long or short exposure. Candidate exposure should be represented explicitly for both base and quote currencies.

**Recommendation:** Build a compatibility arbiter around currency exposures. Apply the strategy's stated rules for concentration and offsetting positions, retain the highest-scoring compatible candidate, and then apply the per-run Top-K and total position limits. Do not automatically discard every candidate in a mixed-direction group.

### P2 — The existing score is not the proposed three-part unified quality score

Location: `fx_trade_bot.py:1519-1663`, `fx_trade_bot.py:2598-2616`, and the `all_candidates.append(...)` call

The existing `calc_weighted_score()` combines strength gap, RSI, ADX, XGB, Monte Carlo, and optionally trend alignment into `FINAL`. The candidate list is later sorted by this score. This is an existing basis for cross-pair selection, so it would be inaccurate to say that the code has no cross-pair comparison at all.

However, candidates enter the list only after passing several earlier gates. `FINAL` does not directly include stop distance, available take-profit space, spread cost, cost-adjusted reward-to-risk, or distance to structural levels. SL/TP and position size are calculated and attached after the candidate passes; they do not affect ranking. Directional alignment is represented indirectly through strength direction, consensus, and gates, rather than as an explicit and auditable currency-strength alignment component.

**Recommendation:** Keep the existing score as the signal-quality foundation, then add explicitly normalized components for directional alignment, structural space/volatility fit, and post-cost reward-to-risk. Bound each component and log a score breakdown. Avoid copying `0.3 * alignment` directly because the scale of the current strength values may not match the model-probability score.

### P2 — Existing positions are not included in currency-exposure arbitration

Location: `fx_trade_bot.py:2262-2330`, `fx_trade_bot.py:2460-2498`, and the section after `fx_trade_bot.py:2838`

The bot reads owned positions and enforces the total `MAX_OPEN` count. But the final currency-conflict check considers only this run's `all_candidates`; it does not include the base/quote net exposure of current positions. A new candidate can therefore add substantial overlapping USD or JPY exposure while total position capacity remains available.

**Recommendation:** Convert current positions to the same currency-exposure representation as candidates. Evaluate incremental concentration and risk against explicit limits for direction, exposure size, and correlation instead of relying only on the number of open pairs.

### P2 — `strategy_decision.py` selector is not the live order arbiter

Location: `strategy_decision.py:289-307`

`StrategyEngine.select_signals()` sorts by `conviction_score` and counts USD/JPY groups. The live path found in `fx_trade_bot.py` uses `calc_weighted_score()` to build `all_candidates`, then ranks and submits orders in that file. Modifying only `StrategyEngine.select_signals()` would not, by itself, change the live entry-selection path.

The selector also increments group counters before checking `max_total_trades`. This can consume a group slot for a signal that is not added to `winners`. It may not cause extra orders, but the boundary behavior is unclear. The selector also limits counts for selected groups rather than optimizing shared-currency exposure generally.

**Recommendation:** Put the unified arbiter between the creation of `all_candidates` and the call to `open_oanda_order()` in `fx_trade_bot.py`, or explicitly route the live path through one shared selector. Cover the actual live call path with deterministic tests.

### P3 — Pair signals are generated in one scan cycle, not by independent pair timers

Location: `main()` from `fx_trade_bot.py:1678`; scan loops around `fx_trade_bot.py:1897-1919` and `fx_trade_bot.py:2481`; historical schedule examples in `crontab.txt:14-15`

Each `main()` run builds a pair list, fetches data pair by pair, generates candidates pair by pair, then performs arbitration and order submission after the candidate loop. The repository's historical `crontab.txt` example starts the script every 15 minutes and offsets profile runs by several minutes. This indicates a scheduled full-scan cycle, not an independent timer for each pair.

“Same decision cycle” does not mean “exactly the same market timestamp.” Data and live quotes are read sequentially, while the market continues to move. If a synchronized snapshot is required, include quote timestamps in each candidate and enforce a maximum allowed time difference.

## Specific corrections to the proposed algorithm example

1. `alignment < 0: continue` is appropriate as a hard veto only when strength values are reliable, consistently scaled, and have clear missing-data semantics. Otherwise, use a bounded penalty and record the reason.
2. `currency_strength.get(..., 0.0)` treats missing data as neutral and can hide a data-quality failure. Validate that both currency values exist and are fresh; reject the candidate or use an explicit fallback policy when they are missing.
3. Adding `raw_score + 0.3 * alignment` directly may let one component dominate because of scale differences. Normalize or bound components before applying weights and thresholds.
4. `"JPY" in pair` and `side == "SHORT"` do not describe exposure for every shared currency and do not say whether JPY is the base or quote currency. Parse base and quote explicitly and calculate signed exposure to both.
5. Hedging conflicts, same-direction concentration, and correlation are different concerns. Define whether the goal is to avoid offsetting directions, repeated currency risk, or correlated-pair concentration before encoding the rule.
6. `open_positions` should include positions opened successfully earlier in the current run; otherwise a multi-entry Top-K pass can add repeated exposure to the same currency.

## Recommended decision flow

```text
Unified pair universe for this run
  → data freshness, whitelist, cooldown, and existing-pair checks
  → generate direction and raw features for every evaluable pair
  → apply hard risk and non-tradable-condition filters
  → calculate a unified-scale score with component breakdown
  → arbitrate candidate currency exposure against existing positions
  → rank candidates and apply an explicit Top-K (K=1 during micro-size testing)
  → submit orders; after each successful order, update portfolio exposure and remaining capacity
```

Minimum audit fields: `pair`, direction, raw and normalized component values, final score, filter/conflict reason, market-data timestamp, existing-position exposure, post-arbitration rank, selection status, and order result.

## Acceptance criteria

- Every intended pair in a run is evaluated in the same candidate window. If Top-N prefiltering is used, the candidate-pool scope is explicitly logged.
- Ranking happens after hard order-eligibility checks, and each final score can be reproduced and explained.
- Shared-currency risk is calculated from signed base/quote exposure and includes existing positions and orders already opened successfully in the current run.
- With K=1, at most one new position can be opened. With K>1, portfolio exposure is updated after every successful order before the next candidate is considered.
- Arbitration logs explain why each candidate was not selected: lower score, exposure conflict, position limit, or order failure.
- Deterministic cases cover repeated same-direction currency exposure, opposite-direction signals, shared base, shared quote, conflict with an existing position, missing strength values, failure of the top-ranked order, and K=1.

## Summary

The program already has the outline of “scan multiple pairs → score → rank → submit orders.” The more accurate diagnosis is that it does not yet implement a final decision layer with the **full candidate universe, a common scoring scale, portfolio-exposure awareness, and a strict Top-1 limit**. The highest-priority fixes are to make `_rank_limit` constrain the order loop and to replace the rule that clears an entire conflict group. Next, address candidate-pool bias from strength prefiltering and add space/risk-fit terms to the ranking score.
