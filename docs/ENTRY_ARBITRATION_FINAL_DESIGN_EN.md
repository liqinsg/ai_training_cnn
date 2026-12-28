> **English translation of `ENTRY_ARBITRATION_FINAL_DESIGN.md` v1.1 — provided for external review (Claude). In case of any discrepancy, the Chinese source is authoritative.**

# Single-Run Entry Arbitration (Entry Arbitration) Final Design and Development Document

| Item | Content |
|---|---|
| Version | v1.1 (most rulings confirmed; to be finalized after the `USE_TOP_PAIRS_ONLY` approach is decided) |
| Date | 2026-12-29 |
| Status | **DRAFT — pending external review of the English version (Claude) + finalization after the remaining approach is decided; do not begin coding before finalization** |
| Applies to entry point | `fx_trade_bot_v685.py` (the only live entry point); `config_profile.json`; `run.env`; `utils/` |
| Related documents | `Multi_pair_portfolio_router_v0.md`, `Multi_Pair_Portfolio_Router_Implementation_Spec.md`, `review_multi_pair_entry_selection.md`, `candidate-ranking-fix.patch` |

> Principle: **documentation first, minimal scope, reversible behavior, auditable**. Any newly added logic must have a corresponding env switch (default off or equal to the old behavior), with one-click rollback.

---

## 1. Background and Problem Definition

The current entry decision logic in `fx_trade_bot_v685.py` already has the rudiments of "scan multiple pairs → compute score (`FINAL`) → rank → place orders in sequence", but it **lacks a unified, bounded, auditable final arbitration layer**. Specific defects (all verified in code):

| No. | Defect | Location | Consequence |
|---|---|---|---|
| D1 | Execution loop does not consume `_rank_limit` | Computed at `fx_trade_bot_v685.py:4533`, loop at `:4604` iterates the full set with no `break` | The `FINAL` ranking only affects "which few to open first", not "how many to open"; almost the full quota is opened each run |
| D2 | Candidates executed in scan order | Loop at `:4604` follows `all_candidates` list order | `MAX_OPEN/MAX_ENTRIES` may let weak signals take slots first |
| D3 | Currency conflict "whole-group clear" | `:4327-4359` | When two-way signals appear in the same quote group, both strong and weak candidates are discarded together, without keeping the highest-scoring compatible one |
| D4 | Single-run quota pushed to 10 by run.env | `run.env:56` `MAX_ENTRIES=10` overrides the profile's 3 | Conflicts with the "select-best / throttle" goal |

> Note: The review report's statement that "existing positions are not included in exposure arbitration" is **partially valid / partially outdated in the current version** — the B2 currency bucket (`:4367`) and the D1 direction guard (`:4397`) **do read positions**, but both are **off by default**, and only do "counting / direction" work, **without using `risk_usd` as a monetary cap**.

**Core proposition**: **Converge the existing four serial stages (conflict / B2 / D1 / rotation) into a single arbitration entry point**, and make the execution path **truly open only approved candidates, with the count hard-constrained by the single-run quota**.

---

## 2. Goals and Non-Goals

### 2.1 Goals
1. **Single arbitration entry point**: after `all_candidates` is built → one pure function performs ranking + exposure arbitration + quota truncation, returning `(approved, rejected_with_reason, audit)`.
2. **Decouple capacity from throttling**: `MAX_OPEN` (concurrent capacity, kept at 10, unchanged) ≠ `MAX_ENTRIES` (single-run new-entry quota).
3. **Environment-based quota**: `live(profile 3) = 1`, `demo(profile 1/2) = 1~3`, controlled **statically by profile**, not passed on the CLI.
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
- **Tests must use the real 11-element schema**: the patch test used a 5-element pseudo-tuple (which passed using only `c[0]`/`c[3]`), but the real tuple has 11 fields, posing a schema-drift risk; this unit test must construct a real 11-element tuple.

