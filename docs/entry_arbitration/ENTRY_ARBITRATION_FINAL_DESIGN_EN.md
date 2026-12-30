> **English mirror of `ENTRY_ARBITRATION_FINAL_DESIGN.md` v1.4 (FINAL) — provided for external review (Claude). In case of any discrepancy, the Chinese source is authoritative.**

# Single-Run Entry Arbitration (Entry Arbitration) Final Design and Development Document

| Item | Content |
|---|---|
| Version | v1.4 (**final**; implementation gaps in v1.3 closed, see Section 0) |
| Date | 2026-12-29 |
| Status | **FINAL — Stage A may start (then B → C)** |
| Applies to entry point | `fx_trade_bot_v685.py` (the only live entry point); `config_profile.json`; `run.env`; `utils/` |
| Related documents | `Multi_pair_portfolio_router_v0.md`, `Multi_Pair_Portfolio_Router_Implementation_Spec.md`, `review_multi_pair_entry_selection.md`, `utils/candidate_ranking.py` (ranking patch landed) |

> Principle: **documentation first, minimal scope, reversible behavior, auditable**. Any **newly added logic** must have a corresponding env switch (default off or equal to the old behavior), with one-click rollback; **bug fixes** (such as ranking, hard quota truncation) carry no switch — roll back via `revert`, or equivalently disable by setting `MAX_ENTRIES` large.

---

**Line numbers**: every `:NNNN` reference in this document is to v685 **before** the ranking patch.

## 0. Changes

**v1.3 → v1.4**: flips execute before rotation (S3b) and exposure is re-checked; quota rule stated for both switch values; flips are exempt from the currency bucket and the persistence gate; `MIN_SIGNAL_PERSIST_SHADOW` added; audit writer moved to Stage A; tests A7, A8, B6, C3 added.

### Changes from v1.1 (introduced in v1.2, all confirmed in v1.3)

1. A flip still skips the new-entry quota, but must now pass the direction guard (6.4).
2. The persistence gate runs before exposure arbitration, rotation and truncation (Section 5, S2).
3. No new same-quote resolver; the direction guard covers it. Guard and bucket run in one pass (6.2).
4. `ROUTER_ENFORCE_CAP` removed; `ROUTER_FLIP_EXEMPT` added. Entry-cap defaults are handled conservatively (Section 7).
5. A missed decision cycle resets the persistence count (6.6).
6. Corrections: D1, truncation formula, test case B2, live profile, audit fields, B4 placement.

---

## 1. Background and Problem Definition

The current entry decision logic in `fx_trade_bot_v685.py` scans multiple pairs, computes `FINAL`, and places orders in list order, but **lacks a unified, bounded, auditable final arbitration layer**. The ranking patch has landed as `utils/candidate_ranking.py` (already imported by v685); the table below is the **pre-patch** defect inventory and line-number baseline, explaining the motivation for the change.

| No. | Defect | Location | Consequence |
|---|---|---|---|
| D1 | `_rank_limit` is log-only | computed at `:4533`, loop at `:4604` | The loop is still bounded by `MAX_OPEN` and `MAX_ENTRIES`; the log figure matches that bound. The practical problem is D4 |
| D2 | Candidates executed in scan order (no sort) | loop at `:4604` | `MAX_OPEN/MAX_ENTRIES` may let weak signals take slots first |
| D3 | Currency conflict "whole-group clear" | `:4327-4359` | When two-way signals appear in the same quote group, both strong and weak candidates are discarded together, without keeping the highest-scoring compatible one |
| D4 | Single-run quota pushed to 10 by run.env | `run.env:56` `MAX_ENTRIES=10` overrides the profile's 3 | Conflicts with the "select-best / throttle" goal |

> Note: The review report's statement that "existing positions are not included in exposure arbitration" is **partially valid / partially outdated in the current version** — the B2 currency bucket (`:4367`) and the D1 direction guard (`:4397`) **do read positions**, but both are **off by default**, and only do "counting / direction" work, **without using `risk_usd` as a monetary cap**.

**Core proposition**: **Converge the existing four serial stages (conflict / B2 / D1 / rotation) into a single arbitration entry point**, and make the execution path **truly open only approved candidates, with the count hard-constrained by the single-run quota**.

---

## 2. Goals and Non-Goals

### 2.1 Goals
1. **Single arbitration entry point**: after `all_candidates` is built → one pure function performs ranking + exposure arbitration + quota truncation, returning `(approved, rejected_with_reason, audit)`.
2. **Decouple capacity from throttling**: `MAX_OPEN` (concurrent capacity, kept at 10, unchanged) ≠ `MAX_ENTRIES` (single-run new-entry quota).
3. **Unified quota** (review decision 2026-12-29): both the demo and live legs use a single value **1**; entry logic **no longer branches on `--live`** (the former `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO` axis was not adopted — see the §7 erratum). `crontab.20261125` currently runs profiles 1 and 2 live.
4. **Minimum entry persistence**: add `MIN_SIGNAL_PERSIST_BARS`; a candidate must appear for N consecutive decision cycles before a position can be opened (default off).
5. **Auditable**: every candidate's selection / rejection has a structured reason.
6. **Reversible**: all new behavior has env switches, defaulting to the old behavior.

