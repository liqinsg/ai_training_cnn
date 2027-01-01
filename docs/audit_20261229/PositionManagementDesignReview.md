# Review: Position Management and Add-On Design

**Date:** 2026-12-31  
**Reviewed:** Draft for review of the design document  
**Scope:** Document review only. The code and the attribution findings in section 15 were not checked.

## Verdict

The direction is right, but the design is not ready to implement.

## Fix these first

| # | Issue | Recommended change |
|---|---|---|
| 1 | **A bad snapshot can block exits.** The first branch of the section 7 pseudocode rejects everything when data is invalid, including opposite-direction signals. | Fail closed for *new risk* only. Give closes and reductions their own path that works with stale conversion rates. |
| 2 | **Breakeven stops allow unlimited pyramiding.** Once a stop reaches entry, measured risk is about zero and the budget frees up, but gap risk remains. | Add caps on units, notional and margin that do not depend on stops. |
| 3 | **Tight stops produce huge sizes.** Size is inversely proportional to stop distance. | Set a minimum stop distance based on spread or ATR, plus a maximum unit count. |
| 4 | **"Risk at stop" has no reference price.** Loss from entry and loss from the current price differ whenever there is open profit. | Budget from the current price, so profit that could be given back counts. Report loss from entry separately. |
| 5 | **There is no drawdown or daily-loss halt.** Open-risk limits do not stop repeated losses after positions close. | Add a halt. If an existing risk gate or drawdown tracker covers this, list it in section 9. |
| 6 | **The pseudocode does not match the steps.** It omits the `MAX_OPEN` backstop, leaves "HOLD or REJECT" undecided, and sends opposite signals to close/reverse before checking eligibility. | Align the pseudocode with the nine steps, with one action per condition. |

## Answers to the review questions

### 1. Is the campaign definition sufficient?

Not yet.

- Use a persisted campaign ID, also tagged on the broker order (OANDA client extensions, if the account setup permits them).
- Define when a campaign ends and whether a partial fill counts as an add.
- Define how to rebuild state from broker transactions.
- Put untagged legacy trades in a campaign that counts toward risk but cannot be added to.

### 2. Are these the right minimum controls?

Nearly. Signed currency exposure can net away real risk: long EUR_USD plus long USD_JPY may look flat in USD, yet both stops can be hit. Also cap gross stop-risk by currency and direction.

### 3. Is the ban on adding to losing campaigns too restrictive?

No, it is a sound default. Define "losing" as campaign P&L after exit costs.

### 4. What sizing formula should be used?

```text
units = floor_to_step( B / (d * q + c) )
```

| Term | Meaning |
|---|---|
| `B` | Smallest remaining campaign, portfolio or currency budget |
| `d` | Price distance from expected fill to stop |
| `q` | Conservative quote-to-account currency rate |
| `c` | Per-unit slippage and commission allowance, in account currency |

Then apply the unit and margin caps. Reject if the result is below the minimum size. This needs no separate pip value, and currency limits shrink the size instead of only rejecting it afterwards.

### 5. How should external positions and netting be handled?

- Count external positions in all risk totals, but never add to them or modify them.
- Treat an external position with no stop as blocking new risk on related currencies, or assign it a stress-loss figure.
- Build totals from broker trades keyed by ID, using local records only for labels.

### 6. When should the result be HOLD or REJECT?

| Result | When |
|---|---|
| `HOLD` | A campaign exists and no change is warranted: repeated signal key, spacing, cooldown, losing campaign, weak signal |
| `REJECT` | A limit, data or validity check fails, or there is no campaign and the signal is ineligible |

### 7. What evidence should be required before live use?

These are judgement calls, not statistical standards.

- Zero unreconciled positions, budget breaches or duplicate orders.
- At least 4 weeks of shadow running, then 4 or more in demo.
- At least 30 accepted adds, reported in R multiples against a no-add baseline.

Thirty adds can expose obvious problems but cannot establish profitability.

### 8. Which failure modes are missing?

- An order times out with an unknown outcome and the retry duplicates it.
- Several candidates in one run spend the same budget.
- Pending or in-flight orders are not counted as reserved risk.
- A stop fills, or a position is closed manually, between snapshot and submission.
- A protective stop is rejected or an update fails.

For concurrency, allow one order writer per account, reserve budget before submitting, and use a unique ID per signal. Attach the stop to the order itself (`stopLossOnFill` on OANDA).

## Suggested order of work

1. Ship risk measurement and logging in shadow mode, with adds disabled.
2. Change `DUP_OWNED` behaviour as a separate, reviewed change.
3. Enable adds in demo only, after steps 1 and 2 are validated.
