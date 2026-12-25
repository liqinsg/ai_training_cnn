"""POST-EXIT RE-ENTRY LOCK (WHIPSAW-FIX 2026-12-25) — regression guard.

Root cause (LIVE ac3, 2026-12-21): a position hitting MAX_HOLD_BARS was closed
on TIME_EXPIRY and then the very same cron run re-opened the SAME pair in the
SAME direction ~15s later, at nearly the same price. Because REMOVE_COOLDOWN is
True and TIME_EXPIRY never wrote a cooldown, nothing stopped the round trip.

Fix: a forced TIME_EXPIRY exit arms a per-instrument re-entry lock persisted in
its OWN file (post_exit_lock_<profile>_<env>.json), NOT gated by REMOVE_COOLDOWN.
The entry path refuses to re-open a locked pair until the window expires.

Part 1 — functional: the lock persists through the shared load/save_cooldown
         helpers using a (Direction.NONE, until_ts) tuple, and expired entries
         are dropped on load.
Part 2 — wiring (AST, same style as tests/test_dry_run_gate.py): every TIME_EXPIRY
         close path arms the lock, the entry gate consults it, and the state is
         persisted at run end.

Run:  python -m pytest tests/test_post_exit_lock.py -q
"""

import ast
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from strategy_decision import Direction
from fx_trade_bot_utils_v1 import load_cooldown, save_cooldown

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"


# ── Part 1 — functional persistence contract ────────────────────────────────

def test_lock_roundtrip_with_none_direction(tmp_path):
    """The lock stores (Direction.NONE, until_ts); it must survive a round trip."""
    lock_file = tmp_path / "post_exit_lock_test.json"
    future_ts = datetime.now(timezone.utc).timestamp() + 8 * 3600

    save_cooldown(lock_file, {"EUR_JPY": (Direction.NONE, future_ts)})
    loaded = load_cooldown(lock_file, Direction)

    assert "EUR_JPY" in loaded
    direction, until_ts = loaded["EUR_JPY"]
    assert direction is Direction.NONE
    assert abs(until_ts - future_ts) < 1.0


def test_lock_expired_entry_is_dropped_on_load(tmp_path):
    """An expired lock must not block re-entry."""
    lock_file = tmp_path / "post_exit_lock_test.json"
    past_ts = datetime.now(timezone.utc).timestamp() - 60

    save_cooldown(lock_file, {"EUR_JPY": (Direction.NONE, past_ts)})
    assert load_cooldown(lock_file, Direction) == {}


def test_lock_missing_file_is_empty(tmp_path):
    assert load_cooldown(tmp_path / "does_not_exist.json", Direction) == {}


# ── Part 2 — shipped-bot wiring (AST) ───────────────────────────────────────

def _tree():
    return ast.parse(BOT.read_text(encoding="utf-8"))


def _funcs(tree):
    return {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}


def _calls(node, func_name):
    out = []
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if isinstance(f, ast.Name):
            name = f.id
        elif isinstance(f, ast.Attribute):
            name = f.attr
        else:
            continue
        if name == func_name:
            out.append(n)
    return out


def _method_calls_on(node, var_name, method_name):
    """Calls shaped ``<var_name>.<method_name>(...)`` somewhere under ``node``."""
    out = []
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        if (
            isinstance(f, ast.Attribute)
            and f.attr == method_name
            and isinstance(f.value, ast.Name)
            and f.value.id == var_name
        ):
            out.append(n)
    return out


def _membership_of(node, var_name):
    """``x in <var_name>`` / ``x not in <var_name>`` comparisons under ``node``."""
    out = []
    for n in ast.walk(node):
        if not isinstance(n, ast.Compare):
            continue
        for op, comp in zip(n.ops, n.comparators):
            if (
                isinstance(op, (ast.In, ast.NotIn))
                and isinstance(comp, ast.Name)
                and comp.id == var_name
            ):
                out.append(n)
    return out


def test_every_time_expiry_close_path_arms_the_lock():
    """Both exit managers (normal + MAX_OPEN early-gate) must arm the lock."""
    funcs = _funcs(_tree())
    for wrap in ("close_wrap", "_early_close_wrap"):
        assert wrap in funcs, f"{wrap} not found in shipped bot"
        assert _calls(
            funcs[wrap], "set_post_exit_lock"
        ), f"{wrap} does not arm the post-exit lock on TIME_EXPIRY"


def test_entry_gate_consults_the_lock():
    assert _calls(
        _tree(), "is_post_exit_locked"
    ), "entry path never checks is_post_exit_locked — lock would be inert"


def test_lock_state_is_persisted_at_run_end():
    calls = _calls(_tree(), "save_post_exit_lock")
    assert len(calls) >= 2, (
        "post-exit lock not persisted at every run exit "
        "(expected >=2 save_post_exit_lock call sites)"
    )


def test_lock_duration_defaults_positive_and_env_overridable():
    src = BOT.read_text(encoding="utf-8")
    m = re.search(
        r'POST_EXIT_LOCK_HOURS\s*=\s*float\(\s*os\.environ\.get\(\s*'
        r'["\']POST_EXIT_LOCK_HOURS["\']\s*,\s*["\']([\d.]+)["\']',
        src,
    )
    assert m, "POST_EXIT_LOCK_HOURS env default not found"
    assert float(m.group(1)) > 0, "default lock duration must be > 0"


# ── Part 3 — P0-2 same-run guard (closed_this_run) ──────────────────────────

def test_all_close_paths_record_closed_this_run():
    """Every successful close (both exit wrappers) must feed closed_this_run."""
    funcs = _funcs(_tree())
    for wrap in ("close_wrap", "_early_close_wrap"):
        assert wrap in funcs, f"{wrap} not found in shipped bot"
        assert _method_calls_on(
            funcs[wrap], "closed_this_run", "add"
        ), f"{wrap} does not record closed_this_run on close"


def test_closed_this_run_is_initialised_and_consulted():
    tree = _tree()
    src = BOT.read_text(encoding="utf-8")
    assert "closed_this_run = set()" in src, "closed_this_run is never initialised"
    assert _membership_of(
        tree, "closed_this_run"
    ), "no entry gate consults closed_this_run — the same-run guard is inert"