> **LIVE entry point confirmation (shell scripts verified)**: the only entry point for both live and demo is **`fx_trade_bot_v685.py`** (`clear_cd_and_run.sh:26`, `launch_dual_bot.sh:79`, `launch_fcv2_demo.sh:18`). `fx_trade_bot.py` is **legacy and not on the runtime path**. Therefore all changes and acceptance criteria in this document are **based solely on v685**; the patch touching both files is redundant — when implementing, change only v685 (to avoid editing dead code).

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
| `MAX_ENTRIES` | profile `MAX_ENTRIES_THIS_RUN`=3 | **10** | single-run new-entry quota (**to be changed this time**) |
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

---

## 4. Target Architecture

### 4.1 Layering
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

### 4.2 Data Flow
```
signal_eval_pairs ──► all_candidates ──► arbitrate() ──► approved（有界）
                                              │
                                              └──► audit（每候选入选/淘汰原因，落日志/JSONL）
approved ──► exec loop（Top-K 硬约束，flip 不占新名额）──► open_oanda_order()
```

---

## 5. Decision Pipeline (Authoritative Order)

> The order is the contract; inserting a "partial" filter anywhere else is prohibited.

| Step | Name | Input | Output | Current state |
|---|---|---|---|---|
| S0 | Candidate collection | per-pair features | `all_candidates` | existing `:3577+` |
| S1 | Ranking | `all_candidates` | descending by `FINAL` (stable, ties keep scan order) | added by patch |
| S2 | Single-pair hard filter | — | data / whitelist / cooldown / already-held | existing `:3588-3644` |
| S3 | Currency exposure arbitration | candidates + positions | de-duplicated candidates | **merges D3+B2+D1** |
| S4 | Rotation | when full | close the weakest position, slot assigned to the triggerer | existing `:4465-4529`, reworked |
| S5 | Quota truncation | candidates | `approved` (length ≤ cap) | **new** |
| S6 | Minimum persistence gate | candidates | filter out candidates that have not reached the age | **new (default off)** |
| S7 | Execution | `approved` | place orders | existing `:4604`, reworked to iterate only approved |

---

## 6. Rule Details

### 6.1 Ranking (S1)
- Rule: `sorted(candidates, key=lambda c: c[0])` (`c[0]=-FINAL` ascending = FINAL descending).
- Stability: Python `sorted` is stable, **ties preserve scan order** (reproducible).
- Based on the patch `utils/candidate_ranking.py::rank_candidates`.

### 6.2 Currency Exposure Arbitration (S3) — Focus of This Iteration
**Unified into three stages: "conflict resolution first, then count cap, then direction guard", all preserving the highest-scoring compatible candidate.**

**(a) Same-quote conflict (replaces D3 "whole-group clear")**
- Old behavior: when both `BUY`/`SELL` appear in the same quote group → the whole group is deleted.
- New behavior: for **opposite-direction** candidates within the same quote group, **keep the one with the highest `FINAL`**, mark the rest `REJECTED: QUOTE_DIR_CONFLICT`. Only when a direction within the group has **no** candidate that can pass subsequent validation does the whole group yield.

**(b) Currency bucket count cap (B2, direction-agnostic)**
- Count = occurrences of held currencies + candidates already accepted this run; if the same pair is already held it is not counted again (a flip does not increase exposure).
- Accept candidates one by one in descending `FINAL`; after acceptance, if any currency count `> MAX_PER_CURRENCY` → mark `REJECTED: CCY_BUCKET`.

**(c) Direction guard (D1, direction-aware)**
- Based on the signed net exposure of base/quote: if a candidate's direction on some shared currency is opposite to the existing net exposure → mark `REJECTED: CCY_DIR_CONFLICT` (held currencies with unknown direction are conservatively treated as a conflict).
- Priority: **direction conflict > count cap > same-quote conflict** (the stricter one is evaluated first, to avoid ambiguity).

> All three stages **include existing positions** and **candidates already accepted this run** (eliminating the "this-run-only" bias).