### 2.2 Non-Goals
- Do not introduce a **currency strength matrix / MarketSnapshot snapshot barrier / rolling correlation matrix** (the full `PortfolioRouter` plan, evaluated separately). **Correlation rejection (`HIGH_CORRELATION`) is marked `Deferred`, not this iteration** (see the three convergence points in the spec and Section 12).
- Do not change single-instrument feature extraction or scoring methodology (`calc_weighted_score` stays unchanged; only consume its `FINAL`).
- Do not introduce external database / service dependencies, and do not introduce the Phase 2 HTTP/RPC SDK.
- **Do not incorporate SL/TP space, R:R, or spread cost into the ranking score** (**deferred to the next iteration**). The acceptance form for the next iteration is a "**candidate-level post-cost R:R ranking term** (including `sl_pips`, TP space, `spread`)"; this iteration first completes the observability prerequisites — existing logs already have `SMART-TP`/`UNITS`, so **add two new persisted fields `sl_pips` and `spread`**, enabling direct backtesting next iteration without re-collecting data.
- Do not change existing risk-control semantics such as TP/SL, scale-out, post-exit lock.

---

## 3. Terminology and Code Facts Inventory (Authoritative)

### 3.1 Candidate Tuple Structure (`all_candidates` element)
Construction site `:4302-4316`, fixed 11-element fields:

```
(-FINAL, FINAL, pair, oanda, direction, current, sl_price, tp_price, dec, tp_pips_eff, size_units)
  c[0]    c[1]  c[2]  c[3]   c[4]      c[5]    c[6]      c[7]      c[8] c[9]        c[10]
```

- `c[0] = -FINAL` → **ascending order == descending FINAL** ("bring in the stronger ones first").
- `c[2] = pair` (e.g. `GBP_JPY`); `c[3] = oanda` (same as `pair`, OANDA native name); `c[4] = direction` (`BUY/SELL`).
- **Tests must use the real 11-element schema** (`tests/test_candidate_ranking.py` does).

> **LIVE entry point confirmation (shell scripts verified)**: the only entry point for both live and demo is **`fx_trade_bot_v685.py`** (`clear_cd_and_run.sh:26`, `launch_dual_bot.sh:79`, `launch_fcv2_demo.sh:18`). `fx_trade_bot.py` is **legacy and not on the runtime path**. Therefore all changes and acceptance criteria in this document are **based solely on v685**; the current patch changes only v685. Note that the `Dockerfile` CMD still runs `fx_trade_bot.py`; do not use that image for trading.

### 3.2 Key Runtime Containers
| Symbol | Meaning | Location |
|---|---|---|
| `open_pos_by_oanda` | `oanda -> bool` (whether a position is already held) | `:2846` |
| `held_scores` | `oanda -> {final, pair, dir, entry, last_price, atr, open_time}` (rotation snapshot) | `:3564` |
| `pair_parts` | `pair -> (base, quote)` | `:3559` |
| `_pending_flips` | `oanda -> flip_detail` (delayed flip) | `:3572` |
| `closed_this_run` | set of positions closed this run (prevent reopening within the same run) | `:2616` |
| `owned_trade_by_oanda` | `oanda -> position details (incl. direction/units/sl/tp)` | see flip recovery logic |
| `entries_this_run` | count of positions opened this run (**currently both OPEN and FLIP increment it**) | `:4700/4761/4778` |

### 3.3 Key Configuration and Defaults
| Name | Code default | run.env current value | Semantics |
|---|---|---|---|
| `MAX_OPEN` | profile=6 | **10** | concurrent position capacity (**unchanged this time**) |
| `MAX_ENTRIES` | 1 | **1** (both legs unified) | single-run new-entry quota (demo/live unified; profile `MAX_ENTRIES_THIS_RUN` no longer consulted; **old profile=3 / run.env=10 superseded** — see the §7 erratum) |
| `MAX_PER_CURRENCY` | 0 (off) | 3 | currency bucket concurrency cap (direction-agnostic count) |
| `CCY_DIR_GUARD` | 0 (off) | 1 | directional currency exposure guard |
| `ROTATION_ENABLED` | 1 | 1 | master switch for cross-pair rotation |
| `ROTATION_DELTA` | 25 | 25 | minimum FINAL difference for rotation |
| `ROTATION_MIN_HOLD_BARS` | 8 | 8 | minimum hold bars (**eviction-side protection**) |
| `ROTATION_DEEP_LOSS_ATR` | 1.5 | 1.5 | deep-loss exemption multiple |
| `MAX_HOLD_BARS` | — | 0 (disabled) | expiry force-close (already disabled) |
| `POST_EXIT_LOCK_HOURS` | 4 | 4 | lock after closing |
| `SHORT_EXIT_COOLDOWN_HOURS` | 2 | 2 | cooldown after TP/SL |
| `FLIP_LOCK_HOURS` | — | 2 | lock after a flip |

**Load priority (global iron rule)**: `CLI > run.env > config profile > code default`; `config_oanda.py:56-57` uses `load_dotenv(..., override=False)` to load `.env` then `run.env` in order (values already set in the process environment are not overridden).

### 3.4 Live production Effective Config Snapshot (2026-12-30)

> Source: current `run.env` + code/profile; replaces the stale §6 snapshot in `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md`.

