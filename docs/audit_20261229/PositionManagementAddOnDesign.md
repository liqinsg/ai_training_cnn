# Position Management and Add-On Design

**Status:** Draft for review  
**Purpose:** Replace trade-count-based add-on decisions with portfolio-aware risk decisions.  
**Scope:** Design only. This document does not authorize implementation or live trading changes.

## 1. Executive summary

The current `MAX_PER_CURRENCY` rule limits how many open positions mention a currency. It is a simple concentration guard, but it treats a tiny order and a large order alike, and it does not distinguish same-direction additions from opposing exposure.

This design introduces a position-management layer between signal approval and order submission. It groups positions into campaigns, measures risk at pair and portfolio levels, sizes any proposed addition from a risk budget, and returns one of four actions: `OPEN`, `ADD`, `HOLD`, or `REJECT`.

The key principle is:

> A candidate may add to an existing position only when the resulting portfolio remains within explicit risk and exposure budgets.

Signal score remains an input to candidate quality. It is not a substitute for sizing or risk checks.

## 2. Goals and non-goals

### Goals

- Permit controlled same-direction additions when they fit the risk budget.
- Evaluate the proposed post-trade portfolio, not just the current number of tickets.
- Account for stop distance, order size, pair-level risk, currency exposure, and total account risk.
- Prevent repeated signals from adding the same exposure every run.
- Keep a simple hard safety cap as a backstop.
- Make decisions explainable and auditable in logs.

### Non-goals

- Prove that a higher-scoring signal is profitable.
- Automatically loosen all portfolio limits.
- Treat an opposite-direction candidate as an ordinary add-on.
- Replace broker-side margin controls or stop-loss execution safeguards.
- Make live parameter changes as part of this design document.

## 3. Terms and grouping

### 3.1 Position

A broker-level trade or position record, including instrument, direction, units, entry price, stop price, and broker identifiers.

### 3.2 Pair position

The aggregate exposure for one instrument, such as `EUR_USD`. If the broker stores multiple tickets, aggregate their units and risk for decision-making while retaining individual records for reconciliation.

### 3.3 Campaign

A strategy-managed position group identified by:

- account and strategy/profile
- instrument
- direction
- campaign identifier or initial-entry timestamp

A same-direction candidate may be considered an add-on to a campaign. An opposite-direction candidate must go through a separate close/reverse decision.

### 3.4 Risk at stop

The estimated account-currency loss from the **current mark** to the effective stop, after applying conservative conversion and exit-cost assumptions. This measures open profit that could be given back as well as remaining loss. Also report entry-to-stop loss separately for diagnostics. For a group, sum member-position values using current effective stops.

### 3.5 Currency exposure

The signed exposure to each currency implied by open positions, converted to a consistent account-currency measure where possible. This is distinct from the number of tickets involving that currency.

## 4. Decision categories

The position manager returns an action and a structured reason.

| Action | Meaning |
|---|---|
| `OPEN` | No same-direction campaign exists; create a new position within risk limits. |
| `ADD` | Add to an existing same-direction campaign, within add-on and portfolio limits. |
| `HOLD` | Keep the existing position; the new candidate does not justify a change. No order is sent. |
| `REJECT` | Candidate cannot be opened or added because a rule or data requirement failed. |
| `CLOSE_OR_REVERSE` | Opposite-direction signal; evaluate through the dedicated exit/reversal path. |

The manager should not silently convert a failed `ADD` into `OPEN` if a same-pair position already exists. It should return a clear reason such as `PAIR_CAMPAIGN_EXISTS` or `ADD_RISK_BUDGET_EXCEEDED`.

## 5. Inputs required

### 5.1 Candidate data

- account, profile, strategy, instrument, direction
- signal score and required signal-quality fields
- current bid/ask and quote timestamp
- proposed entry type and execution constraints
- proposed stop and stop distance
- candidate generation/run identifier

### 5.2 Current portfolio data

For each owned and relevant external position:

- instrument and direction
- units/lots, entry price, stop price, and effective stop status
- account and ownership/source classification
- realized/unrealized P&L if available
- broker trade or position identifier
- last successful reconciliation timestamp

### 5.3 Account and policy data