### 6.3 Rotation Slot Ownership (S4)
- Trigger condition (unchanged): `MAX_OPEN` is full, there exists an unheld candidate with `FINAL ≥ weakest holding FINAL + ROTATION_DELTA`, held ≥ `ROTATION_MIN_HOLD_BARS`, not deep-loss exempt.
- **Slot ownership**: the released slot goes **only to the candidate that triggered the rotation** (`reserve_rotation_slot`), while removing this run's candidates for the swapped-out pair; flip candidates for existing positions are kept behind the triggerer (they do not consume a new quota). Purpose: prevent a weak candidate from "snapping up the slot" after the triggerer's order fails.

### 6.4 Flip Quota Semantics (**Decided: does not consume new-entry quota**)

**Mechanism explanation (why it does not consume)**
- A flip is a **one-to-one reversal** of "close first, then open": after closing `USD_JPY LONG`, immediately open `USD_JPY SHORT`. For the portfolio, **the set and count of currencies are unchanged** (the exposure direction flips but the net structure stays the same), so it is fundamentally **not "adding a new position"** and should not consume the `MAX_ENTRIES` single-run new-entry quota.
- If flips were counted against the quota, two side effects would arise: ① with `live cap=1`, a single flip would consume the round's **only quota**, squeezing out genuine new signals; ② a flip is a **risk-handling action** (actively reversing on trend reversal), and putting it into the same quota pool competing with "selecting the best new position" would throttle risk-control actions — contrary to the original intent of "prioritize risk control during trend reversals".
- Relationship with `MAX_OPEN`: a flip is "one in, one out" occupying one slot, naturally not violating capacity ([`_flip_exec_plan` already accounts for the released slot using `open_pos_count - 1`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2537)).

**Current defects (to fix)**
- `:4761` / `:4778` perform `entries_this_run += 1` **indiscriminately** on `_action` → FLIP also increments it.
- The `max_entries` gate in `_flip_exec_plan()` ([`:2540`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L2540)) currently also returns SKIP for FLIP.
- Consequence: flips crowd out new-entry quota; with `live cap=1` no new position can be opened in that run.

