| | col1 |
| ---- |

 | col2 | col3 |
| ---------------- | ---- | ---- |
|                  |      |      |
|                  |      |      |

# Entry Arbitration — Development Summary (for Review)

| Item               | Value                                                                                                                                   |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------- |
| Version            | 1.0                                                                                                                                     |
| Date               | 2026-12-29                                                                                                                              |
| Bot entry point    | `fx_trade_bot_v685.py` (`VERSION = 685-2`)                                                                                          |
| Authoritative spec | `docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md` (v1.4, ZH) + `..._EN.md`                                                                   |
| Status             | Stages A / B / C implemented; two review-identified safety boundaries fixed; **all new switches default to the legacy behaviour** |
| Scope              | Single-run entry arbitration (candidate ranking, exposure arbitration, shortest-persistence gate) + flip safety                         |

---

## 1. Objective

Replace the ad-hoc, scan-order entry loop with an explicit, auditable pipeline so that,
within one run, the **strongest** signals are selected under a bounded single-run quota
and a bounded currency exposure — without changing concurrency capacity and while keeping
every behaviour reversible.

## 2. Decision pipeline (order is the contract)

```
S0  hard filter + candidate collection
S1  ranking                         (utils/candidate_ranking.rank_candidates)
S2  shortest-persistence gate       (Stage C · advance_persistence / persistence_gate_blocks)
S3  exposure arbitration            (Stage B · utils/entry_arbitration.arbitrate_exposure)
       · directional guard  (D1)
       · currency bucket     (B2)     — both in ONE pass
S3b flip-first execution, then re-run S3 on the ACTUAL post-flip book
S4  cross-pair rotation (only if a new-entry slot is free — rotation_slot_available)
S5  quota truncation (NEW entries only — truncate_to_cap; winner-takes-all)
S6  execute approved new entries
```

**Candidate tuple schema** (built in the bot):
`(-FINAL, FINAL, pair, oanda, direction, current, sl_price, tp_price, dec, tp_pips_eff, size_units)`
→ `c[0] == -FINAL` (ascending == FINAL descending), `c[2] == pair`, `c[3] == oanda`, `c[4] == direction`.

## 3. Deliverables (files)

| File                                                       | Change                                                                                                                                                                                                                                                               |
| ---------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `utils/entry_arbitration.py`                             | **New.** Pure helpers: `dir_sign`, `net_ccy_signs`, `flip_direction_ok`, `truncate_to_cap`, `rotation_slot_available` (Stage A); `strength_gap`, `arbitrate_exposure` (Stage B); `advance_persistence`, `persistence_gate_blocks` (Stage C). |
| `utils/candidate_ranking.py`                             | **New.** `rank_candidates` (FINAL desc), `reserve_rotation_slot`.                                                                                                                                                                                          |
| `fx_trade_bot_v685.py`                                   | Pipeline rewired to S0–S6; config switches; audit writer; Stage B/C wiring; post-flip recheck; rotation exclusion; conservative post-flip query handling.                                                                                                           |
| `tests/test_entry_arbitration.py`                        | **New.** Stage A + B + C + audit + fix cases → **21 passed**.                                                                                                                                                                                           |
| `tests/test_candidate_ranking.py`                        | **New.** Ranking + rotation slot → **3 passed**.                                                                                                                                                                                                        |
| `tests/test_flip_atomic.py`                              | Adapted to the new pipeline → **18 passed**.                                                                                                                                                                                                                  |
| `run.env`                                                | New switches; single `MAX_ENTRIES` axis.                                                                                                                                                                                                                           |
| `clear_cd_and_run.sh`                                    | Removed the stale `--max-entries 10`.                                                                                                                                                                                                                              |
| `docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md` / `..._EN.md` | v1.4 spec (superseded in one point — see §7).                                                                                                                                                                                                                      |

## 4. What each stage does

### Stage A — ranking + quota decoupling