- equity or balance used for risk sizing
- account currency and conversion rates
- total open-risk budget
- per-campaign risk budget
- per-currency signed and gross directional stop-risk budgets
- absolute unit, notional, and margin caps that do not shrink when stops move to breakeven
- drawdown and daily-loss halt state
- maximum campaign additions and spacing rules
- hard maximum open positions as a backstop
- policy version and configuration source

If required portfolio or conversion data is stale or missing, fail closed for **new risk**. Do not let a stale conversion rate block risk-reducing closes or reductions; these use a separate exit path with the minimum data needed to safely submit the reduction.

## 6. Risk measures

### 6.1 Position risk

For a candidate size, estimate loss from the current mark to stop in account currency. Also report loss from entry to stop separately. The implementation must specify how it handles quote-to-account conversion, spread, commissions, slippage allowance, and stop gaps. Use conservative rates and costs consistently. A stop is not a guaranteed maximum loss because gaps and execution failures can exceed it.

### 6.2 Pair campaign risk

Compute the current campaign’s aggregate risk at its effective stops. Then compute the projected risk after the candidate addition. The candidate passes only if projected campaign risk is within its configured budget.

### 6.3 Total portfolio open risk

Compute total projected open risk after the candidate. Do not use the sum of nominal lots as a replacement for stop-risk; two equal lot sizes can have very different stop distances and pip values.

### 6.4 Currency exposure

Compute projected signed exposure by currency after the candidate. Apply limits to exposure, not merely to the count of positions. A count-based `MAX_PER_CURRENCY` may remain as an emergency cap, but it should be secondary.

### 6.5 Concentration and correlation

Currency exposure is a practical first approximation, not a complete correlation model. Pair-level and currency-level budgets should be visible separately. More advanced correlation controls can be considered only after the baseline calculations are validated.

### 6.6 Stop-independent caps and account halts

Stop-risk budgets can fall when a stop is moved to entry, but this does not make the position risk-free: gaps, rejected stop changes, and execution failure remain possible. Apply absolute caps on units, notional, and margin that do not depend on stop distance. Also apply account drawdown and daily-loss halts so repeated realized losses can stop new risk even when all prior positions are closed.

Candidate sizing must enforce a minimum stop distance derived from reviewed spread/volatility rules and a maximum unit count. This prevents an unusually tight stop from producing an oversized order under inverse-distance sizing. Exact thresholds require calibration and must be explicit configuration, not hidden constants.

### 6.7 Candidate size calculation

For a candidate with one stop, a proposed starting formula is:

```text
units = floor_to_step(B / (d * q + c))
```

- `B`: the smallest remaining campaign, total-portfolio, and applicable currency risk budget.
- `d`: price distance from expected fill to stop, floored at the configured minimum stop distance.
- `q`: conservative quote-to-account-currency conversion rate.
- `c`: per-unit allowance for slippage and commission in account currency.

Then reduce units if required by the absolute unit, notional, or margin cap. Currency-risk budgets need a per-unit contribution calculation for each affected currency, so the final size is the smallest size allowed by any applicable budget. Floor to the broker unit step; never round up past a budget. Reject if the result is below the broker minimum. Implementation review must verify the formula against actual broker instrument conventions, conversion direction, and cost units.

## 7. Candidate sizing and action flow

1. **Classify risk-reducing intent first.** A close or reduction must remain available even if risk-sizing inputs are stale. Route it through a dedicated exit path. Opposite-direction signals do not automatically close or reverse; they first pass the existing signal/exit eligibility rules, then use the dedicated close/reversal path.
2. **Validate new-risk inputs.** For opens/adds, confirm candidate fields, fresh quote, reconciled portfolio snapshot, stop, conversion data, drawdown state, and daily-loss state.
3. **Classify the relationship.** Determine whether this is a new pair, same-direction campaign, duplicate signal, or opposite-direction candidate.
4. **Check signal eligibility.** Apply existing signal-quality and persistence rules before sizing.
5. **Calculate a risk-based size.** Derive candidate units from the smallest remaining campaign, portfolio, and currency budget; then apply minimum stop distance, max units, notional, margin, and account-level halts.
6. **Reserve budget and project the post-trade portfolio.** Include open positions, external positions, pending orders, and in-flight reservations. Recalculate pair risk, total open risk, gross and signed currency exposure, notional, and margin.
7. **Apply add-on rules.** Check campaign add count, minimum price spacing, cooldown, and losing-campaign policy.
8. **Apply hard backstops.** Check broker/account constraints, `MAX_OPEN`, and optional ticket-count cap.
9. **Return a decision.** Emit `OPEN`, `ADD`, `HOLD`, `REJECT`, or `CLOSE_OR_REVERSE`, with projected metrics and a stable reason code.
10. **Execute idempotently and reconcile.** Use a unique signal/order ID; do not blindly retry unknown outcomes. Attach protection to the entry order where supported. After broker response, refresh actual positions and release or adjust reservations.

