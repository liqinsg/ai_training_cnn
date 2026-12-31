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

No network, no OANDA calls, no orders.

Run:  python -m pytest tests/test_xgb_fallback_gate_w3.py -q
"""

import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"

OVERRIDE = "xgb_prob = xgb_prob if xgb_prob is not None else 0.0"
FALLBACK_EXPR = "X = max(0.0, min(100.0, S * 0.3 + R * 0.3))"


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


# ── behavioural replica of the shipped expressions ──────────────────────────
def _x_raw(xgb_prob, direction):
    """`_xgb_p_up`/`_xgb_aligned`/`X =` from the shipped code (None already→0.0)."""
    p_up = xgb_prob or 0.0
    aligned = p_up if direction == "BUY" else (1.0 - p_up)
    return max(0.0, min(100.0, aligned * 100.0))


def _x_new(xgb_prob, direction, s, r):
    """After W3: gate on the raw None only."""
    xgb_none = xgb_prob is None
    x = _x_raw(xgb_prob, direction)
    if xgb_none:
        x = max(0.0, min(100.0, s * 0.3 + r * 0.3))
    return x


def _x_old(xgb_prob, direction, s, r, xgb_missing_neutral=True):
    """Before W3: `if X == 0.0 or _xgb_missing:`."""
    xgb_missing = xgb_missing_neutral and (xgb_prob is None)
    x = _x_raw(xgb_prob, direction)
    if x == 0.0 or xgb_missing:
        x = max(0.0, min(100.0, s * 0.3 + r * 0.3))
    return x


S, R = 80.0, 40.0
FALLBACK = max(0.0, min(100.0, S * 0.3 + R * 0.3))  # 36.0


def test_buy_with_p_up_zero_keeps_its_zero():
    assert _x_new(0.0, "BUY", S, R) == 0.0
    # The old gate wrongly rewrote the genuine 0.0 as the synthetic fallback.
    assert _x_old(0.0, "BUY", S, R) == pytest.approx(FALLBACK)


def test_sell_with_p_up_one_keeps_its_zero():
    assert _x_new(1.0, "SELL", S, R) == 0.0
    assert _x_old(1.0, "SELL", S, R) == pytest.approx(FALLBACK)


def test_sell_with_p_up_zero_is_full_credit_in_both():
    assert _x_new(0.0, "SELL", S, R) == 100.0
    assert _x_old(0.0, "SELL", S, R) == 100.0


def test_missing_model_falls_back_with_switch_on_and_off():
    for switch in (True, False):
        assert _x_new(None, "BUY", S, R) == pytest.approx(FALLBACK)
        assert _x_new(None, "SELL", S, R) == pytest.approx(FALLBACK)
    # Old behaviour when the switch was off: the missing SELL scored full X=100.
    assert _x_old(None, "SELL", S, R, xgb_missing_neutral=False) == 100.0
    assert _x_old(None, "BUY", S, R, xgb_missing_neutral=False) == pytest.approx(FALLBACK)


def test_only_a_genuine_zero_or_missing_changes():
    """Sanity: interior probabilities are untouched by the fix."""
    for p in (0.2, 0.5, 0.8):
        for direction in ("BUY", "SELL"):
            assert _x_new(p, direction, S, R) == _x_old(p, direction, S, R)
