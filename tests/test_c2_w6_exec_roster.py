"""
C2 W6 bugfix — the executable roster is (Top-3×3 ∩ EXEC_PAIRS) ∪ C2_EXEC_EXTRA.

Spec: docs/C2/C2_DEVELOPMENT_SPEC_v2_20261231.md §W6 (L72-88).  v2 requires that
turning the eval universe ON leaves the ORDERED old pairs unchanged; the widening
to the whole EXEC_PAIRS roster is owned by `C2_EXEC_FULL_SCAN` (P2 / W4).

The roster is resolved by the shipped pure helper `_resolve_exec_roster`:

    switch OFF                → EXEC_PAIRS                       (baseline, verbatim)
    eval ON  + full scan OFF  → (Top-3×3 ∩ EXEC_PAIRS) ∪ C2_EXEC_EXTRA
    eval ON  + full scan ON   → EXEC_PAIRS                       (W4 / P2 widening)
    eval ON  + empty Top-3×3  → EXEC_PAIRS                       (== the "top" fallback)

Why the union with C2_EXEC_EXTRA: Top-3×3 only ranks the ORIGINAL six currencies,
so an explicitly-added pair needing NZD/CAD (e.g. EUR_NZD) can never appear in it
and would be dead in a normal cycle. Admitting those pairs keeps the canary
tradeable while the per-pair MIN_STRENGTH_GAP gate still applies downstream.

No network, no OANDA calls, no orders.

Run:  python -m pytest tests/test_c2_w6_exec_roster.py -q
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"

C2_KEYS = ("C2_EVAL_ENABLED", "C2_CCY8_ENABLED", "C2_EXEC_EXTRA", "C2_EXEC_FULL_SCAN")


def _src():
    return BOT.read_text(encoding="utf-8")


def _load(env, name):
    """Exec the shipped module once with `env` applied to a clean C2 env."""
    saved_argv = sys.argv
    saved_env = {k: os.environ.get(k) for k in C2_KEYS}
    for k in C2_KEYS:
        os.environ.pop(k, None)
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        spec = importlib.util.spec_from_file_location(name, BOT)
        module = importlib.util.module_from_spec(spec)
        sys.argv = ["fx_trade_bot_v685.py"]
        spec.loader.exec_module(module)
    finally:
        sys.argv = saved_argv
        for k in C2_KEYS:
            os.environ.pop(k, None)
            if saved_env[k] is not None:
                os.environ[k] = saved_env[k]
    return module


@pytest.fixture(scope="module")
def bot():
    return _load({}, "fx_trade_bot_v685_exec_roster")


# ── the shipped decision function (no logic copy) ───────────────────────────
def test_roster_truth_table(bot):
    f = bot._resolve_exec_roster
    exec_pairs = ["EUR_USD", "GBP_USD", "AUD_USD", "NZD_CAD"]
    top = ["EUR_USD", "GBP_USD"]
    # eval ON + full scan OFF → only the Top-3×3 ∩ EXEC subset may order …
    assert f(True, False, exec_pairs, [], top) == ["EUR_USD", "GBP_USD"]
    # even when Top-3×3 carries a pair outside EXEC → intersect, never widen.
    assert f(True, False, exec_pairs, [], ["EUR_USD", "NOT_EXEC"]) == ["EUR_USD"]
    # C2_EXEC_EXTRA is unioned in — a NZD/CAD pair the Top-3×3 can't rank.
    assert f(True, False, exec_pairs, ["EUR_NZD"], top) == ["EUR_USD", "GBP_USD", "EUR_NZD"]
    # … deduplicated against the Top-3×3 result …
    assert f(True, False, exec_pairs, ["EUR_USD"], top) == ["EUR_USD", "GBP_USD"]
    # … the W4 full scan lifts the restriction on purpose.
    assert f(True, True, exec_pairs, ["EUR_NZD"], top) == exec_pairs
    # switch OFF → baseline EXEC_PAIRS verbatim (Top-3×3 is applied upstream).
    assert f(False, False, exec_pairs, ["EUR_NZD"], top) == exec_pairs
    # empty Top-3×3 (gaps too small) → full EXEC fallback, matching the "top" path.
    assert f(True, False, exec_pairs, [], []) == exec_pairs
    assert f(True, False, exec_pairs, ["EUR_NZD"], []) == exec_pairs


# ── real build_top_pairs: switch-ON order set == switch-OFF order set ───────
def test_eval_on_orders_the_same_pairs_as_switch_off(bot):
    # A strength matrix whose Top-3×3 over the ORIGINAL currencies selects a
    # strict subset of the execution roster (some EXEC pairs never appear).
    scores = {"USD": 2.0, "EUR": 1.5, "GBP": 1.0, "JPY": -1.0, "CHF": -1.5, "AUD": -2.0}
    top_selected, _ = bot.build_top_pairs(
        scores,
        bot.EXEC_PAIRS,
        bot.YAHOO_TO_OANDA,
        top_n=bot.TOP_PAIRS_COUNT,
        min_gap=0.0,
        whitelist=bot.EXEC_PAIRS,
    )
    assert top_selected, "test fixture produced no Top-3×3 candidates"

    # Switch OFF: the Top-3×3 builder IS the order set.
    off_orders = list(top_selected)
    # Switch ON, full scan OFF, no extra pairs: the same pairs — evaluations of
    # the other 28 pairs must not widen what can actually be ordered.
    on_roster = bot._resolve_exec_roster(True, False, bot.EXEC_PAIRS, [], top_selected)
    assert set(on_roster) == set(off_orders)

    # Explicitly: an EXEC pair outside Top-3×3 must NOT be executable.
    excluded = set(bot.EXEC_PAIRS) - set(top_selected)
    if excluded:
        assert not (excluded & set(on_roster))
    else:
        pytest.skip("fixture did not exclude any EXEC pair — subset check vacuous")

    # Full scan (W4 / P2) is the ONLY thing that re-admits the whole roster.
    assert bot._resolve_exec_roster(
        True, True, bot.EXEC_PAIRS, [], top_selected
    ) == list(bot.EXEC_PAIRS)


def test_extra_pairs_are_executable_without_widening_old_pairs(bot):
    # The NZD/CAD canary: with C2_EXEC_EXTRA set, an extra pair is executable
    # under eval-ON while the old-pair exclusion still holds.
    scores = {"USD": 2.0, "EUR": 1.5, "GBP": 1.0, "JPY": -1.0, "CHF": -1.5, "AUD": -2.0}
    top_selected, _ = bot.build_top_pairs(
        scores,
        bot.EXEC_PAIRS,
        bot.YAHOO_TO_OANDA,
        top_n=bot.TOP_PAIRS_COUNT,
        min_gap=0.0,
        whitelist=bot.EXEC_PAIRS,
    )
    extra = ["EUR_NZD"]
    roster = bot._resolve_exec_roster(True, False, bot.EXEC_PAIRS, extra, top_selected)
    assert "EUR_NZD" in roster
    # Old pairs still obey the Top-3×3 restriction — extra did not re-admit them.
    assert set(roster) & set(bot.EXEC_PAIRS) == set(top_selected)


def test_switch_off_roster_is_the_baseline(bot):
    # With every switch off the executable roster is EXEC_PAIRS, unchanged.
    top = bot.EXEC_PAIRS[:1]
    assert bot._resolve_exec_roster(False, False, bot.EXEC_PAIRS, [], top) == list(
        bot.EXEC_PAIRS
    )


# ── wiring guards: main() uses the resolved roster, not the frozen set ──────
def test_main_wires_the_resolved_roster():
    src = _src()
    assert "_exec_roster = _resolve_exec_roster(" in src
    # C2_EXEC_EXTRA is threaded into the roster resolution …
    assert "EXEC_PAIRS, _C2_EXEC_EXTRA, _top_exec" in src
    assert "_exec_roster_set = set(_exec_roster)" in src
    assert "_exec_pair = pair in _exec_roster_set" in src
    assert "_drop_non_executable(all_candidates, _exec_roster_set)" in src
    # … and the "top" fetch list is widened by C2_EXEC_EXTRA too.
    assert "for _p in _C2_EXEC_EXTRA:" in src
    # The frozen import-time set must no longer gate ordering anywhere.
    assert "pair in _EXEC_PAIRS_SET" not in src
    assert "_drop_non_executable(all_candidates, _EXEC_PAIRS_SET)" not in src