- **Ranking** (`rank_candidates`): candidates sorted by FINAL desc (stable → ties keep scan order). Bug fix, **no switch** (rollback = `revert`, or set `MAX_ENTRIES` large).
- **Capacity vs. throttling decoupled**: `MAX_OPEN` (concurrent capacity, kept at 10, unchanged) ≠ `MAX_ENTRIES` (single-run NEW-entry quota).
- **Quota truncation** (`truncate_to_cap`): `min(remaining quota, free MAX_OPEN slots)`, NEW entries only. Winner-takes-all — no back-fill from a weaker candidate.
- **Rotation slot** (`rotation_slot_available`): rotate only when a new entry can still be placed.
- **Flip semantics**: a flip does not consume the single-run quota when `ROUTER_FLIP_EXEMPT=1` (default 0 = old behaviour), but must still pass the direction guard.

### Stage B — exposure arbitration convergence (D3 fix)

- `arbitrate_exposure` runs the **directional guard (D1)** and the **currency bucket (B2)** in **one pass**:
  - a candidate is checked against **both** rules *before* any running total is mutated → a candidate dropped by either rule can never block a later one (**B5**);
  - held instruments (flips/duplicates) are skipped entirely → a flip is never rejected by its own currency bucket (**B6**);
  - missing strength is **not** treated as a neutral 0 → the candidate is dropped as `STRENGTH_MISSING` via `strength_gap` (**B4**).
- `ROUTER_CONFLICT_KEEP_BEST=1` (with `CCY_DIR_GUARD>0`) skips the legacy "clear the whole quote group" (`QUOTE_DIR_CONFLICT`) and lets the guard keep the best of each group (**B1**). Default 0 = legacy group-clear.
- Called twice: once in **S3** (pre-flip) and again in **S3b** on the post-flip book (design §6.4 constraint 3).

### Stage C — shortest-persistence gate (S2)

- `MIN_SIGNAL_PERSIST_BARS=0` → gate off (default = legacy, fully reversible).
- Same pair + same direction must appear in **N consecutive decision cycles** to open.
- Flip exempt; a missed/skipped cycle resets the counter to 1 (`advance_persistence`, R11); re-observing the same cycle does not double-count.
- `MIN_SIGNAL_PERSIST_SHADOW=1` (default) → would-be rejections are **recorded but not enforced** (shadow rollout).
- State persisted to a JSON file (atomic write); counters are env-agnostic (see §7).

## 5. Review-driven safety fixes

**F1 — A just-flipped pair could be evicted by the same run's rotation.**
The S4 "evict weakest" pick drew from the full `held_scores`. Fix: a `flipped_this_run` set is recorded at each successful flip-close, and the S4 pick now draws from a filtered pool (`_rot_pool`) that excludes just-flipped pairs and pairs no longer on the book (design §6.3).

**F2 — A post-flip position-query exception was treated as "closed".**
On a failed/reduced reverse order the bot re-queried the position; an exception was folded into `_is_open_now = False`, removing the pair from exposure state — so a later new candidate could pass the exposure check on a stale snapshot. Fix: a `_query_ok` flag; on a query exception the bot **conservatively keeps the original position on the book** (original direction via `_restore_spec`) and logs a warning, so S3/S5/S6 reject conflicting new entries (design §6.4 constraint 3).

## 6. Configuration reference

Two columns are kept **separate on purpose** (review 2026-12-29): the **code
default** (what the bot does with no `run.env`) is not the same as the **effective
value now** (what the checked-in `run.env` sets). They differ for
`MAX_PER_CURRENCY` and `CCY_DIR_GUARD`.

