"""Stage A — single-run entry-arbitration acceptance cases
(docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md §10).

Deterministic cases the Stage A code must satisfy:

  * A3 — ``cap=1`` opens exactly one candidate, the highest FINAL.
  * A4 — ROUTER_FLIP_EXEMPT=1: a flip never consumes the run quota; an OPEN does.
  * A5 — winner-takes-all: a failed top order is never back-filled.
  * A6 — a flip that would invert a shared-currency exposure is refused and the
         owned position is NOT touched.
  * A7 — ROUTER_FLIP_EXEMPT=0: the flip consumes the cap, so rotation finds no
         slot and no held position is closed for nothing.
  * A8 — after a FAILED flip the original position is still open, so a
         conflicting new entry is refused (exposure re-checked on the real book).

Plus the three fixes the pre-Stage-A review required: rotation must not close a
position for nothing (fix 2); a failed flip must be handled by re-checking the
real book (fix 3); a flip must be exempt from its own currency bucket (fix 5).

Everything here is hermetic: the pure helpers in ``utils/entry_arbitration.py``
are imported directly, and the bot-side ``_flip_exec_plan`` is extracted from the
source via AST so the test never imports the bot (which fires config/API side
effects).

Stage B (设计 §10 B1–B6) folds the currency bucket (B2) and the directional guard
(D1) into ONE traversal (``arbitrate_exposure``): B1 keeps the best of a
same-quote group; B2/B3 reject on bucket/guard; B4 turns a missing strength into
``STRENGTH_MISSING`` (never a neutral 0); B5 never lets a rejected candidate block
a later one; B6 exempts a held pair's own flip from its currency bucket.

Stage C (设计 §10 C1–C3) adds the shortest-persistence gate (S2): C1 requires N
consecutive cycles (and exempts flips); C2 leaves legacy behaviour untouched when
the switch is 0; C3 records would-be rejections in shadow mode without blocking.

Stage F (design §4/§6) replaces the source/AST assertions for the flip safety
fixes with behaviour-level orchestration scenarios. The four inline pieces of
``main()`` that those scenarios exercise are extracted into pure module-level
seams (``split_flip_and_new_candidates``, ``reconcile_post_flip_book``,
``rotation_evict_pool``, ``net_exposure_counterfactual``) so the tests drive the
SHIPPED functions through ``_run_flip_stage`` — a miniature orchestrator that
mirrors ``main()`` :5047-5260 step for step against a fake broker. Wiring
assertions at the bottom prove ``main()`` still calls those same seams at those
points, so the harness exercises the real call chain, not a copy.

Run:  python -m pytest tests/test_entry_arbitration.py -q
"""

import ast
import fcntl
import json
import logging
import os
from enum import Enum
from pathlib import Path

from utils.candidate_ranking import rank_candidates
from utils.entry_arbitration import (
    advance_persistence,
    arbitrate_exposure,
    flip_direction_ok,
    net_ccy_signs,
    net_exposure_counterfactual,
    persistence_gate_blocks,
    post_flip_position_on_book,
    reconcile_post_flip_book,
    rotation_evict_pool,
    rotation_slot_available,
    split_flip_and_new_candidates,
    strength_gap,
    truncate_to_cap,
)

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"
SRC = BOT.read_text(encoding="utf-8")

_BOT_HELPERS = {"_flip_exec_plan", "_merge_direction_map"}


def _load_bot_helpers(names, extra_ns=None):
    """Compile ONLY the named bot functions in isolation (no config/API fires)."""
    tree = ast.parse(SRC)
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in body} == set(names), "helper(s) missing from bot source"
    ns = {"log": logging.getLogger("tests.entry_arbitration")}
    if extra_ns:
        ns.update(extra_ns)
    exec(compile(ast.Module(body=body, type_ignores=[]), str(BOT), "exec"), ns)
    return ns


_H = _load_bot_helpers(_BOT_HELPERS)
flip_exec_plan = _H["_flip_exec_plan"]
merge_direction_map = _H["_merge_direction_map"]

# Signal-persist I/O, loaded in isolation so the dual-leg merge can be exercised.
_PERSIST = _load_bot_helpers(
    {"_load_signal_persist", "_save_signal_persist"},
    {"json": json, "os": os, "fcntl": fcntl},
)


def _cand(final, pair, direction="BUY", oanda=None):
    """11-element candidate tuple exactly as fx_trade_bot_v685 builds it."""
    return (
        -final,            # c[0] = -FINAL (ascending == FINAL descending)
        final,             # c[1] = FINAL
        pair,              # c[2] = pair
        oanda or pair,     # c[3] = OANDA instrument
        direction,         # c[4] = direction
        1.0,               # current
        0.9,               # sl_price
        1.2,               # tp_price
        None,              # dec
        20.0,              # tp0_pips
        1000,              # size_units
    )


def _plan(**kw):
    base = dict(
        flip_detail=None,
        already_executed=False,
        is_open_owned=False,
        open_pos_count=0,
        max_open=10,
        entries_this_run=0,
        max_entries=10,
        flip_exempt=False,
    )
    base.update(kw)
    return flip_exec_plan(**base)


_PART = {
    "EUR_USD": ("EUR", "USD"),
    "GBP_USD": ("GBP", "USD"),
    "AUD_USD": ("AUD", "USD"),
    "GBP_JPY": ("GBP", "JPY"),
    "USD_JPY": ("USD", "JPY"),
    "EUR_JPY": ("EUR", "JPY"),
    "AUD_JPY": ("AUD", "JPY"),
}


