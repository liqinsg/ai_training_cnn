"""NAKED-SHORT FIX (2026-12-25) — reverse-execution guards for DIRECTION_FLIP.

Context: a DIRECTION_FLIP / QUICK-FLIP reverse is NOT atomic. OANDA has no
single request that closes one trade and opens its opposite (the account is
per-trade), so the bot issues TWO requests — close, then open reverse — and a
failure in between (MAX_OPEN / MAX_ENTRIES skip, order rejection, exception)
used to leave the account stranded flat.

The fix:
  * _flip_exec_plan       — evaluates every locally-decidable gate (already
                            executed, MAX_OPEN, MAX_ENTRIES) BEFORE any close; a
                            flip that fails one is SKIPped without closing.
  * _flip_recovery_plan   — restore spec (side/units/SL/TP) from the pre-flip
                            snapshot.
  * _attempt_flip_recovery— restore the position after a failed reverse; never
                            raises; skips when the position is still open.

Part 1 — behavioural assertions on the three shipped helpers (extracted from
         source via AST so the test stays hermetic: importing the bot fires
         config/API side effects).
Part 2 — wiring assertions: the gate runs before the close in the Step-7 loop,
         and the failure branches invoke the recovery.

Run:  python -m pytest tests/test_flip_atomic.py -q
"""

import ast
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"
SRC = BOT.read_text(encoding="utf-8")

_HELPER_NAMES = {"_flip_exec_plan", "_flip_recovery_plan", "_attempt_flip_recovery"}


def _load_helpers():
    """Compile ONLY the three shipped helpers in isolation (no side effects)."""
    tree = ast.parse(SRC)
    body = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name in _HELPER_NAMES
    ]
    assert {n.name for n in body} == _HELPER_NAMES, "helpers missing from bot source"
    ns: dict = {}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(BOT), "exec"), ns)
    return ns


H = _load_helpers()
flip_exec_plan = H["_flip_exec_plan"]
flip_recovery_plan = H["_flip_recovery_plan"]
attempt_flip_recovery = H["_attempt_flip_recovery"]


# ── Part 1a — _flip_exec_plan (gate BEFORE close) ───────────────────────────

def _plan(**kw):
    base = dict(
        flip_detail=None,
        already_executed=False,
        is_open_owned=False,
        open_pos_count=0,
        max_open=10,
        entries_this_run=0,
        max_entries=10,
    )
    base.update(kw)
    return flip_exec_plan(**base)


def test_flip_skips_when_entries_budget_exhausted():
    """No entry quota left → SKIP (caller must NOT close the owned position)."""
    action, reason = _plan(
        flip_detail="flip", is_open_owned=True, open_pos_count=2,
        max_open=10, entries_this_run=10, max_entries=10,
    )
    assert action == "SKIP"
    assert "MAX_ENTRIES" in reason


def test_flip_allowed_at_max_open_one_in_one_out():
    """A flip frees the owned slot, so a full book must not block the reverse."""
    action, _ = _plan(
        flip_detail="flip", is_open_owned=True, open_pos_count=10, max_open=10,
    )
    assert action == "FLIP"


def test_plain_entry_skipped_at_max_open():
    action, reason = _plan(open_pos_count=10, max_open=10)
    assert action == "SKIP"
    assert "MAX_OPEN" in reason


def test_skip_when_owned_duplicate_without_flip():
    action, reason = _plan(flip_detail=None, is_open_owned=True)
    assert action == "SKIP"
    assert "duplicate" in reason


def test_skip_when_already_executed():
    action, reason = _plan(already_executed=True)
    assert action == "SKIP"
    assert "earlier this run" in reason


def test_plain_entry_and_flip_pass_when_clear():
    assert _plan()[0] == "OPEN"
    assert _plan(flip_detail="flip", is_open_owned=True)[0] == "FLIP"


# ── Part 1b — _flip_recovery_plan ───────────────────────────────────────────