| Key | run.env now | Code default | Active? | Note |
|---|---|---|---|---|
| `MAX_ENTRIES` | commented (`run.env:66`) → 1 | 1 | ✅ 1 | CLI > run.env > default; profile `MAX_ENTRIES_THIS_RUN` not consulted |
| `MAX_OPEN` | 10 (override) | profile base 6 | ✅ 10 (base; dynamic may adjust) | Priority CLI > run.env > profile; `run.env:56` overrides the profile's 6 to 10; dynamic `MAX_OPEN_DYNAMIC` (default `PROFILE_ID in (2,3)` = ON, overridable via `OPT_MAX_OPEN_DYNAMIC`) → `base−2` in wide/extreme tiers (floor 1) |
| `ROUTER_FLIP_EXEMPT` | 1 | 0 | ✅ 1 | `run.env:75` |
| `ROUTER_CONFLICT_KEEP_BEST` | 0 | 0 | ❌ legacy | `run.env:83` (D3 inactive) |
| `MIN_SIGNAL_PERSIST_BARS` | 2 | 0 | ✅ 2 | `run.env:96` |
| `MIN_SIGNAL_PERSIST_SHADOW` | 0 | 1 | ✅ real block | `run.env:97` shadow detail still written |
| `MAX_PER_CURRENCY` | 3 | 0(off) | ✅ 3 | `run.env:211` |
| `CCY_DIR_GUARD` | 1 | 0(off) | ✅ | `run.env:227` |
| `ROTATION_ENABLED/DELTA/MIN_HOLD_BARS` | 1/25/8 | — | ✅ | `run.env:118-121` |
| `MAX_HOLD_BARS` | 0 | 12 | ✅ expiry-off | `run.env:108` |
| `USE_TOP_PAIRS_ONLY` | code default True | True | ✅ pre-screen | `v685:475` |

> Deltas vs the work-summary §6 (stale): `ROUTER_FLIP_EXEMPT` 0→**1**; `MIN_SIGNAL_PERSIST_BARS` 0→**2**; `MIN_SIGNAL_PERSIST_SHADOW` 1→**0**; `quote_ts_ms` "always null"→ **populated (local capture time)**; `MAX_ENTRIES` profile=3 / run.env=10 → **unified 1**; `MAX_OPEN` wording corrected from "code default 10" to "profile base 6 / run.env override 10 / dynamic ON (profiles 2/3)".

---

## 4. Target Architecture

### 4.1 Layering

```
utils/entry_arbitration.py      <- pure core (no I/O, no side effects, unit-testable)
    rank_candidates()           # sort (patch)
    apply_persistence_gate()    # takes counts as input, returns updated counts
    apply_exposure_limits()     # direction guard + currency bucket, one pass
    truncate_to_cap()           # new entries only
    reserve_rotation_slot()     # patch
    arbitrate()                 # single entry point, returns approved / flips / rejected

main() in fx_trade_bot_v685.py  <- thin orchestration (state file and broker side effects)
    load persistence counts -> arbitrate() -> save counts once per cycle
    execute approved flips -> re-run exposure limits on actual positions
    rotation (broker close) -> reserve_rotation_slot, then execute approved new entries
```

### 4.2 Data Flow
```
signal_eval_pairs ──► all_candidates ──► arbitrate() ──► approved（有界）
                                              │
                                              └──► audit（每候选入选/淘汰原因，落日志/JSONL）
approved ──► exec loop (Top-K hard limit; flips use no new-entry quota)──► open_oanda_order()
```

---

## 5. Decision Pipeline (Authoritative Order)

> The order is the contract; inserting a "partial" filter anywhere else is prohibited.

| Step | Name | Rule | Current state |
|---|---|---|---|
| S0 | Per-pair hard filter and candidate collection | data / whitelist / cooldown / held | existing `:3577-3644` |
| S1 | Ranking | descending `FINAL`, ties keep scan order | patch |
| S2 | Persistence gate | counts updated for **every** candidate, then filtered | new, default off |
| S3 | Exposure arbitration | flips first, then new entries | merges D3+B2+D1 |
| S3b | Flip execution | execute approved flips, then re-run S3 for new entries against **actual** positions | existing `:4604`, moved earlier |
| S4 | Rotation | only if new-entry quota remains; trigger must have survived S2 and S3; never evict a pair flipped this run; re-run S3 on post-eviction positions | existing `:4465-4529`, reworked |
| S5 | Quota truncation | new entries only: `min(remaining quota, free MAX_OPEN slots)` | new |
| S6 | Execution | approved new entries | existing `:4604`, reworked |

---

## 6. Rule Details

### 6.1 Ranking (S1)
- Rule: `sorted(candidates, key=lambda c: c[0])` (`c[0]=-FINAL` ascending = FINAL descending).
- Stability: Python `sorted` is stable, **ties preserve scan order** (reproducible).
- Based on the patch `utils/candidate_ranking.py::rank_candidates`.

### 6.2 Currency Exposure Arbitration (S3) — Focus of This Iteration
**One pass over candidates in descending `FINAL`. A candidate updates exposure only if it passes both checks.**

1. **Direction guard** (signed base/quote exposure): opposite to existing or already-accepted exposure on a shared currency → `REJECTED: CCY_DIR_CONFLICT`. Held positions of unknown direction count as a conflict.
2. **Currency bucket** (`MAX_PER_CURRENCY`, direction-agnostic): acceptance would push a currency above the limit → `REJECTED: CCY_BUCKET`. **A flip of a held pair is not counted again and skips this check.**