# ── Stage F harness: a fake broker + a faithful mini-orchestrator ─────────────

class _FakeBroker:
    """Stand-in for the two OANDA calls the flip path makes (design §6.4).

    * ``close``          → did the owned-position close succeed?
    * ``open_reverse``   → the reverse order result (``OK`` / ``FAILED`` …);
    * ``query``          → the post-flip position status, or RAISES to mimic a
      network/gateway failure (the case the fix exists for).
    """

    def __init__(self, *, close_ok=True, open_result="OK",
                 query_result="NONE", query_raises=False):
        self.close_ok = close_ok
        self.open_result = open_result
        self.query_result = query_result
        self.query_raises = query_raises

    def close(self, oanda):
        return self.close_ok

    def open_reverse(self, oanda):
        return self.open_result

    def query(self, oanda):
        if self.query_raises:
            raise RuntimeError("broker query boom")
        return self.query_result


def _run_flip_stage(
    all_candidates, *, pending_flips, open_pos_by_oanda, direction_by_oanda,
    open_pos_count, restore_specs, pair_parts, broker,
    max_open=10, max_entries=10, flip_exempt=False,
    ccy_dir_guard=0, max_per_currency=0,
):
    """Mirror ``main()`` S3b (:5047-5221): split → flips → reconcile → S3 re-run.

    Calls the SHIPPED seams in the shipped order so the scenarios exercise the
    real execution path (only the broker and config are faked). Returns the
    observable end state the §4 scenarios assert on.
    """
    open_pos = dict(open_pos_by_oanda)
    dirs = dict(direction_by_oanda)
    count = int(open_pos_count)
    flipped_this_run = set()
    arb_reason = {}
    reject_sink = {}

    flips, new_pending = split_flip_and_new_candidates(
        all_candidates, pending_flips=pending_flips, open_pos_by_oanda=open_pos
    )
    for c in flips:
        oanda, pair, direction = c[3], c[2], c[4]
        detail = pending_flips.pop(oanda, None)
        action, reason = flip_exec_plan(
            flip_detail=detail,
            already_executed=False,
            is_open_owned=open_pos.get(oanda, False),
            open_pos_count=count,
            max_open=max_open,
            entries_this_run=0,
            max_entries=max_entries,
            flip_exempt=flip_exempt,
        )
        if action == "SKIP":
            arb_reason[id(c)] = reason
            continue
        if ccy_dir_guard and ccy_dir_guard > 0:
            ok, _hit = flip_direction_ok(oanda, pair, direction, open_pos, dirs)
            if not ok:
                arb_reason[id(c)] = "CCY_DIR_CONFLICT"
                continue
        if not broker.close(oanda):
            arb_reason[id(c)] = "FLIP_CLOSE_FAILED"
            continue
        # Close succeeded → the book reflects one-out before the reverse order.
        open_pos[oanda] = False
        count = max(0, count - 1)
        flipped_this_run.add(oanda)
        order = broker.open_reverse(oanda)
        if order in ("FAILED", "REDUCED"):
            if broker.query_raises:
                is_open_now = post_flip_position_on_book(None, query_ok=False)
            else:
                is_open_now = post_flip_position_on_book(
                    broker.query(oanda), query_ok=True
                )
            open_pos, count, dirs = reconcile_post_flip_book(
                is_open_now, oanda=oanda, open_pos_by_oanda=open_pos,
                open_pos_count=count, direction_by_oanda=dirs,
                restore_spec=restore_specs.get(oanda),
            )
        else:
            open_pos[oanda] = True
            dirs[oanda] = direction

    # S3 re-run: the NEW entries are re-checked against the POST-flip real book.
    if new_pending and (ccy_dir_guard or max_per_currency):
        new_pending = arbitrate_exposure(
            new_pending, pair_parts=pair_parts, open_pos_by_oanda=open_pos,
            direction_by_oanda=dirs, max_per_currency=max_per_currency,
            ccy_dir_guard=ccy_dir_guard, reject_sink=reject_sink,
        )
    return {
        "flips": flips,
        "new_pending": new_pending,
        "open_pos_by_oanda": open_pos,
        "direction_by_oanda": dirs,
        "open_pos_count": count,
        "flipped_this_run": flipped_this_run,
        "arb_reason": arb_reason,
        "reject_sink": reject_sink,
    }


# ── A3 ──────────────────────────────────────────────────────────────────────

def test_a3_cap_one_opens_only_the_top_candidate():
    ranked = rank_candidates(
        [_cand(52, "EUR_USD"), _cand(61, "GBP_JPY"), _cand(88, "AUD_JPY")]
    )
    approved = truncate_to_cap(
        ranked, cap=1, entries_this_run=0, open_pos_count=0, max_open=10
    )
    assert [c[2] for c in approved] == ["AUD_JPY"]


# ── A4 ──────────────────────────────────────────────────────────────────────

def test_a4_flip_exempt_from_cap_while_open_still_counts():
    # cap already exhausted: an exempt flip still executes...
    assert _plan(
        flip_detail="flip", is_open_owned=True, open_pos_count=2,
        max_open=10, entries_this_run=1, max_entries=1, flip_exempt=True,
    )[0] == "FLIP"
    # ...but an OPEN at the same point is refused.
    action, reason = _plan(
        open_pos_count=2, max_open=10,
        entries_this_run=1, max_entries=1, flip_exempt=True,
    )
    assert action == "SKIP" and "MAX_ENTRIES" in reason
    # legacy (exempt off): the flip shares the cap and is refused too.
    assert _plan(
        flip_detail="flip", is_open_owned=True, open_pos_count=2,
        max_open=10, entries_this_run=1, max_entries=1, flip_exempt=False,
    )[0] == "SKIP"


