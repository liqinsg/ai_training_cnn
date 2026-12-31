"""
C2 W6 — evaluate / execute / position three-set split (fx_trade_bot_v685.py).

Spec: docs/C2/C2_DEVELOPMENT_SPEC_v2_20261231.md §W6 (L72-88).

The split is one code path with three rosters (switch `C2_EVAL_ENABLED`, process
env, default OFF):

    EXEC_PAIRS     = profile whitelist ∪ C2_EXEC_EXTRA   → orders, conflict
                     convergence, exposure arbitration, rotation, persistence
    EVAL_PAIRS     = full 28-pair universe when the switch is ON, else = EXEC
                     → fetch · D-Gate · MC · XGB · score · audit
    POSITION_PAIRS = EVAL_PAIRS ∪ EXEC_PAIRS             → owned-position scan,
                     exit cover, MAX_OPEN count

Acceptance (spec §5 / §9):
  * switch OFF → byte-identical baseline behaviour (EVAL == EXEC == POSITION)
  * switch ON  → audit covers 28 pairs, old-pair decisions unchanged
  * an evaluate-only candidate (SELL EUR_NZD) never affects an executable one
    (BUY AUD_NZD)
  * a held pair that fell OUT of the execution roster still enters exit mgmt

The module-level rosters are derived at import from the process env, so the
set-shape tests load the real module under different environments.  The
candidate-routing test drives the shipped `_drop_non_executable`.  No network,
no OANDA calls, no orders.

Run:  python -m pytest tests/test_c2_w6_sets.py -q
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"

# Every switch the W6 wiring reads from the process env.
C2_KEYS = (
    "C2_EVAL_ENABLED",
    "C2_CCY8_ENABLED",
    "C2_EXEC_EXTRA",
    "C2_EXEC_FULL_SCAN",
)


def _src():
    return BOT.read_text(encoding="utf-8")


def _load(env, name):
    """Exec the shipped module once with `env` applied to a clean C2 env.

    The bot parses argv at import time (unguarded `parse_args()`), so pytest's
    own arguments are hidden while the module is executed.
    """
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
def bot_off():
    return _load({}, "fx_trade_bot_v685_w6_off")


@pytest.fixture(scope="module")
def bot_on():
    return _load({"C2_EVAL_ENABLED": "1"}, "fx_trade_bot_v685_w6_on")


# ── switch OFF → zero diff against the baseline rosters ─────────────────────
def test_switch_off_is_baseline(bot_off):
    assert bot_off.C2_EVAL_ENABLED is False
    base = list(dict.fromkeys(bot_off.ALLOWED_PAIRS or bot_off.ALL_PAIRS))
    assert bot_off.EXEC_PAIRS == base
    # With the switch off EVAL/POSITION collapse onto EXEC → identical runs.
    assert bot_off.EVAL_PAIRS == bot_off.EXEC_PAIRS
    assert bot_off.POSITION_PAIRS == bot_off.EXEC_PAIRS


def test_switch_off_exec_extra_still_applies(bot_off):
    # C2_EXEC_EXTRA is independent of C2_EVAL_ENABLED: it widens the execution
    # roster only (never the mapping / ALL_PAIRS / WHITELIST).
    m = _load({"C2_EXEC_EXTRA": "EUR_NZD, AUD_NZD"}, "fx_trade_bot_v685_w6_extra")
    assert "EUR_NZD" in m.EXEC_PAIRS and "AUD_NZD" in m.EXEC_PAIRS
    assert "EUR_NZD" in m._EXEC_PAIRS_SET
    # A pair that is not a known instrument is dropped, not trusted blindly.
    m2 = _load({"C2_EXEC_EXTRA": "NOPE_XXX"}, "fx_trade_bot_v685_w6_extra_bad")
    assert "NOPE_XXX" not in m2.EXEC_PAIRS


# ── switch ON → audit covers the 28-pair universe, EXEC unchanged ───────────
def test_switch_on_eval_is_full_universe(bot_on):
    assert bot_on.C2_EVAL_ENABLED is True
    assert len(bot_on.EVAL_PAIRS) == 28
    assert set(bot_on.EVAL_PAIRS) == set(bot_on._C2_EVAL_UNIVERSE)


def test_switch_on_exec_roster_is_unchanged(bot_on, bot_off):
    # Widening evaluation must NOT widen what may be ordered.
    assert bot_on.EXEC_PAIRS == bot_off.EXEC_PAIRS
    assert set(bot_on.EXEC_PAIRS) == set(bot_on.ALLOWED_PAIRS or bot_on.ALL_PAIRS)


def test_position_pairs_is_union(bot_on):
    assert set(bot_on.POSITION_PAIRS) == set(bot_on.EVAL_PAIRS) | set(bot_on.EXEC_PAIRS)


def test_executable_is_subset_of_eval(bot_on):
    assert set(bot_on.EXEC_PAIRS) <= set(bot_on.EVAL_PAIRS)


def test_every_eval_pair_is_mappable(bot_on):
    # W1: the mapping is the union of DEFAULT ∪ EVAL_UNIVERSE — every eval pair
    # must resolve to an OANDA instrument, else scoring would silently drop it.
    assert all(bot_on.YAHOO_TO_OANDA.get(p) for p in bot_on.EVAL_PAIRS)


# ── held pair outside the execution roster stays under management ───────────
def test_held_pair_outside_exec_stays_in_position_pairs(bot_on):
    nonexec = [p for p in bot_on.EVAL_PAIRS if p not in bot_on._EXEC_PAIRS_SET]
    assert nonexec, "universe should contain evaluate-only pairs under profile default"
    # POSITION_PAIRS is the probe roster for the owned-position scan / exit cover,
    # so an evaluate-only pair's open position is still managed.
    assert set(nonexec) <= set(bot_on.POSITION_PAIRS)


# ── the required scenario: evaluate-only SELL EUR_NZD + executable BUY AUD_NZD
def _cand(pair, direction, final, oanda=None):
    """Build a Step-7 candidate 11-tuple (element [2] is the pair)."""
    return (
        -final,
        final,
        pair,
        oanda or pair,
        direction,
        1.0,   # current
        0.9,   # sl_price
        1.1,   # tp_price
        0.0,   # dec
        80.0,  # tp_pips_eff
        1000,  # size_units
    )


def test_non_executable_never_affects_executable(bot_on):
    _drop_non_executable = bot_on._drop_non_executable  # the shipped helper

    exec_set = {"AUD_NZD"}
    sell_eur_nzd = _cand("EUR_NZD", "SELL", 70.0)
    buy_aud_nzd = _cand("AUD_NZD", "BUY", 65.0)

    kept, dropped = _drop_non_executable([sell_eur_nzd, buy_aud_nzd], exec_set)

    # The evaluate-only SELL is pulled out; the executable BUY is untouched.
    assert dropped == [sell_eur_nzd]
    assert kept == [buy_aud_nzd]
    # Same object → the executable candidate is not rebuilt or mutated.
    assert kept[0] is buy_aud_nzd


def test_drop_is_noop_when_all_executable(bot_on):
    _drop_non_executable = bot_on._drop_non_executable

    a = _cand("EUR_USD", "BUY", 80.0)
    b = _cand("AUD_NZD", "SELL", 75.0)
    kept, dropped = _drop_non_executable([a, b], {"EUR_USD", "AUD_NZD"})
    assert kept == [a, b] and dropped == []


# ── source guards: pin the wiring at every consumption point ────────────────
def test_three_set_derivation_present():
    src = _src()
    assert "EXEC_PAIRS = list(dict.fromkeys(list(_EXEC_BASE) + _C2_EXEC_EXTRA))" in src
    assert "EVAL_PAIRS = list(_C2_EVAL_UNIVERSE) if C2_EVAL_ENABLED else list(EXEC_PAIRS)" in src
    assert "POSITION_PAIRS = list(dict.fromkeys(list(EVAL_PAIRS) + list(EXEC_PAIRS)))" in src


def test_eval_switch_defaults_off():
    src = _src()
    assert 'C2_EVAL_ENABLED = _c2_flag("C2_EVAL_ENABLED", False)' in src


def test_step1_eval_universe_branch_present():
    # Step 1 evaluation expands to the full universe; execution is filtered later.
    assert "selected_pairs = EVAL_PAIRS[:]" in _src()


def test_dynamic_max_open_uses_exec_pairs():
    src = _src()
    assert "[YAHOO_TO_OANDA[p] for p in EXEC_PAIRS if YAHOO_TO_OANDA.get(p)]" in src


def test_position_roster_drives_scan_and_exit_cover():
    src = _src()
    # MAX_OPEN early-gate count + minimal snapshot use POSITION_PAIRS.
    assert src.count("for _p in POSITION_PAIRS:") >= 2
    # Owned-position scan probes the position roster.
    assert 'POSITION_PAIRS if _opt("OWNED_SCAN_ALL_PAIRS", True) else selected_pairs' in src


def test_non_executable_dropped_before_convergence():
    src = _src()
    assert "_drop_non_executable(all_candidates, _exec_roster_set)" in src
    assert '_arb_reason[id(_c)] = "NOT_EXECUTABLE"' in src
    # Removal must sit AFTER the audit snapshot is taken and BEFORE the S2 gate.
    snap = src.index("_arb_candidates = list(all_candidates)")
    drop = src.index("_drop_non_executable(all_candidates, _exec_roster_set)")
    s2 = src.index("# ─── S2 · 最短持续期闸门")
    assert snap < drop < s2


def test_exec_pair_marker_guards_flip_flip_pyramid_and_held_scores():
    src = _src()
    assert "_exec_pair = pair in _exec_roster_set" in src
    # quick-flip / direction-flip / pyramiding are all gated on executability.
    assert src.count("and _exec_pair") >= 3
    # The C1 held-scores snapshot only tracks executable pairs.
    assert "if owned_trade is not None and _exec_pair:" in src


def test_c1_stats_exclude_not_executable():
    src = _src()
    assert 'if _r.get("reject_reason") == "NOT_EXECUTABLE":' in src


def test_gap_raw_prerequisite_present():
    # W5 prerequisite shipped with W6.
    assert '"gap_raw": round(float(gap), 4)' in _src()