**Same-quote conflicts need no separate rule.** Opposite directions on one quote currency are opposite exposure, so the guard already keeps the higher-scoring one. With `ROUTER_CONFLICT_KEEP_BEST=1` and `CCY_DIR_GUARD=1`, skip the whole-group wipe. In every other combination the old wipe stays.

A single pass matters: with two separate passes, a candidate rejected by the second check can still have blocked others in the first.

### 6.3 Rotation Slot Ownership (S4)
- Trigger condition (unchanged): `MAX_OPEN` is full, there exists an unheld candidate with `FINAL ≥ weakest holding FINAL + ROTATION_DELTA`, held ≥ `ROTATION_MIN_HOLD_BARS`, not deep-loss exempt.
- **Slot ownership**: the released slot goes **only to the candidate that triggered the rotation** (`reserve_rotation_slot`), and this run's candidates for the swapped-out pair are removed. Flips have already executed (S3b).
- **No eviction without a replacement**: rotate only if `cap - entries_this_run >= 1`.

### 6.4 Flip Quota Semantics (**Decided: does not consume new-entry quota**)

**Mechanism explanation (why it does not consume)**
- A flip is a "close first, then open" reversal on the same pair. The number of positions is unchanged, so it should not consume the `MAX_ENTRIES` new-entry quota. **It does reverse signed currency exposure**, so it is not exempt from the direction guard. Example: holding `LONG USD_JPY` and `LONG EUR_JPY` (both short JPY), flipping `USD_JPY` to short leaves the book both long and short JPY.
- If flips were counted against the quota, two side effects would arise: ① with `live cap=1`, a single flip would consume the round's **only quota**, squeezing out genuine new signals; ② a flip is a **risk-handling action** (actively reversing on trend reversal), and putting it into the same quota pool competing with "selecting the best new position" would throttle risk-control actions — contrary to the original intent of "prioritize risk control during trend reversals".
- Relationship with `MAX_OPEN`: a flip is "one in, one out" occupying one slot, naturally not violating capacity ([`_flip_exec_plan` already accounts for the released slot using `open_pos_count - 1`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2537)).

**Current defects (to fix)**
- `:4761` / `:4778` perform `entries_this_run += 1` **indiscriminately** on `_action` → FLIP also increments it.
- The `max_entries` gate in `_flip_exec_plan()` ([`:2540`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2540)) currently also returns SKIP for FLIP.
- Consequence: flips crowd out new-entry quota; with `live cap=1` no new position can be opened in that run.

**Target semantics (decided, with three implementation constraints)**
1. **The quota gate applies only to OPEN (with `ROUTER_FLIP_EXEMPT=1`).** A flip is never SKIPped by `max_entries`. It keeps the `MAX_OPEN` gate and the "confirm the reverse can execute, then close" protection.

   **Guard check for flips**: evaluate against positions with that pair's old direction removed. If it passes, record the new direction before evaluating later candidates. If it fails, **by default keep the original position, neither close nor flip** (see 12.2, item 5).
2. **Separate counting**: add `flip_count_this_run` (**pure audit, does not participate in any cap**); change [`:4761`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4761)/[`:4778`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4778) to increment it; [`:4700`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4700) keeps incrementing `entries_this_run`. The cap check only looks at `entries_this_run >= cap`; a flip is **never blocked by the cap**.
3. **Same-run ordering + churn warning**: execute all FLIPs first (S3b), before rotation and new entries. If a flip fails (close failed, reverse failed and the old position was restored, or the account is left flat), re-run S3 against actual positions before opening anything else. Multiple FLIPs within a run have **no hard cap** when `ROUTER_FLIP_EXEMPT=1` (`FLIP_LOCK_HOURS=2` already throttles across runs), but the log prints a `flip_count` **count warning**.
- Audit fields `was_flip` / `counts_toward_cap` are persisted (see Section 8), for post-hoc verification of whether the exemption is abused.

### 6.5 Single-Run Quota (S5)
- `cap = MAX_ENTRIES` (always a positive number, see 7.2).
- Split candidates into `flips` (pair already held) and `new`.
- **`ROUTER_FLIP_EXEMPT=1`**: flips use no quota. `remaining = cap - entries_this_run`, where only OPEN increments `entries_this_run`.
- **`ROUTER_FLIP_EXEMPT=0`**: the cap covers flips and new entries together. Flips take quota first (today it is list order); a flip that does not fit keeps its position. `remaining` is what is left after flips.
- `approved_new = new[:max(0, min(remaining, MAX_OPEN - open_positions))]`.
- The cap is **per run**. At one run every 15 minutes, live=1 still allows up to 10 positions in about 2.5 hours.

- **Failure visibility (mandatory)**: if the top-ranked order fails, it must record `reason = ORDER_FAILED`, leave this run's quota **empty**, and emit a **Telegram / log warning** — it must not silently consume a round's quota with no action.
- Fill-in rule (explicit): by default, truncated candidates are **not allowed** to fill in after a higher-scoring candidate's order fails (**winner-take-all**, avoiding "silent degradation"). If fill-in is enabled in the future, add a separate `ALLOW_FILL_IN=False` (**default off**), **not mixed into the cap logic**.