# ── A5 ──────────────────────────────────────────────────────────────────────

def test_a5_failed_winner_is_never_back_filled():
    ranked = rank_candidates(
        [_cand(52, "EUR_USD"), _cand(61, "GBP_JPY"), _cand(88, "AUD_JPY")]
    )
    approved = truncate_to_cap(
        ranked, cap=1, entries_this_run=0, open_pos_count=0, max_open=10
    )
    assert len(approved) == 1 and approved[0] is ranked[0]
    # truncate_to_cap is a pure prefix slice: re-deriving for the same run state
    # can only ever return the SAME winner, so a weaker candidate is never
    # promoted into the slot the winner left empty (ALLOW_FILL_IN=False).
    again = truncate_to_cap(
        ranked, cap=1, entries_this_run=0, open_pos_count=0, max_open=10
    )
    assert again == approved


# ── A6 ──────────────────────────────────────────────────────────────────────

def test_a6_flip_inverting_a_shared_currency_is_refused():
    # Hold LONG USD_JPY and LONG EUR_JPY (both short JPY via the quote leg).
    open_pos = {"USD_JPY": True, "EUR_JPY": True}
    dirs = {"USD_JPY": "BUY", "EUR_JPY": "BUY"}
    ok, hit = flip_direction_ok("USD_JPY", "USD_JPY", "SELL", open_pos, dirs)
    assert ok is False and hit == "JPY"
    # Refusal is read-only: the owned position and its direction are untouched
    # (the caller keeps it and never closes → no naked short).
    assert dirs == {"USD_JPY": "BUY", "EUR_JPY": "BUY"}
    assert open_pos["USD_JPY"] is True
    signs, unknown = net_ccy_signs(open_pos, dirs)
    assert signs["JPY"] == -2 and unknown == set()


# ── A7 ──────────────────────────────────────────────────────────────────────

def test_a7_non_exempt_flip_consumes_cap_so_rotation_is_blocked():
    # cap=1, FLIP_EXEMPT=0, full book: the flip is allowed (quota still free)...
    assert _plan(
        flip_detail="flip", is_open_owned=True, open_pos_count=10, max_open=10,
        entries_this_run=0, max_entries=1, flip_exempt=False,
    )[0] == "FLIP"
    # ...and it consumes the run's only quota, so a rotation trigger finds no
    # slot and must NOT close any held position (no close-for-nothing).
    assert rotation_slot_available(cap=1, entries_this_run=1) is False


# ── A8 ──────────────────────────────────────────────────────────────────────

def test_a8_conflicting_new_entry_refused_after_failed_flip():
    open_pos = {"USD_JPY": True, "EUR_JPY": True}
    new = [_cand(80, "GBP_JPY", "SELL")]

    # FAILED flip → USD_JPY is STILL long; net JPY stays short (-2), so the new
    # short-GBP_JPY entry (which adds +JPY) conflicts and is refused.
    kept = arbitrate_exposure(
        new, pair_parts=_PART, open_pos_by_oanda=open_pos,
        direction_by_oanda={"USD_JPY": "BUY", "EUR_JPY": "BUY"},
        ccy_dir_guard=1,
    )
    assert kept == []

    # On the POST-SUCCESS book (USD_JPY flipped short → net JPY flat) the very
    # same entry is fine — which is exactly why the exposure is re-checked after
    # the flip executes/attempts (设计 6.4 约束 3).
    kept_ok = arbitrate_exposure(
        new, pair_parts=_PART, open_pos_by_oanda=open_pos,
        direction_by_oanda={"USD_JPY": "SELL", "EUR_JPY": "BUY"},
        ccy_dir_guard=1,
    )
    assert [c[2] for c in kept_ok] == ["GBP_JPY"]


# ── fix 2 — rotation must not close a position for nothing ───────────────────

def test_fix2_rotation_blocked_once_no_entry_slot_remains():
    assert rotation_slot_available(cap=3, entries_this_run=2) is True
    assert rotation_slot_available(cap=3, entries_this_run=3) is False
    assert rotation_slot_available(cap=10, entries_this_run=10) is False


# ── fix 3 — a failed flip re-checks the real book before new entries ─────────

def test_fix3_bot_rechecks_exposure_after_the_flip_stage():
    tree = ast.parse(SRC)
    main = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    guard_calls = [
        n for n in ast.walk(main)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "arbitrate_exposure"
    ]
    # S3 runs before the flips and S3b re-runs after them (设计 §5 S3b / 6.4 约束 3).
    assert len(guard_calls) >= 2, "exposure must be re-checked after the flip stage"
    assert any(
        call.args and isinstance(call.args[0], ast.Name)
        and call.args[0].id == "_new_pending"
        for call in guard_calls
    ), "the post-flip recheck must run on the pending NEW entries"


# ── fix 5 — a flip is exempt from its own currency bucket ────────────────────