Suggested pseudocode:

```text
if risk_reducing_close_or_reduction:
    validate_exit_submission_inputs()
    submit_reduction_via_exit_path()  # stale risk conversion alone cannot block this
elif opposite_direction_candidate:
    if not existing_exit_and_signal_rules_pass:
        HOLD or REJECT(OPPOSITE_SIGNAL_NOT_ELIGIBLE)
    else:
        route_to_dedicated_close_or_reverse_path()
else:
    if portfolio_snapshot_invalid or risk_inputs_stale:
        REJECT(DATA_UNAVAILABLE)
    elif account_drawdown_or_daily_loss_halt:
        REJECT(ACCOUNT_RISK_HALT)
    elif not signal_eligible:
        REJECT(SIGNAL_NOT_ELIGIBLE)
    elif duplicate_signal_key:
        HOLD(DUPLICATE_SIGNAL)
    else:
        size = size_from_remaining_campaign_portfolio_currency_budgets(candidate)
        size = apply_min_stop_distance_unit_notional_margin_caps(size)
        reserve_budget_and_project_all_positions_orders_and_reservations(size)
        if size < broker_minimum:
            REJECT(NO_REMAINING_RISK_BUDGET)
        elif projected_limits_violated or max_open_backstop_violated:
            REJECT(PROJECTED_RISK_LIMIT)
        elif same_campaign and add_on_conditions_fail:
            HOLD(ADD_ON_CONDITION_FAILED)
        else:
            OPEN if no_campaign else ADD
```

## 8. Initial add-on policy proposal

These are policy categories for review, not finalized numeric values.

### 8.1 Direction

- Same-direction additions may be allowed.
- Opposite-direction signals first pass existing signal and exit eligibility rules, then use the dedicated close/reversal path; they must not be counted as add-ons.
- Do not permit accidental hedging or netting behavior without an explicit policy.

### 8.2 Risk budget

- Define a maximum risk per campaign and a maximum total open risk for the account.
- Candidate size is limited by the smaller remaining budget.
- If the remaining budget implies a size below broker minimum or configured minimum size, do not round up beyond budget; reject or hold.

### 8.3 Losing-position additions

For the first version, do not add to a campaign whose campaign P&L after estimated exit costs is negative unless a separately reviewed strategy explicitly allows it. This avoids implicit martingale behavior. A future policy may allow it only with explicit total-risk limits and evidence.

### 8.4 Add count and spacing

- Set a finite maximum number of additions per campaign.
- Require a minimum favorable movement or price distance from the last add, plus a cooldown or unique signal key.
- A repeated candidate on the next polling cycle must not create another add unless the spacing and fresh-signal conditions are met.

### 8.5 Stops

- Every add-on must have a valid stop before order submission, or a documented broker-supported atomic protection mechanism.
- Prefer broker-supported stop-on-fill protection attached to the entry order (for OANDA, `stopLossOnFill` where supported by the account/API setup).
- Define whether stops are per-ticket or managed at campaign level.
- Never assume a new ticket inherits the old ticket’s stop.
- Record stop changes and resulting campaign risk after every fill or stop update.

## 9. Relationship to existing controls