### 6.6 Minimum Persistence Gate (S2, default off)
- Add env `MIN_SIGNAL_PERSIST_BARS` (integer, default `0`=off).
- Semantics: the same pair and direction must appear in **N consecutive decision cycles** before a position can be opened. Count at most once per cycle. A missed or skipped cycle resets the count to 1; a restart between consecutive cycles does not. State file: `logs/signal_persist_{profile}_{env}.json`, excluded from log rotation.
- **Flips are exempt**: a risk-driven reversal is never delayed by this gate.
- **Shadow switch**: `MIN_SIGNAL_PERSIST_SHADOW` (default 1). With `N>0`, `1` records what would be blocked without blocking; `0` blocks. With `N=0` the gate is off.
- Distinction from existing mechanisms (three boundaries, mutually non-substitutable): this gate is the **pre-entry "signal age"**; `ROTATION_MIN_HOLD_BARS=8` is **eviction-side holding protection**; `set_cooldown`/post-exit lock is **post-hoc** cooldown.
- **Prior value (agreed)**: `N=2` (2×15m=30min confirmation window); first `shadow`-record without blocking.
- **Implementation point 1 (persistence)**: store pair, direction, count and last decision-cycle timestamp, following the `cooldown_state.json` approach.
- **Implementation point 2 (accumulate samples in shadow first)**: during the shadow phase, **only record the count, do not block**; after accumulating enough samples (suggested **≥20 candidates blocked by the gate** compared against subsequent price action), then enable the default value.

### 6.7 Retained Items (unchanged)
- `USE_TOP_PAIRS_ONLY` pre-screening: **retained**, but logs and audit must explicitly note "the candidate pool is the Top-N pre-screened subset, not the whole market". Whether to switch to the full pool is a separate case.
- `watchdog` / `MAX_HOLD_BARS=0` / scale-out: unchanged.

---

## 7. Configuration Matrix