def test_fix5_flip_ignores_its_own_existing_exposure():
    # Sole holding LONG USD_JPY. Reversing it to SELL removes the pair's own
    # exposure first, so the flip is NOT blocked by the JPY leg it is replacing.
    open_pos = {"USD_JPY": True}
    dirs = {"USD_JPY": "BUY"}
    ok, hit = flip_direction_ok("USD_JPY", "USD_JPY", "SELL", open_pos, dirs)
    assert ok is True and hit is None
    # Sanity: the pre-flip book really does carry the JPY exposure the flip nets out.
    signs, _ = net_ccy_signs(open_pos, dirs)
    assert signs["USD"] == 1 and signs["JPY"] == -1


# ── B1 — same-quote conflict keeps the best candidate ────────────────────────

def test_b1_conflict_keeps_best_of_quote_group():
    # SHORT AUD_USD (strong) + LONG EUR_USD (weak): same quote USD, opposite sides.
    cands = [_cand(90, "AUD_USD", "SELL"), _cand(70, "EUR_USD", "BUY")]
    sink = {}
    kept = arbitrate_exposure(
        cands, pair_parts=_PART, open_pos_by_oanda={},
        direction_by_oanda={}, ccy_dir_guard=1, max_per_currency=3,
        reject_sink=sink,
    )
    # The guard keeps the stronger of the two; the loser is a directional conflict
    # — NOT a wholesale "clear the whole quote group" (that is ROUTER_CONFLICT_
    # KEEP_BEST=0, the legacy path, exercised by the bot's else-branch).
    assert [c[2] for c in kept] == ["AUD_USD"]
    assert sink[id(cands[1])] == "CCY_DIR_CONFLICT"


# ── B2 — currency bucket caps per-currency exposure ──────────────────────────

def test_b2_currency_bucket_rejects_over_cap():
    # JPY already appears in 3 open positions → at the cap; a 4th JPY leg is refused.
    open_pos = {"AUD_JPY": True, "EUR_JPY": True, "USD_JPY": True}
    cand = [_cand(80, "GBP_JPY", "SELL")]
    sink = {}
    kept = arbitrate_exposure(
        cand, pair_parts=_PART, open_pos_by_oanda=open_pos,
        direction_by_oanda={}, max_per_currency=3, reject_sink=sink,
    )
    assert kept == []
    assert sink[id(cand[0])] == "CCY_BUCKET"


# ── B3 — directional guard rejects opposite shared currency ──────────────────

def test_b3_direction_guard_rejects_opposite_shared_currency():
    # Held LONG USD_JPY (short JPY). A SHORT EUR_JPY (long JPY) opposes JPY.
    open_pos = {"USD_JPY": True}
    cand = [_cand(80, "EUR_JPY", "SELL")]
    sink = {}
    kept = arbitrate_exposure(
        cand, pair_parts=_PART, open_pos_by_oanda=open_pos,
        direction_by_oanda={"USD_JPY": "BUY"}, ccy_dir_guard=1, reject_sink=sink,
    )
    assert kept == []
    assert sink[id(cand[0])] == "CCY_DIR_CONFLICT"


# ── B4 — a missing strength is UNKNOWN, never a neutral 0.0 ──────────────────

def test_b4_missing_strength_is_not_a_neutral_zero():
    # A leg absent from the strength map is unknown, so the gap is undefined.
    assert strength_gap({"EUR": 1.2}, "EUR", "USD") is None
    assert strength_gap({"EUR": 1.2}, "AUD", "EUR") is None
    assert abs(strength_gap({"EUR": 1.2, "USD": 0.4}, "EUR", "USD") - 0.8) < 1e-9
    # The bot derives the gap via strength_gap() and records STRENGTH_MISSING; it
    # must NOT fall back to a silent ``strength_scores.get(base, 0)`` (which would
    # turn an unknown currency into a neutral one and let a bogus pair through).
    assert "strength_gap(" in SRC
    assert "STRENGTH_MISSING" in SRC
    assert "strength_scores.get(base, 0)" not in SRC


# ── B5 — a rejected candidate never blocks a later one ───────────────────────

def test_b5_rejected_candidate_does_not_block_a_later_one():
    # max_per_currency=1. EUR_USD fills USD; GBP_USD then exceeds the USD cap and
    # is rejected — that rejection must not consume GBP, so the later GBP_JPY
    # still passes (a two-pass version would have poisoned GBP and dropped it).
    cands = [
        _cand(90, "EUR_USD", "BUY"),
        _cand(80, "GBP_USD", "BUY"),
        _cand(70, "GBP_JPY", "BUY"),
    ]
    sink = {}
    kept = arbitrate_exposure(
        cands, pair_parts=_PART, open_pos_by_oanda={},
        direction_by_oanda={}, max_per_currency=1, reject_sink=sink,
    )
    assert [c[2] for c in kept] == ["EUR_USD", "GBP_JPY"]
    assert sink[id(cands[1])] == "CCY_BUCKET"


# ── B6 — a held pair's own flip is exempt from its currency bucket ───────────

def test_b6_held_pair_flip_exempt_from_currency_bucket():
    # JPY is at the bucket cap (2 held JPY legs) and GBP_JPY is one of them.
    open_pos = {"GBP_JPY": True, "EUR_JPY": True}
    held_flip = _cand(90, "GBP_JPY", "SELL")
    new_leg = _cand(80, "AUD_JPY", "SELL")
    sink = {}
    kept = arbitrate_exposure(
        [held_flip, new_leg], pair_parts=_PART, open_pos_by_oanda=open_pos,
        direction_by_oanda={}, max_per_currency=2, reject_sink=sink,
    )
    # The flip of a held pair is never rejected by its own bucket (B6)...
    assert any(c is held_flip for c in kept)
    assert id(held_flip) not in sink
    # ...while a genuinely new JPY leg beyond the cap still is.
    assert sink.get(id(new_leg)) == "CCY_BUCKET"