def test_recovery_plan_maps_side_and_abs_units():
    spec = flip_recovery_plan(
        {"direction": "short", "units": -2500, "sl": 0.9, "tp": 0.8, "trade_id": 77}
    )
    assert spec == {
        "direction": "SELL", "units": 2500, "sl": 0.9, "tp": 0.8, "trade_id": 77,
    }
    long_spec = flip_recovery_plan({"direction": "long", "units": "1000"})
    assert long_spec["direction"] == "BUY"
    assert long_spec["units"] == 1000


def test_recovery_plan_rejects_unusable_snapshots():
    assert flip_recovery_plan(None) is None
    assert flip_recovery_plan({}) is None
    assert flip_recovery_plan({"direction": "?", "units": 100}) is None
    assert flip_recovery_plan({"direction": "long", "units": 0}) is None
    assert flip_recovery_plan({"direction": "long", "units": "abc"}) is None


# ── Part 1c — _attempt_flip_recovery ────────────────────────────────────────

def test_recovery_skips_when_position_still_open():
    """A no-op close (e.g. MARKET_HALTED) means the position is intact — restoring
    again would create a duplicate, so recovery must do nothing."""
    calls = []
    outcome, _ = attempt_flip_recovery(
        {"direction": "BUY", "units": 1000, "sl": None, "tp": None, "trade_id": 1},
        get_position_fn=lambda: True,
        open_fn=lambda spec: calls.append(spec) or {"status": "OK"},
    )
    assert outcome == "SKIPPED_STILL_OPEN"
    assert calls == []


def test_recovery_restores_when_flat():
    seen = {}

    def _open(spec):
        seen.update(spec)
        return {"status": "OK", "trade_id": "new"}

    outcome, detail = attempt_flip_recovery(
        {"direction": "SELL", "units": 2000, "sl": 1.1, "tp": 1.0, "trade_id": 9},
        get_position_fn=lambda: False,
        open_fn=_open,
    )
    assert outcome == "RESTORED"
    assert seen["direction"] == "SELL" and seen["units"] == 2000
    assert "restored" in detail


def test_recovery_fails_when_broker_rejects():
    outcome, detail = attempt_flip_recovery(
        {"direction": "BUY", "units": 1000, "sl": None, "tp": None, "trade_id": 1},
        get_position_fn=lambda: False,
        open_fn=lambda spec: {"status": "ERROR", "message": "SL_INVALID"},
    )
    assert outcome == "FAILED"
    assert "SL_INVALID" in detail


def test_recovery_fails_on_exception_but_never_raises():
    def _boom(spec):
        raise RuntimeError("network down")

    outcome, detail = attempt_flip_recovery(
        {"direction": "BUY", "units": 1000, "sl": None, "tp": None, "trade_id": 1},
        get_position_fn=lambda: False,
        open_fn=_boom,
    )
    assert outcome == "FAILED"
    assert "RuntimeError" in detail


def test_recovery_fails_when_position_check_raises():
    """F2: an inconclusive position check (query ERROR) must NEVER be treated as
    "flat" — otherwise recovery opens a DUPLICATE while the original is still
    open. The check must raise, so recovery ends in a loud FAILED and NO restore
    order is sent (the bot's `_pos_open` raises on PositionStatus.ERROR)."""
    opened = []

    def _boom():
        raise RuntimeError("position query ERROR — cannot prove flat")

    outcome, detail = attempt_flip_recovery(
        {"direction": "BUY", "units": 1000, "sl": None, "tp": None, "trade_id": 1},
        get_position_fn=_boom,
        open_fn=lambda spec: opened.append(spec) or {"status": "OK"},
    )
    assert outcome == "FAILED"
    assert "position recheck failed" in detail
    assert opened == [], "no restore order may be sent on an inconclusive check"


def test_recovery_fails_without_spec():
    outcome, _ = attempt_flip_recovery(
        None, get_position_fn=lambda: False, open_fn=lambda s: {"status": "OK"}
    )
    assert outcome == "FAILED"