> **[Erratum 2026-12-29 · superseded by the implementation]** Sections 7.0–7.2 below (and Appendix #4/#5) describe an **early approach**: adding two environment scalars `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO` selected by `--live`.
> **That approach was not adopted.** The implementation is: **drop the live/demo axis and the profile `MAX_ENTRIES_THIS_RUN` axis, unifying both legs at the default `MAX_ENTRIES=1`**, with priority `CLI -m/--max-entries > run.env[MAX_ENTRIES] > code default 1`, and **no path falls back to `MAX_OPEN`**.
> Code basis: `_resolve_max_entries()` in `fx_trade_bot_v685.py` (`MAX_ENTRIES_LIVE/DEMO` were never implemented); the runtime effective value is in `ENTRY_ARBITRATION_WORK_SUMMARY_20261229_EN.md §7`.
> Sections 7.0–7.2 below are retained as a decision-process record only and **must not be used for acceptance**.

### 7.0 Key correction: demo/live share the same profile (historical approach, see erratum above)

Verify `launch_dual_bot.sh:123-131`: **the demo and live legs use the same `-p <PROFILE>`, with only the live leg adding `--live`**. Therefore:

> **"demo=3, live=1" cannot be expressed with a profile-level `MAX_ENTRIES_THIS_RUN`** (the same profile is shared by both legs), nor can it be expressed with run.env alone (also shared).

→ Must be distinguished by the **environment axis (the `--live` flag)**. Approach: add two environment scalars `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO`, selected by `--live`.

### 7.1 Changed Items
| Item | Old | New | Scope | Rollback |
|---|---|---|---|---|
| `run.env:MAX_ENTRIES` | `10` | **delete this line** | global | restore the line (read as a legacy fallback, see 7.2) |
| `run.env:MAX_ENTRIES_LIVE` (new) | — | **1** | live leg | delete the line (code default 1) |
| `run.env:MAX_ENTRIES_DEMO` (new) | — | **3** | demo leg | delete the line (code default 3) |
| `clear_cd_and_run.sh`'s `--max-entries 10` | 10 | **delete this argument** | script | restore |
| `MIN_SIGNAL_PERSIST_BARS` (new) | — | `0` (off) | global | set to 0 |
| `MIN_SIGNAL_PERSIST_SHADOW` (new) | — | `1` (record only) | global | set to 1 |
| `ROUTER_CONFLICT_KEEP_BEST` (new) | — | `0` (off = whole-group wipe) | global | set to 0 |
| `ROUTER_FLIP_EXEMPT` (new) | — | `0` (off = flips count toward the quota, as today) | global | set to 0 |

> **Why delete `MAX_ENTRIES` from run.env**: it bumps the profile's 3 to 10, which is the root cause of D4.
> **Why delete `clear_cd_and_run.sh`'s `--max-entries 10`**: CLI has the highest priority, and this argument in the script would **again** override it to 10; if it is not changed, all the preceding profile/env settings would be invalidated.
> **Why live=1**: `live` (`--live`, account `-003`) lets through only 1 new position per run (strict Top-1); `demo` allows 3 for observation and stress testing.

### 7.2 Priority (revised)
```
MAX_ENTRIES:  CLI(--max-entries) > MAX_ENTRIES_LIVE|DEMO (by --live) > MAX_ENTRIES (legacy) > code default (live 1, demo 3)
MIN_SIGNAL_PERSIST_BARS:  run.env > config profile > default 0
ROUTER_FLIP_EXEMPT:       run.env > default 0
MIN_SIGNAL_PERSIST_SHADOW: run.env > default 1
ROUTER_CONFLICT_KEEP_BEST: run.env > default 0
```

No path falls back to `MAX_OPEN`, and a value of 0 or below is treated as unset.

**Interim throttle without new code**: apply the ranking patch, set `MAX_ENTRIES=3` in `run.env`, and add `--max-entries 1` to the `--live` cron lines.

### 7.3 Startup Log Requirements (troubleshootability)
At startup, the **effective value + source** of every quota-related quantity must be printed together (existing `MAX_OPEN`/`MIN_GAP` already do this; after `MAX_ENTRIES` is extended to `MAX_ENTRIES_LIVE/DEMO` it must be handled the same way), to avoid using the wrong config as the basis during troubleshooting:
```
🔢 MAX_ENTRIES: <值> (source: <CLI | MAX_ENTRIES_LIVE | MAX_ENTRIES_DEMO | MAX_ENTRIES | default>)
```

> **dry-run check**: after switching the `--live` axis, confirm that **DEMO=3 under `DRY_RUN=1` produces no real order side effects** (only prints the command, does not place orders).

---

## 8. Audit Fields

One JSONL line per candidate (`logs/entry_arbitration_{profile}.jsonl`; demo/live **share one file**), fields:

> **Convention (PATH UNIFICATION)**: the path carries **only the profile suffix, never an env suffix** — demo/live run the same logic and write the same file; environment/account differences are distinguished by the in-record `env` / `account_id` fields rather than by splitting files.

| Field | Description |
|---|---|
| `ts` / `snapshot_run_id` | time / current run ID |
| `env` / `account_id` | environment (`live`/`demo`) / OANDA account id — both legs write the same file, these two fields distinguish the source |
| `pair` / `oanda` / `direction` | identity |
| `final` | original `FINAL` |
| `rank` | S1 ranking position |
| `base_ccy` / `quote_ccy` | currency split |
| `net_exposure_after` | if accepted, the multi-currency net exposure after acceptance |
| `decision` | `APPROVED` / `REJECTED` |
| `reject_reason` | `CCY_BUCKET` / `CCY_DIR_CONFLICT` / `QUOTE_DIR_CONFLICT` (old wipe only) / `QUOTA_EXCEEDED` / `PERSIST_BARS_NOT_MET` / `STRENGTH_MISSING` / `ORDER_FAILED` etc. |
| `sl_pips` / `spread` | required by 2.2, persisted from Stage A |
| `score_parts` | `S, R, G, A, X, M` |
| `was_flip` | whether it is a flip (for cap-semantics verification) |
| `counts_toward_cap` | whether it counts toward the single-run quota |
| `quote_ts_ms` | **local capture time** (ms) — the live path uses `time.time()`, else the last data row's DatetimeIndex (no longer always `null`). **Note: this is not a quote-source timestamp and does not prove cross-pair snapshot alignment** |
| `persist_count` / `would_block` | Stage C persistence evidence: this run's consecutive-cycle count for the `pair`/`direction` / whether it would be blocked under forced enforcement (`null` when the candidate was dropped at the strength gate) |
| `persist_bars` / `persist_shadow` | the switch values that produced this row (`MIN_SIGNAL_PERSIST_BARS` / `MIN_SIGNAL_PERSIST_SHADOW`) |
| `ccy_dir_guard` / `router_flip_exempt` | the switch values that produced this row (`CCY_DIR_GUARD` / `ROUTER_FLIP_EXEMPT`) |
| `max_entries` | single-run quota for this run (`MAX_ENTRIES`) — for offline recomputation of the truncation |
| `order_result` | `OK` / `FAILED` / `DRY_RUN` / `SKIP` (filled back at execution) |

---

## 9. Development Stages and Acceptance

### Stage A — Ranking and Quota Semantics (minimal reversible step)
| Item | Content |
|---|---|
| Changes | (ranking patch already applied) quota split for flips (`ROUTER_FLIP_EXEMPT`) with the flip guard check; flip-first execution (S3b); rotation quota check; **audit JSONL writer** incl. `sl_pips`, `spread`, `score_parts`; new env caps |
| Files | `utils/entry_arbitration.py` (or reuse the patch's `utils/candidate_ranking.py`), `fx_trade_bot_v685.py`, `tests/` |
| Switch | `ROUTER_FLIP_EXEMPT` (default 0). The ranking patch is a bug fix with no switch; revert the commit to roll back |
| Acceptance | see A1-A8 in 10, and D2 |

### Stage B — Exposure Arbitration Convergence (D3 fix)
| Item | Content |
|---|---|
| Changes | one-pass guard + bucket in the pure core; skip the whole-group wipe under the switch; mark missing strength values invalid |
| Switch | reuse `MAX_PER_CURRENCY` / `CCY_DIR_GUARD`; add `ROUTER_CONFLICT_KEEP_BEST` (default 0 = old whole-group clear) |
| Acceptance | see B1-B6 in 10 |

### Stage C — Minimum Persistence and Observation
| Item | Content |
|---|---|
| Changes | `MIN_SIGNAL_PERSIST_BARS` gate with shadow switch |
| Switch | `MIN_SIGNAL_PERSIST_BARS` (default 0), `MIN_SIGNAL_PERSIST_SHADOW` (default 1) |
| Acceptance | see C1-C3 in 10 |

### 9.1 Shadow-Mode Metrics (prerequisite threshold for scaling up)
Merely "producing comparison logs" is not enough to judge good or bad; metrics must be defined before scaling up:
- **Rejection rate** = `REJECTED / (APPROVED + REJECTED)`;
- **post-hoc win rate of blocked candidates** (look back at the future N-bar price/FINAL to judge whether blocking was "right");
- **False-kill rate** (proportion blocked but post-hoc winners) — especially B2/D1 may wrongly block new positions during choppy periods;
- **Flip-exemption impact** = the difference in the number of new entries let through with the flip exemption on/off.

**Persistence (`MIN_SIGNAL_PERSIST_BARS` gate; enforce and shadow are decoupled)**: whenever `MIN_SIGNAL_PERSIST_BARS>0`, one line per candidate is written to `logs/persist_shadow_{profile}.jsonl` (**append-only single file**, like the audit; both demo/live legs append concurrently and the in-row `env` distinguishes them) with fields `ts / cycle_ts / env / account_id / pair / oanda / direction / final / count / min_bars / shadow / is_flip / would_block / enforced`. This persistence is **independent of `MIN_SIGNAL_PERSIST_SHADOW`** (which only decides whether `would_block` becomes `enforced`), so "**live enforcement + shadow detail**" can run simultaneously:

> **Both legs at once (demo + live + shadow)**: the persistence-counter state `logs/signal_persist_{profile}.json` is still a **single file** (PATH UNIFICATION), but demo/live counters live in separate `env` sub-keys; saving uses a **`flock` exclusive lock + `tmp`+`os.replace` merge-on-save** (replacing only this env's sub-key, never the other leg's), so the two legs running at the same instant cannot overwrite each other's counters (the same F7 pattern as `_save_scale_out_state`).
- **Rejection rate** = `Σenforced / total rows` (this gate's basis);
- **False-kill rate / post-hoc win rate of blocked candidates** = take the `would_block=true` rows and join them to future N-bar prices offline.

Threshold: only when the false-kill rate is below the threshold and the post-hoc win rate of blocked candidates is significantly lower than that of let-through candidates may we scale up from shadow to small-size live.

### 9.2 Test Baseline
The repository has **pre-existing failing tests** (not introduced by this change). The acceptance criterion for this change is "**all new cases pass + no new failures**", and pre-existing failures must be annotated (fixed or marked as expected-failure), to avoid long-term reliance on "no new failures" as a catch-all that masks regressions.

---

## 10. Acceptance and Test Cases (Deterministic)

**A. Ranking and quota**
- A1 Scanning `EUR_USD(52)`, `GBP_JPY(61)`, `AUD_JPY(88)` in ascending order → the ranking is `AUD_JPY, GBP_JPY, EUR_USD`.
- A2 ties preserve scan order.
- A3 with `cap=1` the execution path **opens only 1** (and it is the highest-scoring one).
- A4 with `ROUTER_FLIP_EXEMPT=1`, a flip does **not consume** the quota; `OPEN` does.
- A5 when a top-ranked candidate's order fails → by default **no fill-in**.
- A6 holding `LONG USD_JPY` and `LONG EUR_JPY`, a `USD_JPY` flip to SELL is rejected and the position is not closed.
- A7 with `ROUTER_FLIP_EXEMPT=0`, `cap=1`, a full book, one flip and one rotation trigger: the flip runs and **no position is evicted**.
- A8 a flip fails and the old position remains: a new entry that conflicts with it is rejected.

**B. Exposure arbitration**
- B1 same-quote two-way signals with both switches on → keep the highest score, mark the other `CCY_DIR_CONFLICT`.
- B2 with `MAX_PER_CURRENCY=3` and three held `SHORT` JPY crosses (`EUR_JPY`, `AUD_JPY`, `USD_JPY`), a `SHORT GBP_JPY` is rejected with `CCY_BUCKET`.
- B3 when `LONG USD_JPY` already exists, `SHORT EUR_JPY` triggers `CCY_DIR_CONFLICT` (direction guard takes effect).
- B4 when a strength value is missing: the candidate is marked invalid (not treated as a neutral 0) with `STRENGTH_MISSING`. This changes the gap computation at candidate construction, not `calc_weighted_score`.
- B5 a candidate rejected by the bucket does not block a later candidate through the direction guard.
- B6 with a currency already at `MAX_PER_CURRENCY`, a flip of a held pair in that currency is not rejected with `CCY_BUCKET`.

**C. Persistence**
- C1 `MIN_SIGNAL_PERSIST_BARS=2`, `SHADOW=0`: first appearance → not selected; next cycle → selected. A flip is selected at once.
- C2 with the switch = 0 the behavior matches the old version.
- C3 `SHADOW=1`: the would-be block is recorded and the candidate is still selected.

**D. Replay / determinism**
- D1 repeated calls to `arbitrate()` with the same input produce identical output.
- D2 the audit JSONL fields are complete and allow recomputation of each candidate's final rank and reason.

---

## 11. Rollback Plan
- New behavior is controlled by env switches, defaulting to the old behavior (exception: the ranking patch). Restoring old entry caps also means restoring the script and cron arguments.
- Stages A/B/C can each be rolled back independently (`ROUTER_FLIP_EXEMPT=0`, `ROUTER_CONFLICT_KEEP_BEST=0`, `MIN_SIGNAL_PERSIST_BARS=0`).
- Rollout order: first `shadow` (record only, no blocking) → small-size `live` verification → full.
- Running the same account instance concurrently in live and demo is strictly prohibited.

---

## 12. Ruling Status / Open Questions

### 12.1 Decided (Owner ruling, 2026-12-29)
| # | Topic | Ruling | Implementation constraint |
|---|---|---|---|
| R1 | Does a flip consume the single-run quota | **No** (net zero) | see the three implementation constraints in 6.4 |
| R2 | Does `live=1` include "replacement-type" orders | **only new positions count toward the quota**, flips do not | 6.4 |
| R3 | `MIN_SIGNAL_PERSIST_BARS` prior value | **N=2**, shadow first then scale up | the two implementation points in 6.6 |
| R4 | Configuration mechanism (demo/live share the same profile) | **agree to all changes** | Section 7; the priority chain excludes the deleted run.env level |
| R5 | `HIGH_CORRELATION` | **Deferred, not this iteration** | three synchronized convergence points in the spec (enumeration / tests / shadow-log contract) |
| R6 | SL/TP space, R:R, spread in ranking | **non-goal, deferred to the next iteration** | 2.2; first add `sl_pips` / `spread` persistence |
| R7 | Is a flip subject to the direction guard | **Yes** (a flip reverses signed exposure) | 6.4; remove the old direction before evaluating |
| R8 | Persistence gate position | **moved to S2** (before arbitration/rotation/truncation); count every candidate first, then filter | Section 5 |
| R9 | Same-quote conflict handling | **no separate resolver**; the direction guard covers it; guard + bucket run in one pass | 6.2 |
| R10 | Quota switch | **delete `ROUTER_ENFORCE_CAP`, add `ROUTER_FLIP_EXEMPT`** (default 0 = old behavior) | Section 7 |
| R11 | Persistence count reset | **a missed decision cycle resets to 1** | 6.6 |
| R12 | Flips and the currency bucket / persistence gate | **exempt from both** | 6.2, 6.6 |
| R13 | Execution order | **flips, then rotation, then new entries** | Section 5 |

### 12.2 Still Pending (all have defaults; does not block development)
1. **`USE_TOP_PAIRS_ONLY` double-counting**: `gap` enters the pre-screen, the consensus vote and the `S` term. **Decision: change neither this iteration; first record `score_parts`, then evaluate.** Rationale: whether `S` is "almost non-discriminating" is unverified (at a minimum gap of 0.93, `S` still ranges from about 27 to 100); and cutting `W_S` shifts `FINAL` against the conviction thresholds and `ROTATION_DELTA` as a whole. Once the data is in, choose between Option A (down-weight `W_S`) and Option B (remove pre-screening).
2. **`ROUTER_ORDER_LEGACY` legacy-order A/B switch**: **not added by default** (for comparison, low priority).
3. **`_rank_limit` log field**: **kept by default** as audit (no longer the sole constraint).
4. **Cleaning up `fx_trade_bot.py` (legacy)**: **change only v685**; recommend also repointing the `Dockerfile` CMD to v685 (separate case).
5. **When a flip is rejected by the guard**: by default **keep the original position, neither close nor flip** (6.4); if "close without reversing" is wanted later, add a separate switch.
6. **Daily live entry limit**: since the cap is per run (live=1 can fill up to 10 positions in about 2.5h), **listed for observation**, evaluated via `score_parts`/shadow logs first; **no hard cap added this iteration**.

### 12.3 Observation Items (no code change, recorded in the shadow log)
- **FINAL cross-pair comparability**: the premise for the descending `c[0]=-FINAL` ranking to hold is that `FINAL` is comparable across pairs; if the weight methodology drifts under different regimes, the ranking is still usable but its explanatory power decreases — just record it in the shadow log for observation; this iteration does not change code.
- **Strength missing-value semantics**: this iteration does not introduce a new strength matrix; but the existing `build_top_pairs` already consumes strength values, so the document must spell out the missing-value semantics of the existing **"Top-N empty → fall back to full-pool scan"** path, to avoid incorrectly extrapolating the v0 template issue into "this system does not have that problem".

---

## Appendix A: Decision Register (Chinese-English bilingual)

| # | Decision | Choice | Status |
|---|---|---|---|
| 1 | Form | Converge existing four stages into one arbiter | Agreed |
| 2 | Full strength matrix | Not introduced | Agreed |
| 3 | Max capacity | Keep 10 | Agreed |
| 4 | Entries/run | ~~live=1, demo=3 (per run)~~ → **unified live=demo=1 (superseded by implementation, see §7 erratum)** | Superseded |
| 5 | Where | ~~Environment axis (`MAX_ENTRIES_LIVE/DEMO` + `--live`), not profile/CLI~~ → **single `MAX_ENTRIES` (CLI > run.env > default 1), not profile/CLI** | Superseded |
| 6 | Min persist | Add `MIN_SIGNAL_PERSIST_BARS` (default off, prior N=2) | Agreed |
| 7 | Flip quota | Does not consume new-entry quota; still subject to the direction guard | Agreed |
| 8 | Conflict | Keep best compatible, via the direction guard | Agreed |
| 9 | Correlation (`HIGH_CORRELATION`) | Deferred, out of scope | Agreed |
| 10 | Cost/RR in ranking | Non-goal, deferred to the next iteration | Agreed |
| 11 | `USE_TOP_PAIRS_ONLY` Double-count | No change this iteration; record `score_parts`, then choose A or B | Deferred |