# ── C1 — N consecutive cycles required; flips exempt ─────────────────────────

def test_c1_persistence_needs_consecutive_cycles_and_exempts_flips():
    step, t1 = 900, 1_000_000
    first = advance_persistence({}, [("EUR_USD", "BUY")], cycle_ts=t1, step_seconds=step)
    assert first["EUR_USD|BUY"]["count"] == 1
    # First appearance is NOT eligible at N=2 (SHADOW=0 → enforce).
    assert persistence_gate_blocks(1, 2, is_flip=False, shadow=0) is True
    # Next consecutive cycle reproduces the signal → count 2 → eligible.
    second = advance_persistence(
        first, [("EUR_USD", "BUY")], cycle_ts=t1 + step, step_seconds=step
    )
    assert second["EUR_USD|BUY"]["count"] == 2
    assert persistence_gate_blocks(2, 2, is_flip=False, shadow=0) is False
    # A flip is exempt regardless of its age (risk-driven reversals never wait).
    assert persistence_gate_blocks(1, 2, is_flip=True, shadow=0) is False


# ── C2 — switch off is legacy; a missed cycle resets to 1 ────────────────────

def test_c2_gate_off_is_legacy_and_missed_cycle_resets():
    # N=0 → the gate never blocks (identical to the pre-Stage-C behaviour).
    assert persistence_gate_blocks(0, 0, is_flip=False, shadow=0) is False
    assert persistence_gate_blocks(1, 0, is_flip=False, shadow=1) is False
    step, t1 = 900, 2_000_000
    s = advance_persistence({}, [("GBP_JPY", "SELL")], cycle_ts=t1, step_seconds=step)
    s = advance_persistence(s, [("GBP_JPY", "SELL")], cycle_ts=t1 + step, step_seconds=step)
    assert s["GBP_JPY|SELL"]["count"] == 2
    # Re-running within the SAME cycle must not double-count.
    same = advance_persistence(s, [("GBP_JPY", "SELL")], cycle_ts=t1 + step, step_seconds=step)
    assert same["GBP_JPY|SELL"]["count"] == 2
    # Skipping a full cycle resets the count to 1 (R11).
    gapped = advance_persistence(s, [("GBP_JPY", "SELL")], cycle_ts=t1 + 3 * step, step_seconds=step)
    assert gapped["GBP_JPY|SELL"]["count"] == 1
    # A signal absent this cycle is dropped (its return restarts at 1).
    dropped = advance_persistence(s, [("EUR_USD", "BUY")], cycle_ts=t1 + step, step_seconds=step)
    assert "GBP_JPY|SELL" not in dropped


# ── C3 — shadow records would-be rejections without blocking ─────────────────

def test_c3_shadow_records_without_blocking():
    # age 1 < N=2: shadow=1 does NOT block (only recorded); shadow=0 blocks.
    assert persistence_gate_blocks(1, 2, is_flip=False, shadow=1) is False
    assert persistence_gate_blocks(1, 2, is_flip=False, shadow=0) is True
    # Once the age meets N the gate is open in both modes.
    assert persistence_gate_blocks(2, 2, is_flip=False, shadow=0) is False
    assert persistence_gate_blocks(2, 2, is_flip=False, shadow=1) is False


# ── D2 — every §8 audit field is emitted ─────────────────────────────────────

def test_d2_audit_rows_carry_all_fields():
    required = {
        "ts", "snapshot_run_id", "pair", "oanda", "direction", "final", "rank",
        "base_ccy", "quote_ccy", "net_exposure_after", "decision", "reject_reason",
        "sl_pips", "spread", "score_parts", "was_flip", "counts_toward_cap",
        "quote_ts_ms", "order_result",
        # D2 (2026-12-29 review): environment/account disambiguation + the
        # Stage-C persistence evidence and switch values needed to recompute the
        # arrest / misfire analysis offline.
        "env", "account_id", "persist_count", "would_block",
        "persist_bars", "persist_shadow", "ccy_dir_guard", "router_flip_exempt",
        "max_entries",
    }
    for field in required:
        assert f'"{field}"' in SRC, f"audit field missing from bot source: {field}"
    # `net_exposure_after` must be a per-candidate counterfactual vs the PRE-run
    # book (fix 2026-12-29), not the post-run book re-added.
    assert "_pre_run_open" in SRC and "_pre_run_dir" in SRC
    # `quote_ts_ms` must carry a real timestamp, not the old hard-coded None.
    assert '"quote_ts_ms": _quote_ts_by_pair' in SRC
    assert "_quote_ts_ms = None" in SRC  # graceful fallback path exists too


# ── dual-leg (demo + live) simultaneity: the unified file must lose no counters ─

