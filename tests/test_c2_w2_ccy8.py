"""
C2 W2 — NZD/CAD strength layer, path A (utils/strategy_helpers.py).

Spec: docs/C2/C2_DEVELOPMENT_SPEC_v2_20261231.md §W2 (L97-103).

Path A: with `C2_CCY8_ENABLED` on, `build_strength_matrix(c2_ccy8=True)` adds the
NZD/CAD anchor pairs (NZD_USD, USD_CAD, NZD_JPY, CAD_JPY, AUD_NZD, NZD_CAD) but
credits ONLY the NZD/CAD leg of each — the original 6 currencies keep
byte-identical samples and scores. A no-sample NZD/CAD is dropped from the result
so any pair using it falls to STRENGTH_MISSING instead of a fake 0.0.

Acceptance (spec §W2):
  * original 6 currencies:字段逐字段 identical with the switch on/off
  * NZD/CAD present with the correct sign; samples > 0 when momentum exists
  * no-sample NZD/CAD → removed from scores (→ STRENGTH_MISSING downstream)
  * all 28 eval pairs get a non-None gap once NZD/CAD are present

`get_pair_momentum` is mocked so the assertions are exact and offline.

Run:  python -m pytest tests/test_c2_w2_ccy8.py -q
"""

import json
from pathlib import Path

import pytest

from utils import strategy_helpers as sh
from utils.entry_arbitration import strength_gap
from utils.strategy_config import CURRENCIES, C2_CCY8_CURRENCIES

BASE_DIR = Path(__file__).resolve().parent.parent
EVAL_UNIVERSE = json.loads((BASE_DIR / "forex_pairs.json").read_text(encoding="utf-8"))[
    "EVAL_UNIVERSE"
]

# Deterministic per-pair momentum (same for every timeframe). Values chosen so
# the NZD/CAD signs are unambiguous.
MOM = {
    "AUD_USD": -1.0,
    "EUR_USD": 1.0,
    "GBP_USD": 2.0,
    "EUR_JPY": 1.5,
    "USD_JPY": 0.5,
    "AUD_JPY": -0.5,
    "USD_CHF": 0.25,
    "GBP_JPY": 1.0,
    # extension anchors
    "NZD_USD": 3.0,   # NZD strong vs USD
    "USD_CAD": 0.5,   # CAD weak
    "NZD_JPY": 2.0,   # NZD strong vs JPY
    "CAD_JPY": -1.0,  # CAD weak vs JPY
    "AUD_NZD": 0.5,   # NZD weak vs AUD
    "NZD_CAD": 1.0,   # NZD strong vs CAD
}


@pytest.fixture
def mom(monkeypatch):
    def fake(pair, granularity):
        return MOM.get(pair)

    monkeypatch.setattr(sh, "get_pair_momentum", fake)
    return MOM


def test_default_arg_is_baseline(mom):
    # No argument → 6-currency matrix, exactly as before C2.
    assert set(sh.build_strength_matrix().keys()) == set(CURRENCIES)
    assert set(sh.build_strength_matrix(c2_ccy8=False).keys()) == set(CURRENCIES)


def test_original_six_are_byte_identical(mom):
    off = sh.build_strength_matrix(c2_ccy8=False)
    on = sh.build_strength_matrix(c2_ccy8=True)
    for c in CURRENCIES:
        assert on[c] == off[c], f"{c} changed when the NZD/CAD layer was enabled"


def test_nzd_cad_present_with_correct_sign(mom):
    on = sh.build_strength_matrix(c2_ccy8=True)
    assert set(C2_CCY8_CURRENCIES) <= set(on.keys())
    # NZD is net long (base in NZD_USD/NZD_JPY/NZD_CAD) → positive.
    assert on["NZD"] > 0
    # CAD is net short (quote in USD_CAD, base only in the weak CAD_JPY) → negative.
    assert on["CAD"] < 0


def test_extension_pairs_do_not_touch_original_legs(mom):
    # USD is the quote of NZD_USD and the base of the extension USD_CAD: the
    # extension pairs must not add to USD at all.
    off = sh.build_strength_matrix(c2_ccy8=False)
    on = sh.build_strength_matrix(c2_ccy8=True)
    assert on["USD"] == off["USD"]
    assert on["JPY"] == off["JPY"]
    assert on["AUD"] == off["AUD"]


def test_no_sample_nzd_cad_is_dropped(monkeypatch):
    # Only the original pairs have data → NZD/CAD get no samples → dropped.
    orig = set(sh.STRENGTH_PAIRS)

    def fake(pair, granularity):
        return MOM.get(pair) if pair in orig else None

    monkeypatch.setattr(sh, "get_pair_momentum", fake)
    on = sh.build_strength_matrix(c2_ccy8=True)
    assert "NZD" not in on
    assert "CAD" not in on


def test_all_28_pairs_get_a_gap_when_ccy8_on(mom):
    on = sh.build_strength_matrix(c2_ccy8=True)
    for pair in EVAL_UNIVERSE:
        base, quote = pair.split("_")
        assert strength_gap(on, base, quote) is not None, f"{pair} has no gap"


def test_nzd_cad_pairs_get_no_gap_when_ccy8_off(mom):
    off = sh.build_strength_matrix(c2_ccy8=False)
    for pair in EVAL_UNIVERSE:
        base, quote = pair.split("_")
        if "NZD" in (base, quote) or "CAD" in (base, quote):
            assert strength_gap(off, base, quote) is None, f"{pair} should be STRENGTH_MISSING"