**Target semantics (decided, with three implementation constraints)**
1. **The gate applies only to OPEN**: change the `max_entries` gate to evaluate only `_action == "OPEN"`; FLIP is **not** SKIPed because of it (the `MAX_OPEN` gate is retained, and it still goes through `_flip_exec_plan`'s "**confirm the reversing order is executable first, then close**" protection, preventing a naked short).
2. **Separate counting**: add `flip_count_this_run` (**pure audit, does not participate in any cap**); change [`:4761`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4761)/[`:4778`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4778) to increment it; [`:4700`](file:///home/ubuntu/projects/ai_training_cnn/fx_trade_bot_v685.py#L4700) keeps incrementing `entries_this_run`. The cap check only looks at `entries_this_run >= cap`; a flip is **never blocked by the cap**.
3. **Same-run ordering + churn warning**: process **FLIP before OPEN** within a run (risk-control actions are not crowded out by new-position selection); multiple FLIPs within a run have **no hard cap** (`FLIP_LOCK_HOURS=2` already throttles across runs), but the log prints a `flip_count` **count warning** to help detect churn during choppy periods.
- Audit fields `was_flip` / `counts_toward_cap` are persisted (see Section 8), for post-hoc verification of whether the exemption is abused.

### 6.5 Single-Run Quota (S5)
- `cap = MAX_ENTRIES if MAX_ENTRIES > 0 else MAX_OPEN`.
- `approved = de-duplicated candidates[:cap]` (**hard truncation**; the execution loop iterates only `approved`).
- **Failure visibility (mandatory)**: if the top-ranked order fails, it must record `reason = ORDER_FAILED`, leave this run's quota **empty**, and emit a **Telegram / log warning** — it must not silently consume a round's quota with no action.
- Fill-in rule (explicit): by default, truncated candidates are **not allowed** to fill in after a higher-scoring candidate's order fails (**winner-take-all**, avoiding "silent degradation"). If fill-in is enabled in the future, add a separate `ALLOW_FILL_IN=False` (**default off**), **not mixed into the cap logic**.

### 6.6 Minimum Persistence Gate (S6, default off)
- Add env `MIN_SIGNAL_PERSIST_BARS` (integer, default `0`=off).
- Semantics: each candidate must repeatedly appear within **N consecutive decision cycles** (same pair, same direction) before a position can be opened. The count is persisted to `logs/signal_persist_{profile}_{env}.json` (the provider reuses the existing state-file style, avoiding new local state files).
- Distinction from existing mechanisms (three boundaries, mutually non-substitutable): this gate is the **pre-entry "signal age"**; `ROTATION_MIN_HOLD_BARS=8` is **eviction-side holding protection**; `set_cooldown`/post-exit lock is **post-hoc** cooldown.
- **Prior value (agreed)**: `N=2` (2×15m=30min confirmation window); first `shadow`-record without blocking.
- **Implementation point 1 (persistence)**: the count **must be persisted to a state file** (following the `cooldown_state.json` approach), with the key containing **pair + direction**; a missed cron run/restart **must not zero it out or accumulate incorrectly**.
- **Implementation point 2 (accumulate samples in shadow first)**: during the shadow phase, **only record the count, do not block**; after accumulating enough samples (suggested **≥20 candidates blocked by the gate** compared against subsequent price action), then enable the default value.

### 6.7 Retained Items (unchanged)
- `USE_TOP_PAIRS_ONLY` pre-screening: **retained**, but logs and audit must explicitly note "the candidate pool is the Top-N pre-screened subset, not the whole market". Whether to switch to the full pool is a separate case.
- `watchdog` / `MAX_HOLD_BARS=0` / scale-out: unchanged.

---

## 7. Configuration Matrix

### 7.0 Key correction: demo/live share the same profile

Verify `launch_dual_bot.sh:123-131`: **the demo and live legs use the same `-p <PROFILE>`, with only the live leg adding `--live`**. Therefore:

> **"demo=3, live=1" cannot be expressed with a profile-level `MAX_ENTRIES_THIS_RUN`** (the same profile is shared by both legs), nor can it be expressed with run.env alone (also shared).

→ Must be distinguished by the **environment axis (the `--live` flag)**. Approach: add two environment scalars `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO`, selected by `--live`.

### 7.1 Changed Items
| Item | Old | New | Scope | Rollback |
|---|---|---|---|---|
| `run.env:MAX_ENTRIES` | `10` | **delete this line** | global | restore the line |
| `run.env:MAX_ENTRIES_LIVE` (new) | — | **1** | live leg | delete the line |
| `run.env:MAX_ENTRIES_DEMO` (new) | — | **3** | demo leg | delete the line |
| `clear_cd_and_run.sh`'s `--max-entries 10` | 10 | **delete this argument** | script | restore |
| `MIN_SIGNAL_PERSIST_BARS` (new) | — | `0` (off) | global | set to 0 |
| `ROUTER_ENFORCE_CAP` (new) | — | `0` (off = old behavior, loop does not truncate) | global | set to 0 |

> **Why delete `MAX_ENTRIES` from run.env**: it bumps the profile's 3 to 10, which is the root cause of D4.
> **Why delete `clear_cd_and_run.sh`'s `--max-entries 10`**: CLI has the highest priority, and this argument in the script would **again** override it to 10; if it is not changed, all the preceding profile/env settings would be invalidated.
> **Why live=1**: `live` (`--live`, account `-003`) lets through only 1 new position per run (strict Top-1); `demo` allows 3 for observation and stress testing.

### 7.2 Priority (revised)
```
MAX_ENTRIES:  CLI(-m) > (MAX_ENTRIES_LIVE(=1) if --live else MAX_ENTRIES_DEMO(=3)) > MAX_OPEN
MIN_SIGNAL_PERSIST_BARS:  run.env > config profile > 默认 0
ROUTER_ENFORCE_CAP:       run.env > 默认 0
```

### 7.3 Startup Log Requirements (troubleshootability)
At startup, the **effective value + source** of every quota-related quantity must be printed together (existing `MAX_OPEN`/`MIN_GAP` already do this; after `MAX_ENTRIES` is extended to `MAX_ENTRIES_LIVE/DEMO` it must be handled the same way), to avoid using the wrong config as the basis during troubleshooting:
```
🔢 MAX_ENTRIES: <值> (source: <CLI -m | MAX_ENTRIES_LIVE | MAX_ENTRIES_DEMO | MAX_OPEN>)
```

> **dry-run check**: after switching the `--live` axis, confirm that **DEMO=3 under `DRY_RUN=1` produces no real order side effects** (only prints the command, does not place orders).

---

## 8. Audit Fields

One JSONL line per candidate (`logs/entry_arbitration_{profile}_{env}.jsonl`), fields:

| Field | Description |
|---|---|
| `ts` / `snapshot_run_id` | time / current run ID |
| `pair` / `oanda` / `direction` | identity |
| `final` | original `FINAL` |
| `rank` | S1 ranking position |
| `base_ccy` / `quote_ccy` | currency split |
| `net_exposure_after` | if accepted, the multi-currency net exposure after acceptance |
| `decision` | `APPROVED` / `REJECTED` |
| `reject_reason` | `QUOTE_DIR_CONFLICT` / `CCY_BUCKET` / `CCY_DIR_CONFLICT` / `QUOTA_EXCEEDED` / `PERSIST_BARS_NOT_MET` / `STALE_GAP...` etc. |
| `was_flip` | whether it is a flip (for cap-semantics verification) |
| `counts_toward_cap` | whether it counts toward the single-run quota |
| `quote_ts_ms` | quote timestamp (reserved for future snapshot alignment) |
| `order_result` | `OK` / `FAILED` / `DRY_RUN` / `SKIP` (filled back at execution) |

---

## 9. Development Stages and Acceptance

### Stage A — Ranking and Quota Semantics (minimal reversible step)
| Item | Content |
|---|---|
| Changes | land the patch `rank_candidates` + `reserve_rotation_slot`; change the execution loop to iterate only `approved`; `entries_this_run` increments only on OPEN |
| Files | `utils/entry_arbitration.py` (or reuse the patch's `utils/candidate_ranking.py`), `fx_trade_bot_v685.py`, `tests/` |
| Switch | `ROUTER_ENFORCE_CAP` (default 0 = old behavior) |
| Acceptance | see A1-A5 in 10 |

### Stage B — Exposure Arbitration Convergence (D3 fix)
| Item | Content |
|---|---|
| Changes | `resolve_quote_conflicts` replaces "whole-group clear"; B2/D1 migrate into the pure core, semantics unchanged |
| Switch | reuse `MAX_PER_CURRENCY` / `CCY_DIR_GUARD`; add `ROUTER_CONFLICT_KEEP_BEST` (default 0 = old whole-group clear) |
| Acceptance | see B1-B4 in 10 |

### Stage C — Minimum Persistence and Observation
| Item | Content |
|---|---|
| Changes | `MIN_SIGNAL_PERSIST_BARS` gate (shadow first); audit JSONL persistence |
| Switch | `MIN_SIGNAL_PERSIST_BARS` (default 0) |
| Acceptance | see C1-C2 in 10 |

### 9.1 Shadow-Mode Metrics (prerequisite threshold for scaling up)
Merely "producing comparison logs" is not enough to judge good or bad; metrics must be defined before scaling up:
- **Rejection rate** = `REJECTED / (APPROVED + REJECTED)`;
- **post-hoc win rate of blocked candidates** (look back at the future N-bar price/FINAL to judge whether blocking was "right");
- **False-kill rate** (proportion blocked but post-hoc winners) — especially B2/D1 may wrongly block new positions during choppy periods;
- **Flip-exemption impact** = the difference in the number of new entries let through with the flip exemption on/off.

Threshold: only when the false-kill rate is below the threshold and the post-hoc win rate of blocked candidates is significantly lower than that of let-through candidates may we scale up from shadow to small-size live.

### 9.2 Test Baseline
The repository has **pre-existing failing tests** (not introduced by this change). The acceptance criterion for this change is "**all new cases pass + no new failures**", and pre-existing failures must be annotated (fixed or marked as expected-failure), to avoid long-term reliance on "no new failures" as a catch-all that masks regressions.

---

## 10. Acceptance and Test Cases (Deterministic)

**A. Ranking and quota**
- A1 Scanning `EUR_USD(52)`, `GBP_JPY(61)`, `AUD_JPY(88)` in ascending order → the ranking is `AUD_JPY, GBP_JPY, EUR_USD`.
- A2 ties preserve scan order.
- A3 with `cap=1` the execution path **opens only 1** (and it is the highest-scoring one).
- A4 a flip candidate does **not consume** the `MAX_ENTRIES` quota; `OPEN` does.
- A5 when a top-ranked candidate's order fails → by default **no fill-in** (the `approved` list is already truncated).

**B. Exposure arbitration**
- B1 same-quote two-way signals → keep the highest score, mark the rest `QUOTE_DIR_CONFLICT`.
- B2 when `SHORT EUR_JPY` already exists, a same-run `SHORT GBP_JPY` triggers `CCY_BUCKET` and is blocked (`MAX_PER_CURRENCY` takes effect).
- B3 when `LONG USD_JPY` already exists, `SHORT EUR_JPY` triggers `CCY_DIR_CONFLICT` (direction guard takes effect).
- B4 when the strength value is missing: the candidate is marked invalid (not treated as a neutral 0), and a `reject_reason` is recorded.

**C. Persistence**
- C1 `MIN_SIGNAL_PERSIST_BARS=2`: first appearance in run 1 → not selected; reappearance in run 2 → selected.
- C2 with the switch = 0 the behavior matches the old version.

**D. Replay / determinism**
- D1 repeated calls to `arbitrate()` with the same input produce identical output.
- D2 the audit JSONL fields are complete and allow recomputation of each candidate's final rank and reason.

---

## 11. Rollback Plan
- All new behavior is controlled by env switches, defaulting to the old behavior; rollback requires only the single `run.env` file.
- Stages A/B/C can each be rolled back independently (`ROUTER_ENFORCE_CAP=0`, `ROUTER_CONFLICT_KEEP_BEST=0`, `MIN_SIGNAL_PERSIST_BARS=0`).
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

### 12.2 Still Pending
1. **`USE_TOP_PAIRS_ONLY` double-counting of weight**: `gap` simultaneously enters ① the `build_top_pairs()` hard threshold (sorted by `gap_abs`) ② the consensus vote `strength_dir` ③ the FINAL term `S=|gap|/3.5×100×W_S`; within the pre-screened pool the gap has already been compressed into the same range by `min_gap`, so `S` has very low discriminative power yet still carries weight. **Recommended option A**: keep the pre-screening, set `W_S` to 0 or halve it in FINAL (`S` serves only as a threshold, not a discriminative term); the weight change goes behind a `run.env` switch that can default back to the old behavior. Alternative option B: remove pre-screening entirely, first empirically measure the full-pool fetch/scoring cost before switching. Whichever is chosen, the "note that it is not the whole market" in 6.7 must be retained.
2. **`ROUTER_ORDER_LEGACY` legacy-order A/B switch**: whether to add one (for comparing new vs. old order). Low priority.
3. **`_rank_limit` log field**: whether to keep it (as audit, no longer as the sole constraint).
4. **Whether to clean up `fx_trade_bot.py` (legacy)**: recommend **changing only v685**, ignoring the old file.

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
| 4 | Entries/run | live=1, demo=3 | Agreed |
| 5 | Where | Environment axis (`MAX_ENTRIES_LIVE/DEMO` + `--live`), not profile/CLI | Agreed |
| 6 | Min persist | Add `MIN_SIGNAL_PERSIST_BARS` (default off, prior N=2) | Agreed |
| 7 | Flip quota | Does not consume new-entry quota | Agreed |
| 8 | Conflict | Keep best compatible | Agreed |
| 9 | Correlation (`HIGH_CORRELATION`) | Deferred, out of scope | Agreed |
| 10 | Cost/RR in ranking | Non-goal, deferred to the next iteration | Agreed |
| 11 | `USE_TOP_PAIRS_ONLY` Double-count | Option A (keep pre-screening + downweight S in FINAL) / B | Pending |