def test_signal_persist_merge_keeps_both_environments(tmp_path):
    # PATH UNIFICATION keeps ONE `signal_persist_{profile}.json` shared by both
    # legs, so demo and live run simultaneously against the same file. A plain
    # load→modify→save would let each leg clobber the other's bucket.
    save = _PERSIST["_save_signal_persist"]
    load = _PERSIST["_load_signal_persist"]
    path = tmp_path / "signal_persist_p3.json"
    save(path, "demo", {"EUR_USD|BUY": {"count": 3}})
    save(path, "live", {"GBP_USD|SELL": {"count": 1}})
    state = load(path)
    assert state["demo"]["EUR_USD|BUY"]["count"] == 3
    assert state["live"]["GBP_USD|SELL"]["count"] == 1
    # A second demo write updates ONLY demo and still preserves live.
    save(path, "demo", {"EUR_USD|BUY": {"count": 4}})
    state = load(path)
    assert state["demo"]["EUR_USD|BUY"]["count"] == 4
    assert state["live"]["GBP_USD|SELL"]["count"] == 1


def test_signal_persist_save_is_locked_and_atomic():
    # Cross-process safety comes from an exclusive flock + tmp+replace (the same
    # F7 pattern as `_save_scale_out_state`); a bare json.dump would race the legs.
    assert "fcntl.flock" in SRC and "LOCK_EX" in SRC
    assert "_save_signal_persist(_persist_path, _ENV_SUFFIX, _persist_state)" in SRC


# ═══════════════════════════════════════════════════════════════════════════
# Stage F — behaviour-level orchestration scenarios (design §4 / §6)
# Each scenario states: INPUT · EXPECTED STATE CHANGE · REJECT REASON ·
# ASSERTION BOUNDARY. The 5 execution-path scenarios drive the shipped seams
# through `_run_flip_stage`; CCY_DIR_GUARD_SAME_QUOTE is pure only.
# ═══════════════════════════════════════════════════════════════════════════

# ── ROTATION_AFTER_FLIP ─────────────────────────────────────────────────────
# INPUT: three held pairs, one (AUD_JPY) reversed earlier THIS run.
# EXPECTED: the just-flipped pair is not evictable; the weakest OTHER wins.
# REASON: the S4 pool excludes a pair flipped in the same run (no churn).
# BOUNDARY: `flipped_this_run` + on-book filter; the flipped pair stays held.

def test_stage_f_rotation_after_flip_keeps_flipped_pair():
    held_scores = {
        "AUD_JPY": {"pair": "AUD_JPY", "dir": "BUY", "final": 40.0},
        "EUR_USD": {"pair": "EUR_USD", "dir": "BUY", "final": 50.0},
        "GBP_USD": {"pair": "GBP_USD", "dir": "BUY", "final": 60.0},
    }
    open_pos = {o: True for o in held_scores}
    flipped_this_run = {"AUD_JPY"}  # reversed earlier in the same run
    pool = rotation_evict_pool(held_scores, flipped_this_run, open_pos)
    assert "AUD_JPY" not in pool, "a just-flipped pair must never be evicted"
    assert set(pool) == {"EUR_USD", "GBP_USD"}
    # AUD_JPY carries the LOWEST FINAL, so an unfiltered pool would evict it
    # first — it must survive while the weakest OTHER holding is chosen.
    weakest = min(pool.items(), key=lambda kv: kv[1]["final"])[0]
    assert weakest == "EUR_USD"
    assert open_pos["AUD_JPY"] is True  # still on the ledger


# ── POST_FLIP_QUERY_FAILURE ─────────────────────────────────────────────────
# INPUT: a flip closes the owned position, the reverse FAILS, then the post-flip
#        position query raises / returns the inconclusive ERROR status.
# EXPECTED: the ORIGINAL position is conservatively kept (never a naked flat).
# REASON: POST_FLIP_QUERY_FAILURE (conservative retention).
# BOUNDARY: only a conclusive NONE releases; ERROR / exception keep.

def test_stage_f_post_flip_query_failure_keeps_original_position():
    c = _cand(80, "USD_JPY", "SELL")
    for broker in (
        _FakeBroker(open_result="FAILED", query_raises=True),     # query raised
        _FakeBroker(open_result="FAILED", query_result="ERROR"),  # ERROR status
    ):
        out = _run_flip_stage(
            [c], pending_flips={"USD_JPY": "opposite-signal"},
            open_pos_by_oanda={"USD_JPY": True},
            direction_by_oanda={"USD_JPY": "BUY"},
            open_pos_count=1,
            restore_specs={"USD_JPY": {"direction": "BUY"}},
            pair_parts=_PART, broker=broker, ccy_dir_guard=1,
        )
        assert out["open_pos_by_oanda"]["USD_JPY"] is True
        assert out["direction_by_oanda"]["USD_JPY"] == "BUY"
        assert out["open_pos_count"] == 1


def test_stage_f_post_flip_query_failure_releases_only_on_conclusive_flat():
    # Contrast: a CONCLUSIVE flat (NONE) is the ONLY result that releases the pair.
    c = _cand(80, "USD_JPY", "SELL")
    out = _run_flip_stage(
        [c], pending_flips={"USD_JPY": "opposite-signal"},
        open_pos_by_oanda={"USD_JPY": True},
        direction_by_oanda={"USD_JPY": "BUY"},
        open_pos_count=1,
        restore_specs={"USD_JPY": {"direction": "BUY"}},
        pair_parts=_PART,
        broker=_FakeBroker(open_result="FAILED", query_result="NONE"),
        ccy_dir_guard=1,
    )
    assert out["open_pos_by_oanda"]["USD_JPY"] is False
    assert "USD_JPY" not in out["direction_by_oanda"]