| Key                           | Code default                         | Effective now (`run.env`) | Effect / reversibility                                                                                                                                                                                                                       |
| ----------------------------- | ------------------------------------ | ------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `MAX_ENTRIES`                 | **1**                                | 1 (unset -> default)      | Single-run NEW-entry quota. Priority: CLI `-m/--max-entries` > `run.env MAX_ENTRIES` > default 1. The profile `MAX_ENTRIES_THIS_RUN` axis is **not consulted** (see §7). **Never falls back to `MAX_OPEN`.**                            |
| `MAX_OPEN`                    | **profile base 6**                   | **10**                    | Concurrent capacity (unchanged). Priority: CLI > `run.env MAX_OPEN` > profile base. Also subject to **dynamic adjustment**: `MAX_OPEN_DYNAMIC` defaults ON for profiles 2/3, reducing `base-2` in wide/extreme volatility tiers.         |
| `MAX_PER_CURRENCY`            | **0 (off / unlimited)**              | **3**                     | `0` = no per-currency cap; `>0` caps net units per currency.                                                                                                                                                                               |
| `CCY_DIR_GUARD`               | **0 (off)**                          | **1**                     | `0` disables the directional currency guard; `>0` enables it.                                                                                                                                                                                |
| `ROUTER_FLIP_EXEMPT`          | 0                                    | **1**                     | `1` = flips exempt from the single-run quota; `0` = old behaviour.                                                                                                                                                                            |
| `ROUTER_CONFLICT_KEEP_BEST`   | 0                                    | 0                         | `1` = guard keeps the best of a same-quote group instead of clearing the group.                                                                                                                                                                |
| `MIN_SIGNAL_PERSIST_BARS`     | 0                                    | **2**                     | `0` = gate off (legacy). `>0` enables the N-cycle persistence gate.                                                                                                                                                                           |
| `MIN_SIGNAL_PERSIST_SHADOW`   | 1                                    | **0**                     | With N>0: `1` = shadow only, `0` = real blocking. Current live setting is **real blocking**.                                                                                                                                                 |

**Config priority invariant:** `CLI > run.env > config profile > code default`.

**`0` is not uniformly "unset" — the semantics differ per key:**

- `MAX_ENTRIES = 0` / negative → *unset* → falls through to the code default (1);
- `MAX_PER_CURRENCY = 0` → *cap disabled* (unlimited);
- `CCY_DIR_GUARD = 0` → *guard off*;
- `MIN_SIGNAL_PERSIST_BARS = 0` → *gate off*.

**Reversibility:** every new behaviour defaults to the old one. Bug fixes (ranking,
quota truncation) carry no switch (rollback = `revert`).

## 7. Deviations / decisions

1. **demo/live unified — quota frozen at 1 (this revision).** Per instruction, the
   entry logic no longer branches on `--live`:
   - The former `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO` axis is **removed**; a single
     `MAX_ENTRIES` axis applies to both. Priority: `CLI -m/--max-entries` >
     `run.env MAX_ENTRIES` > default **1**.
   - **Unified value = 1** (conservative — review decision 2026-12-29). The profile
     `MAX_ENTRIES_THIS_RUN` (=3) is **not consulted**, so LIVE and DEMO share one value
     instead of the old LIVE=1 / DEMO=3 split. (An earlier draft of this revision fell
     back to the profile value 3, which would have silently raised the LIVE cap from 1
     to 3; corrected here.)
   - Arbitration artifact filenames drop the environment suffix:
     `logs/entry_arbitration_{profile}.jsonl`, `logs/signal_persist_{profile}.json`.
   - **Unchanged:** the `--live` flag still selects the broker *account/endpoint*; only
     the *decision logic* is unified. This supersedes design §7.0–§7.2 (the
     `MAX_ENTRIES_LIVE` / `MAX_ENTRIES_DEMO` env axis and its priority).
2. **Audit completeness (`NET_EXPOSURE_COUNTERFACTUAL`).** The audit row emits `net_exposure_after` — the net
   signed currency exposure **if the candidate were accepted, relative to the PRE-run
   book** (a held-pair flip replaces its own pre-run leg first) — plus `quote_ts_ms`
   (local capture time, not a quote-source timestamp) and the full §8 field set.
   - **Corrected 2026-12-29:** the value is now computed from a **pre-run snapshot**.
     The earlier version based it on the *post-run* book and then re-added the
     candidate; because this-run NEW entries do not register their direction,
     `net_ccy_signs` silently dropped them from the base, so the figure was neither the
     true post-run exposure nor an independent per-candidate counterfactual. The
     pre-run base fixes both and makes each row independent.
   - `quote_ts_ms` is now populated, but its semantics are narrow: the live path writes
     local `time.time()`, and the fallback uses the last data-row DatetimeIndex. It
     does **not** provide market-snapshot alignment evidence across pairs.

## 8. Audit / observability