def test_recovery_fails_when_position_recheck_raises():
    def _boom():
        raise RuntimeError("api")

    outcome, _ = attempt_flip_recovery(
        {"direction": "BUY", "units": 1, "sl": None, "tp": None, "trade_id": 1},
        get_position_fn=_boom,
        open_fn=lambda s: {"status": "OK"},
    )
    assert outcome == "FAILED"


# ── Part 2 — wiring / ordering assertions ───────────────────────────────────

def _call_names(node):
    return [
        n.func.id
        for n in ast.walk(node)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    ]


def _exec_loop():
    """The S3b flip-execution loop — the one that consults ``_flip_exec_plan``.

    Stage A (docs/entry_arbitration/ENTRY_ARBITRATION_FINAL_DESIGN.md §5) split the single Step-7
    ``for ... in all_candidates:`` loop into S3b (flips) / S4 (rotation) /
    S5 (truncate) / S6 (new entries). The naked-short contract now lives in the
    S3b flip loop: it is the only loop that evaluates ``_flip_exec_plan`` and
    closes the owned position before the reverse order.
    """
    tree = ast.parse(SRC)
    loops = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.For)
        and any(
            isinstance(c, ast.Call)
            and isinstance(c.func, ast.Name)
            and c.func.id == "_flip_exec_plan"
            for c in ast.walk(n)
        )
    ]
    assert len(loops) == 1, (
        "expected exactly one execution loop consulting _flip_exec_plan"
    )
    return loops[0]


def test_gate_precedes_close_in_execution_loop():
    loop = _exec_loop()
    plan_lines = [
        n.lineno
        for n in ast.walk(loop)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "_flip_exec_plan"
    ]
    close_lines = [
        n.lineno
        for n in ast.walk(loop)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        and n.func.id == "close_wrap"
    ]
    assert plan_lines, "execution loop must consult _flip_exec_plan"
    assert close_lines, "execution loop must still close on a flip"
    assert min(plan_lines) < min(close_lines), "gates must run BEFORE any close"
    # The SKIP branch must short-circuit before the close (text order).
    body = ast.get_source_segment(SRC, loop)
    assert body.index('_action == "SKIP"') < body.index("close_wrap(")


def test_close_failure_aborts_before_reverse_order():
    """If the flip close fails, the loop must `continue` WITHOUT placing the
    reverse order — never close-and-hope."""
    loop = _exec_loop()
    guard = None
    for node in ast.walk(loop):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if (
            isinstance(test, ast.UnaryOp)
            and isinstance(test.op, ast.Not)
            and "close_wrap" in _call_names(test)
        ):
            guard = node
            break
    assert guard is not None, "flip close must be guarded by `if not close_wrap(...)`"
    assert any(isinstance(s, ast.Continue) for s in guard.body), (
        "a failed close must `continue` (skip the reverse order)"
    )


def test_reverse_order_placed_after_close_on_success():
    """Normal success path: close first, then the reverse open, in the loop.

    Stage A moved the broker call into the shared ``_place_open_order`` helper
    (reused by S3b and S6), so the flip loop closes via ``close_wrap`` and then
    asks the helper to place the reverse — the ordering is still close → open.
    """
    body = ast.get_source_segment(SRC, _exec_loop())
    assert body.index("close_wrap(") < body.index("_place_open_order(")
    helper = next(
        n
        for n in ast.walk(ast.parse(SRC))
        if isinstance(n, ast.FunctionDef) and n.name == "_place_open_order"
    )
    assert "open_oanda_order(" in ast.get_source_segment(SRC, helper)


def test_recovery_is_wired_into_main():
    tree = ast.parse(SRC)
    main = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    names = _call_names(main)
    assert "_attempt_flip_recovery" in names
    # REDUCED + ORDER-FAILED + exception branches all trigger recovery.
    assert names.count("_flip_recover") >= 3


if __name__ == "__main__":  # pragma: no cover
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