# ── POST_FLIP_S3_RERUN ──────────────────────────────────────────────────────
# INPUT: one held USD_JPY long, a flip of it to SELL, and a NEW short GBP_JPY
#        in the same run.
# EXPECTED: the new entry is refused on the PRE-flip book but accepted on the
#           POST-flip book (S3 re-run uses the real post-flip exposure).
# REASON: after the flip the JPY net flips sign, so the guard no longer conflicts.
# BOUNDARY: reject_sink reflects the POST-flip exposure, not the pre-flip one.

def test_stage_f_post_flip_s3_rerun_uses_post_flip_book():
    new_c = _cand(70, "GBP_JPY", "SELL")
    # PRE-flip book: USD_JPY long → JPY net -1; a short GBP_JPY (adds +JPY)
    # opposes it → refused.
    pre_sink = {}
    pre = arbitrate_exposure(
        [new_c], pair_parts=_PART,
        open_pos_by_oanda={"USD_JPY": True},
        direction_by_oanda={"USD_JPY": "BUY"},
        ccy_dir_guard=1, reject_sink=pre_sink,
    )
    assert pre == [] and pre_sink[id(new_c)] == "CCY_DIR_CONFLICT"

    # Same run: flip USD_JPY → SELL (succeeds). The re-run sees USD_JPY short
    # (JPY +1) → net JPY +1, so the short GBP_JPY now aligns and passes.
    flip_c = _cand(90, "USD_JPY", "SELL")
    out = _run_flip_stage(
        [flip_c, new_c], pending_flips={"USD_JPY": "opposite-signal"},
        open_pos_by_oanda={"USD_JPY": True},
        direction_by_oanda={"USD_JPY": "BUY"},
        open_pos_count=1, restore_specs={}, pair_parts=_PART,
        broker=_FakeBroker(open_result="OK"), ccy_dir_guard=1,
    )
    assert out["direction_by_oanda"]["USD_JPY"] == "SELL"
    assert "USD_JPY" in out["flipped_this_run"]
    assert [c[2] for c in out["new_pending"]] == ["GBP_JPY"]
    assert id(new_c) not in out["reject_sink"]


# ── NET_EXPOSURE_COUNTERFACTUAL ─────────────────────────────────────────────
# INPUT: a pre-run book snapshot + this-run candidates (incl. a held-pair flip).
# EXPECTED: net_exposure_after equals the hand-computed counterfactual vs pre-run.
# REASON: — (audit field); each candidate is independent over the SAME snapshot.
# BOUNDARY: a held-pair flip first removes its own pre-run leg, then adds its new
#           side; the pre-run snapshot is never mutated.

def test_stage_f_net_exposure_counterfactual_matches_pre_run_snapshot():
    pre_run_open = {"USD_JPY": True, "EUR_JPY": True}
    pre_run_dir = {"USD_JPY": "BUY", "EUR_JPY": "BUY"}
    net_signs, _ = net_ccy_signs(pre_run_open, pre_run_dir)  # JPY -2, USD +1, EUR +1

    # (a) NEW entry (GBP_JPY SELL) on top of the pre-run book → JPY -1, GBP -1.
    new_c = _cand(70, "GBP_JPY", "SELL")
    after_new = net_exposure_counterfactual(
        new_c, net_signs=net_signs, pre_run_open=pre_run_open,
        pre_run_dir=pre_run_dir, pair_parts=_PART,
    )
    assert after_new["JPY"] == -1 and after_new["GBP"] == -1

    # (b) HELD-pair flip (USD_JPY → SELL): its own leg is replaced first, then the
    #     reverse is added → JPY flat, USD -1.
    flip_c = _cand(90, "USD_JPY", "SELL")
    after_flip = net_exposure_counterfactual(
        flip_c, net_signs=net_signs, pre_run_open=pre_run_open,
        pre_run_dir=pre_run_dir, pair_parts=_PART,
    )
    assert after_flip.get("JPY", 0) == 0 and after_flip["USD"] == -1

    # Independence + purity: the snapshot is unchanged after both calls.
    assert pre_run_open == {"USD_JPY": True, "EUR_JPY": True}
    assert dict(net_signs) == {"JPY": -2, "USD": 1, "EUR": 1}


# ── HELD_DUPLICATE_SIGNAL ───────────────────────────────────────────────────
# INPUT: a held pair emits a SAME-direction duplicate signal (NOT a flip) while a
#        genuinely new candidate is present in the same run.
# EXPECTED: the duplicate is routed to the flip group and SKIPped as "duplicate";
#           it bypasses S3 (kept.append) and is never double-opened.
# REASON: owned position already open — duplicate.
# BOUNDARY: distinguished from a real flip (no pending-flip detail); only the new
#           entry reaches S3 / the quota.

def test_stage_f_held_duplicate_signal_bypasses_s3_and_skips():
    dup = _cand(90, "USD_JPY", "BUY")   # already held, same direction
    new = _cand(70, "GBP_JPY", "BUY")   # genuinely new, aligns with the JPY leg
    out = _run_flip_stage(
        [dup, new], pending_flips={},           # no pending reverse for USD_JPY
        open_pos_by_oanda={"USD_JPY": True},
        direction_by_oanda={"USD_JPY": "BUY"},
        open_pos_count=1, restore_specs={}, pair_parts=_PART,
        broker=_FakeBroker(open_result="OK"), ccy_dir_guard=1,
    )
    # The held duplicate is classified with the flips, NOT the new entries...
    assert any(c is dup for c in out["flips"])
    assert all(c is not dup for c in out["new_pending"])
    assert any(c is new for c in out["new_pending"])
    # ...and is SKIPped as a duplicate (never re-opened / double-counted).
    assert "duplicate" in out["arb_reason"][id(dup)]
    assert out["open_pos_count"] == 1

    # Direct S3 contract (reviewer addendum): a held candidate is kept by
    # arbitrate_exposure WITHOUT being re-checked or rejected.
    sink = {}
    kept = arbitrate_exposure(
        [dup], pair_parts=_PART, open_pos_by_oanda={"USD_JPY": True},
        direction_by_oanda={"USD_JPY": "BUY"}, ccy_dir_guard=1, reject_sink=sink,
    )
    assert any(c is dup for c in kept)
    assert id(dup) not in sink