| Existing control | Proposed role |
|---|---|
| `MAX_PER_CURRENCY` | Optional coarse backstop on ticket count; not the primary sizing rule. |
| `CCY_DIR_GUARD` | Directional conflict guard; retain initially, but review its interaction with net exposure and intentional additions. |
| `MAX_ENTRIES` | Limits orders submitted in one run; does not define campaign or risk capacity. |
| `MAX_OPEN` | Hard total position-count safety cap; retain as a backstop. |
| Existing drawdown tracker / risk gate | Enforce account drawdown and daily-loss halts for new risk; document exact source, reset boundary, and precedence. |
| `DUP_OWNED` | Route same-pair/same-direction cases to campaign management instead of treating every existing pair as an unconditional duplicate. Opposite direction remains a separate path. |
| Signal score / persistence | Candidate-quality inputs; do not treat them as risk sizing. |

Compatibility needs careful review: changing `DUP_OWNED` semantics is a separate behavior change and should not be bundled invisibly with new risk sizing.

External positions count in all applicable risk totals but are never modified or added to by this manager. Broker trades keyed by broker ID are the source of truth; local records add strategy labels only. An external position without a usable stop either blocks new risk on related currencies or receives an explicitly configured stress-loss estimate. Untagged legacy trades count toward risk but are not eligible for add-ons.

If an existing drawdown tracker or account risk gate already provides a daily-loss halt, reuse it only after documenting its exact reset boundary, account scope, state persistence, and precedence against the new position manager. Do not create a second independent halt with conflicting reset semantics.

## 10. Decision reason codes and observability

Every candidate decision should log:

- candidate and campaign identifiers
- action and stable reason code
- current and projected units/lots
- current and projected campaign risk
- current and projected total open risk
- current and projected signed currency exposure
- remaining budgets and applicable limits
- add count, spacing, quote age, and stop distance
- portfolio snapshot timestamp and policy version
- execution result and actual fill size, if submitted

Suggested reason codes:

- `DATA_UNAVAILABLE`
- `QUOTE_STALE`
- `STOP_INVALID`
- `SIGNAL_NOT_ELIGIBLE`
- `PAIR_CAMPAIGN_EXISTS`
- `NO_REMAINING_RISK_BUDGET`
- `PAIR_RISK_LIMIT`
- `PORTFOLIO_RISK_LIMIT`
- `CURRENCY_EXPOSURE_LIMIT`
- `ADD_COUNT_LIMIT`
- `ADD_SPACING_NOT_MET`
- `ADD_COOLDOWN_ACTIVE`
- `LOSING_CAMPAIGN_ADD_DISABLED`
- `MAX_OPEN_BACKSTOP`
- `ORDER_REJECTED`

Action semantics should be deterministic:

| Result | Use when |
|---|---|
| `HOLD` | A campaign exists and no change is warranted: duplicate signal key, spacing/cooldown not met, losing campaign under the default policy, or signal too weak for an add. |
| `REJECT` | A limit, data, or validity check fails, or there is no campaign and the new signal is ineligible. |

Daily review metrics should include candidate count by action/reason, proposed versus actual size, blocked risk budget, pair/currency concentration, execution failures, and realized outcomes for accepted additions.

## 11. Edge cases to resolve before implementation

- Multiple tickets on one pair with different stops.
- Partial fills, rejected orders, cancellations, and order reductions.
- External positions that share the account but are not owned by this bot.
- Broker netting versus hedging semantics.
- Stop moved to breakeven or trailed after entry.
- Missing or stale currency conversion rates.
- Market gaps through stop and slippage assumptions.
- Campaign state after process restart or a missed event.
- Two bot processes evaluating the same account concurrently.
- An order times out with unknown outcome and a retry duplicates it.
- Several candidates in one run spend the same budget.
- Pending or in-flight orders are omitted from risk until fill.
- A stop fills or a manual close occurs between snapshot and submission.
- A protective stop is rejected or a stop update fails.
- Whether an add can use a tighter campaign stop to reduce projected risk.
- How to handle existing legacy positions that lack campaign identifiers.

Use a persisted campaign ID tagged on the broker order when the account/API setup permits it (for OANDA, client extensions). Define campaign end conditions, partial-fill behavior, and rebuild logic from broker transactions. Enforce one order writer per account, reserve budget before submission, and use a unique ID per signal. On unknown order outcome, reconcile before retrying.