One JSONL row per candidate at `logs/entry_arbitration_{profile}.jsonl`, fields:
`ts, snapshot_run_id, pair, oanda, direction, final, rank, base_ccy, quote_ccy, net_exposure_after, decision, reject_reason, sl_pips, spread, score_parts(S,R,G,A,X,M), was_flip, counts_toward_cap, quote_ts_ms, order_result`.

## 9. Test evidence

| Check                                                   | Result                                                                                                                               |
| ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `python -m py_compile` (bot + `utils/`)             | pass                                                                                                                                 |
| `git diff --check`                                    | clean                                                                                                                                |
| `tests/test_entry_arbitration.py`                     | **31 passed**                                                                                                                  |
| `tests/test_candidate_ranking.py`                     | **3 passed**                                                                                                                   |
| `tests/test_flip_atomic.py`                           | **18 passed**                                                                                                                  |
| Full suite (`tests/`, excl. `test_risk_control.py`) | **32 failed, 521 passed** — baseline **32 failed, 515 passed** → **no new failures** (the +6 are the Stage F scenarios) |

Notes:

- The 32 failures are pre-existing and unrelated (unified-profiles / dry-run-gate / p3t13 / range-detector / config-resolution / …).
- `tests/test_risk_control.py` cannot be collected in this environment (`ModuleNotFoundError: risk_control_v1_1`) — pre-existing; excluded from the full-suite run.
- **Stage F (2026-12-30)**: the flip-safety + audit scenarios are now **behaviour-level** (not source/AST). The four inline pieces of `main()` were extracted into pure seams and driven through a fake-broker orchestrator; +6 net tests in `tests/test_entry_arbitration.py` (21 → 31).
- The Stage C shadow/engagement path and the rotation path have **no live run in the reviewed logs yet**, so they are code-verified but not yet observed in production.

## 10. Known limitations / not addressed

- **TP trigger geometry** is untouched (as flagged in review): the low TP-trigger rate still needs a separate pass.
- Rotation and the Stage C gate need a **real-run observation** window (metrics: block rate, post-hoc win rate of blocked candidates) before scaling from shadow to enforce.
- The two safety fixes (`ROTATION_AFTER_FLIP` / `POST_FLIP_QUERY_FAILURE`) **and**
  the `net_exposure_after` audit fix (`NET_EXPOSURE_COUNTERFACTUAL`) are **now
  behaviour-level** (Stage F, 2026-12-30) — **`source-assertion only` is down to
  zero**. The four inline pieces of `main()` were extracted into pure seams
  (`split_flip_and_new_candidates`, `reconcile_post_flip_book`,
  `rotation_evict_pool`, `net_exposure_counterfactual`) in
  `utils/entry_arbitration.py` and wired back into the bot; tests drive the
  **shipped** functions through a fake-broker orchestrator (`_run_flip_stage`) rather
  than duplicating the logic. The bot itself still cannot be imported (config/API side
  effects), so a thin wiring AST assertion (`test_stage_f_bot_calls_extracted_seams`)
  pins `main()` to those seams to prevent test/implementation drift.
- `quote_ts_ms` is now populated, but it is **local capture time**, not a
  quote-source timestamp; it still provides no cross-pair market-snapshot alignment
  evidence.

## 11. Rollback

- Any new switch → set to its default (off / legacy) or delete the line in `run.env`.
- Ranking / truncation bug fixes → `git revert` (or set `MAX_ENTRIES` large).
- To stop persisting Stage C state → set `MIN_SIGNAL_PERSIST_BARS=0` (no file is written).

---

### Review checklist

- [ ] Confirm the **demo/live unification** (§7.1) is intended at the conservative value **1** for both legs (profile `MAX_ENTRIES_THIS_RUN` no longer consulted), and that `--live` still selecting the account is expected.
- [ ] Confirm `net_exposure_after` is now a **pre-run per-candidate counterfactual** (§7.2).
- [ ] Confirm the **audit** field set (§8) is sufficient for D2.
- [ ] Confirm the two **safety fixes** (§5) match the reported symptoms.
- [ ] Note that F1/F2/D2 remain **source-assertion-covered only** (§10).
- [ ] Agree the **shadow-first rollout** (§9 / §10) for Stage C.
