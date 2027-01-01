"""
Unified profile registry (v6.8.4/6.8.5) — config_bot.py reads config_profile.json.

Guards the things the 1-4 profile migration could silently break:
  1. the PROFILES contract (weights / whitelist / limits / D-GATE)
  2. the flat dict build_profile_cfg() hands to the bot at run time
  3. the "2H1" → 2 confirm-bar parse: joining all digits turns it into 21,
     which silently changes D-GATE semantics (seen as Tail(21)).

No network, no OANDA calls, no orders.

Run:  python -m pytest tests/test_unified_profiles.py -q
"""

import ast
import importlib
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"

WEIGHT_KEYS = {"S", "R", "G", "A", "X", "M"}


@pytest.fixture(scope="module")
def cb():
    return importlib.import_module("config_bot")


# ── 1) PROFILES contract ─────────────────────────────────────────────────────

def test_profiles_keys(cb):
    assert cb.PROFILE_IDS == [1, 2, 3, 4]
    assert sorted(cb.PROFILES) == ["1", "2", "3", "4"]
    required = {
        "NAME", "WEIGHTS", "MIN_CONVICTION", "MIN_GAP", "MIN_SLOPE",
        "D_GATE_ENABLED", "MAX_OPEN", "TOP_N", "ACCOUNT_SUFFIX",
    }
    for pid in cb.PROFILE_IDS:
        assert required <= set(cb.PROFILES[str(pid)]), f"profile {pid} missing keys"


def test_weights_are_normalised_and_carry_trend_g(cb):
    for pid in cb.PROFILE_IDS:
        weights = cb.PROFILES[str(pid)]["WEIGHTS"]
        assert set(weights) <= WEIGHT_KEYS
        assert "G" in weights, f"profile {pid} dropped the trend-G weight"
        assert abs(sum(weights.values()) - 1.0) < 1e-9


def test_d_gate_policy_per_profile(cb):
    """Every profile carries an explicit D-GATE switch and confirm setting."""
    for pid in cb.PROFILE_IDS:
        assert isinstance(cb.PROFILES[str(pid)]["D_GATE_ENABLED"], bool)
        cfg = cb.build_profile_cfg(pid)
        assert cfg["D_GATE_CONFIRM"] == "2H1"
        assert cfg["D_GATE_BUFFER_PCT"] == 0.15


def test_get_profile_validation(cb):
    assert cb.get_profile(2)["PROFILE_LABEL"] == "PF-B Balanced"
    assert cb.get_profile("3")["PROFILE_LABEL"] == "PF-C Conservative"
    with pytest.raises(ValueError):
        cb.get_profile(9)


def test_whitelists_cover_the_jpy_and_major_buckets(cb):
    p1 = set(cb.build_profile_cfg(1)["WHITELIST"])
    p3 = set(cb.build_profile_cfg(3)["WHITELIST"])
    p4 = set(cb.build_profile_cfg(4)["WHITELIST"])
    assert p1 == p3 == p4
    assert len(p1) == 8
    # Profile 2 evaluates a superset of the shared bucket.
    assert p1 <= set(cb.build_profile_cfg(2)["WHITELIST"])


# ── 2) The flat dict build_profile_cfg() hands to the bot ────────────────────

@pytest.mark.parametrize("pid", [1, 2, 3, 4])
def test_build_profile_cfg_is_a_flat_dict_with_runtime_values(cb, pid):
    cfg = cb.build_profile_cfg(pid)
    assert isinstance(cfg, dict)
    assert cfg["MAX_OPEN_POSITIONS"] == cfg["MAX_OPEN"]
    assert cfg["MIN_STRENGTH_GAP"] == cfg["MIN_GAP"]
    assert cfg["WEIGHT_XGB"] == cfg["WEIGHT_XGBOOST"]      # legacy alias stays in sync
    assert cfg["PROFILE_LABEL"] == cb.PROFILES[str(pid)]["NAME"]
    assert cfg["account_id_live"] and cfg["account_id_demo"]


def test_profile_behaviour_switches_stay_distinct(cb):
    """Trend-G ADX modulation is the only per-profile behaviour switch; the
    confluence switches are resolved once from global and surfaced everywhere."""
    p1 = cb.build_profile_cfg(1)
    p2 = cb.build_profile_cfg(2)
    assert p1["TREND_G_ENABLED"] is True
    assert p1["TREND_G_ADX_MODULATION"] is False
    assert p2["TREND_G_ADX_MODULATION"] is True
    assert p1["TREND_FILTER_ENABLED"] == p2["TREND_FILTER_ENABLED"]


# ── 3) D-GATE confirm-bar parsing (regression) ───────────────────────────────

@pytest.mark.parametrize("pid", [1, 2, 3, 4])
def test_d_gate_confirm_bars_parses_to_two_not_twenty_one(cb, pid):
    cfg = cb.build_profile_cfg(pid)
    confirm = cfg["D_GATE_CONFIRM"]
    assert int(str(confirm).strip().lower().split("h")[0]) == 2, (
        "join-all-digits turns '2H1' into 21 → D-GATE would require 21 confirming "
        "H1 bars instead of 2 (surfaced as Tail(21) in the DIAG line)"
    )
    assert cfg["D_GATE_BUFFER_PCT"] / 100.0 == 0.0015      # 0.15%


def test_bot_derives_confirm_bars_from_the_label_not_from_all_digits():
    """The bot's own parser must turn '2H1' into 2, never 21.

    This loads the shipped ``derive_confirm_bars`` out of the bot and exercises
    it directly, so a regression to join-all-digits (or to inlining the parse)
    fails here instead of only being checked as a string in the test.
    """
    tree = ast.parse(_src())
    fn = next(
        (
            n
            for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "derive_confirm_bars"
        ),
        None,
    )
    assert fn is not None, "derive_confirm_bars not found in the bot source"
    ns: dict = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(BOT), "exec"), ns)
    derive = ns["derive_confirm_bars"]

    assert derive("2H1") == 2
    assert derive("2h1") == 2
    assert derive(" 2H1 ") == 2
    assert derive("4H1") == 4
    # Missing / unparseable labels fall back, never crash at import time.
    assert derive(None, 7) == 7
    assert derive("", 5) == 5


# ── 4) Bot wiring ────────────────────────────────────────────────────────────

def _src():
    return BOT.read_text(encoding="utf-8")


def test_bot_no_longer_imports_the_old_profile_modules():
    src = _src()
    assert "PROFILE_MODULE" not in src
    for needle in ("import config_bot_profile2", "import config_bot_profile3"):
        assert needle not in src


def test_bot_uses_unified_loader_and_disabled_gate():
    src = _src()
    assert "config_bot.get_profile(profile_id)" in src
    assert "D-GATE: DISABLED — skipped entirely per profile config" in src