Define a campaign end condition (for example, the broker position is fully closed and no related pending order remains). A partial fill counts as an add for the filled amount; the unfilled remainder remains reserved only while the order is live and is released on cancel/reject/expiry. Untagged legacy positions are assigned a risk-counting, non-addable legacy campaign until flat.

## 12. Validation and rollout plan

### Phase A: Data and semantics audit

- Confirm broker position representation and ownership rules.
- Verify how the current arbiter counts currency buckets and handles existing positions.
- Confirm candidate logs include enough fields to reproduce decisions.
- Define the account-currency risk calculation and conversion source.
- Define campaign lifecycle and broker tagging, current-mark risk, gross currency risk, minimum stop distance, unit/notional/margin caps, drawdown halt, and daily-loss halt.

### Phase B: Offline replay

- Replay candidates in timestamp order using historical open/close events.
- Compare current behavior with the proposed risk manager.
- Report which candidates change from reject to add/open and why.
- Report projected sizes and exposure; do not claim profitability from candidate scores.
- Flag incomplete position/exit history and avoid treating incomplete intervals as definitive.

### Phase C: Shadow mode

- Ship risk measurement and logging first, with adds disabled; calculate proposed decisions and sizes alongside the current decision path.
- Do not submit shadow orders.
- Compare decisions against actual broker state and measure data-quality failures.
- Require zero unreconciled positions and zero budget breaches during the agreed review window before moving on.

### Phase D: Demo validation

- Enable the reviewed policy in demo only.
- Run for at least four weeks, with at least 30 accepted adds before reviewing live eligibility; also require zero unreconciled positions, budget breaches, and duplicate orders. These are review thresholds, not statistical proof of profitability.
- Validate fill reconciliation, stop placement, campaign state recovery, duplicate suppression, and risk calculations.
- Report accepted-add outcomes in R multiples against a clearly defined no-add baseline. Thirty additions can reveal obvious failures but cannot establish profitability.

### Phase E: Controlled deployment decision

- Review numeric limits, demo evidence, rollback behavior, and monitoring thresholds.
- Make any live change only through the project’s normal change-control process.

## 13. Acceptance criteria

A review or implementation should not be considered complete until:

- Position aggregation matches broker state after restart and partial fills.
- Candidate sizing never rounds above the calculated risk budget.
- Same-direction add-ons are bounded by pair and portfolio risk limits.
- Opposite-direction signals cannot bypass the dedicated reversal path.
- Repeated polling cannot create duplicate additions without satisfying spacing/cooldown rules.
- Missing/stale risk inputs fail closed for new risk while risk-reducing exits remain available.
- Drawdown and daily-loss halts block new risk, and stop-independent unit/notional/margin caps remain active.
- Every decision can be reconstructed from logs with a policy version and reason code.
- Shadow and demo reports separate ticket count, lots, stop-risk, and currency exposure.

## 14. Review questions for other LLMs

1. Is the persisted campaign ID lifecycle sufficient for multiple tickets, partial fills, and restart recovery?
2. Are pair risk, portfolio risk, signed and gross currency risk, unit/notional/margin caps, and account halts the right minimum controls?
3. Is the first-version ban on adding to losing campaigns (P&L after exit costs) a sound safety default?
4. Is the proposed risk sizing formula conservative across FX pairs and account currencies?
5. How should external positions and broker netting be represented without double-counting?
6. Are the `HOLD` versus `REJECT` definitions consistent and complete?
7. Are four weeks shadow, four or more weeks demo, and at least 30 accepted adds useful review gates, while clearly not proof of profitability?
8. Which failure modes or race conditions are still missing?

## 15. Current evidence and limitations

The recent attribution report shows many candidates rejected by currency bucket and directional-conflict rules, with supply concentrated in a small number of same-direction pairs. This supports reviewing the current count-based gate. It does not establish that those candidates should have been opened, what size they should have used, or whether they would have improved P&L.

The design therefore treats historical candidate scores as inputs for replay, not as proof of trade quality. The primary review target is whether portfolio-aware sizing can safely distinguish acceptable additions from excessive concentration.

Suggested reporting compares accepted additions in R multiples against a defined no-add baseline. Minimum review durations and sample counts are governance thresholds only; they do not establish statistical profitability.