# ── CCY_DIR_GUARD_SAME_QUOTE ────────────────────────────────────────────────
# INPUT: a held long EUR_USD + two same-quote (USD) candidates, strongest first.
# EXPECTED: the weaker opposite-direction candidate is refused.
# REASON: CCY_DIR_CONFLICT (directional guard) — the bucket is NOT the rule here.
# BOUNDARY: reject_sink[id(rejected)] == "CCY_DIR_CONFLICT".

def test_stage_f_ccy_dir_guard_same_quote_rejects_weaker_direction():
    strong = _cand(90, "GBP_USD", "BUY")   # USD -1, aligned with the held leg
    weak = _cand(70, "AUD_USD", "SELL")    # USD +1, opposes the net USD -1
    sink = {}
    kept = arbitrate_exposure(
        [strong, weak], pair_parts=_PART,
        open_pos_by_oanda={"EUR_USD": True},
        direction_by_oanda={"EUR_USD": "BUY"},
        max_per_currency=5,       # bucket explicitly OFF as the deciding rule
        ccy_dir_guard=1, reject_sink=sink,
    )
    assert [c[2] for c in kept] == ["GBP_USD"]
    assert sink[id(weak)] == "CCY_DIR_CONFLICT"


# ── F2 pure-helper checks (retained from the pre-Stage-F suite) ──────────────

def test_f2_inconclusive_query_keeps_original_position():
    assert post_flip_position_on_book(None, query_ok=False) is True
    # `get_open_position` RETURNS ERROR on failure — ERROR means "unknown",
    # never "flat".
    assert post_flip_position_on_book("ERROR", query_ok=True) is True
    assert post_flip_position_on_book("NONE", query_ok=True) is False
    assert post_flip_position_on_book("OPEN", query_ok=True) is True


def test_f2_accepts_positionstatus_enum():
    class PositionStatus(Enum):
        OPEN = "open"
        NONE = "none"
        ERROR = "error"

    assert post_flip_position_on_book(PositionStatus.OPEN, query_ok=True) is True
    assert post_flip_position_on_book(PositionStatus.ERROR, query_ok=True) is True
    assert post_flip_position_on_book(PositionStatus.NONE, query_ok=True) is False


# ── A2: external (non-owned) aggregate position direction fallback ───────────

def test_a2_merge_direction_map_owned_priority_external_fallback_and_missing():
    external = {"USD_JPY": "long"}

    # 1) Owned trade direction wins over any external value.
    owned = {"USD_JPY": {"direction": "SELL"}}
    assert merge_direction_map(owned, external, {"USD_JPY": True}) == {"USD_JPY": "SELL"}

    # 2) Non-owned aggregate position → fall back to the OANDA side.
    assert merge_direction_map(
        {"USD_JPY": None}, external, {"USD_JPY": True}
    ) == {"USD_JPY": "long"}

    # 3) Side missing from both sources → None (legacy "unknown" path preserved).
    assert merge_direction_map({}, {}, {"EUR_USD": True}) == {"EUR_USD": None}

    # Closed instruments are excluded entirely (no phantom entry).
    assert merge_direction_map(owned, external, {"USD_JPY": False}) == {}


def test_a2_external_side_clears_guard_unknown_set():
    open_flags = {"USD_JPY": True}
    owned = {"USD_JPY": None}

    # Before A2: no registered external side → direction None → USD/JPY unknown.
    _, unknown_before = net_ccy_signs(
        open_flags, merge_direction_map(owned, {}, open_flags)
    )
    assert unknown_before == {"USD", "JPY"}

    # After A2: external side registered → unknown empty, leg contributes +1 long.
    signs_after, unknown_after = net_ccy_signs(
        open_flags, merge_direction_map(owned, {"USD_JPY": "long"}, open_flags)
    )
    assert unknown_after == set()
    assert signs_after["USD"] == 1 and signs_after["JPY"] == -1


# ── wiring: main() routes the execution path through the shipped seams ───────

def test_stage_f_bot_calls_extracted_seams():
    # The Stage F harness drives these exact functions; assert main() calls them
    # (else the harness would be testing a copy of the logic).
    tree = ast.parse(SRC)
    main = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    called = {
        n.func.id
        for n in ast.walk(main)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert {
        "split_flip_and_new_candidates",
        "reconcile_post_flip_book",
        "rotation_evict_pool",
        "net_exposure_counterfactual",
        "post_flip_position_on_book",
    } <= called
    # The old `_still == PositionStatus.OPEN` equality (which folded ERROR into
    # "flat") must be gone — the decision goes through the conservative helper.
    assert "_still == PositionStatus.OPEN" not in SRC


if __name__ == "__main__":  # pragma: no cover
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
