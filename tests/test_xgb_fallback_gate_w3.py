"""
C2 W3 — XGB fallback gate in `calc_weighted_score` (fx_trade_bot_v685.py).

Defect being fixed:
    The X fallback was gated by `if X == 0.0 or _xgb_missing:`, so a *genuine*
    X == 0.0 was rewritten as if the model were missing.  Worse, `_xgb_missing`
    is `_opt("XGB_MISSING_NEUTRAL", True) and (xgb_prob is None)`, which is
    always False when the switch is off — a missing-model SELL then scored the
    full X = 100 instead of falling back.

Fix:
    Capture `_xgb_none = xgb_prob is None` BEFORE the None→0.0 override and gate
    the fallback on that raw flag only.

    X is built from `_xgb_aligned = p_up` (BUY) or `1 - p_up` (SELL):
        BUY  + 0.0 → X = 0     (genuine; must NOT fall back)
        SELL + 1.0 → X = 0     (genuine; must NOT fall back)
        SELL + 0.0 → X = 100   (genuine; unchanged)
        None       → fallback  (model unavailable, switch on or off)

The behavioural cases below drive the SHIPPED function (imported from the real
module), not a copy of its expressions — so they fail if the shipped X logic
drifts.  Consensus is switched off for the call so the direction resolves from
the sign of `gap`, letting us reach the X computation with a fixed direction.

No network, no OANDA calls, no orders.

Run:  python -m pytest tests/test_xgb_fallback_gate_w3.py -q
"""

import importlib.util
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"

OVERRIDE = "xgb_prob = xgb_prob if xgb_prob is not None else 0.0"
FALLBACK_EXPR = "X = max(0.0, min(100.0, S * 0.3 + R * 0.3))"

# gap = ±3.5 → S = 100.0 ; rsi_val = 100 → R = 100.0 ; so the synthetic
# fallback is exactly (100*0.3 + 100*0.3) = 60.0.
GAP = 3.5
RSI = 100.0
FALLBACK = 60.0


def _src():
    return BOT.read_text(encoding="utf-8")


# ── source guards (pin the shipped gate) ────────────────────────────────────
def test_gate_is_raw_none_only():
    src = _src()
    assert "_xgb_none = xgb_prob is None" in src, "raw-None flag missing"
    assert "if _xgb_none:" in src, "X fallback is no longer gated on the raw None"
    assert "if X == 0.0 or _xgb_missing:" not in src, "the buggy X == 0.0 gate is back"


def test_raw_none_flag_is_captured_before_the_override():
    src = _src()
    assert OVERRIDE in src
    assert src.index("_xgb_none = xgb_prob is None") < src.index(OVERRIDE), (
        "_xgb_none must be recorded before xgb_prob is coerced from None to 0.0"
    )


def test_synthetic_fallback_is_preserved():
    assert FALLBACK_EXPR in _src(), "the synthetic X fallback was removed"


# ── behavioural coverage: drive the real calc_weighted_score ────────────────
@pytest.fixture(scope="module")
def bot():
    """Import the shipped module once and hand it to the behavioural tests.

    The bot parses argv at import time (unguarded `parse_args()`), so pytest's
    own arguments are hidden while the module is executed.
    """
    spec = importlib.util.spec_from_file_location("fx_trade_bot_v685_w3", BOT)
    module = importlib.util.module_from_spec(spec)
    saved_argv = sys.argv
    sys.argv = ["fx_trade_bot_v685.py"]
    try:
        spec.loader.exec_module(module)
    finally:
        sys.argv = saved_argv
    return module


def _shipped_x(bot, xgb_prob, direction):
    """Run the real `calc_weighted_score` and read its X component back.

    `REQUIRE_DIRECTION_CONSENSUS` is forced off so the direction is taken from
    the sign of `gap` (BUY for gap > 0, SELL for gap < 0), which lets the call
    reach the X computation without constructing a full 3-voter consensus.
    """
    prev = bot.REQUIRE_DIRECTION_CONSENSUS
    bot.REQUIRE_DIRECTION_CONSENSUS = False
    try:
        d, parts = bot.calc_weighted_score(
            pair="EUR_USD",
            gap=GAP if direction == "BUY" else -GAP,
            rsi_val=RSI,
            adx_val=20.0,
            xgb_prob=xgb_prob,
            mc_pct_up=50.0,
        )
    finally:
        bot.REQUIRE_DIRECTION_CONSENSUS = prev
    assert d == direction, f"unexpected direction {d!r} for gap sign"
    return parts["X"]


def test_buy_with_p_up_zero_keeps_its_zero(bot):
    # A genuine P(up)=0.0 must NOT be rewritten as the synthetic fallback.
    assert _shipped_x(bot, 0.0, "BUY") == 0.0


def test_sell_with_p_up_one_keeps_its_zero(bot):
    assert _shipped_x(bot, 1.0, "SELL") == 0.0


def test_sell_with_p_up_zero_is_full_credit(bot):
    assert _shipped_x(bot, 0.0, "SELL") == 100.0


def test_missing_model_falls_back_with_switch_on(bot, monkeypatch):
    monkeypatch.delenv("OPT_XGB_MISSING_NEUTRAL", raising=False)
    assert _shipped_x(bot, None, "BUY") == pytest.approx(FALLBACK, abs=0.1)
    assert _shipped_x(bot, None, "SELL") == pytest.approx(FALLBACK, abs=0.1)


def test_missing_model_falls_back_with_switch_off(bot, monkeypatch):
    # With OPT_XGB_MISSING_NEUTRAL off the old code let a missing SELL score
    # X=100; the fix must return the same fallback as with the switch on.
    monkeypatch.setenv("OPT_XGB_MISSING_NEUTRAL", "0")
    assert _shipped_x(bot, None, "BUY") == pytest.approx(FALLBACK, abs=0.1)
    assert _shipped_x(bot, None, "SELL") == pytest.approx(FALLBACK, abs=0.1)


def test_interior_probabilities_are_unchanged(bot):
    for p in (0.2, 0.5, 0.8):
        assert _shipped_x(bot, p, "BUY") == pytest.approx(p * 100.0, abs=0.1)
        assert _shipped_x(bot, p, "SELL") == pytest.approx((1.0 - p) * 100.0, abs=0.1)
