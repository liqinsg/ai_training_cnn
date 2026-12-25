"""Unit tests for the entry-anchored scale-out ladder (Stage A).

Covers:
- ``scale_out_targets``: rung公式 entry ± k·tp0·pip、单调性、盈利侧、非法输入。
- ``reduce_position``: 地板 clamp（永不归零，保留 min_lot）。
"""

import pytest

import utils.trading_core as tc


PIP_STD = 0.0001
PIP_JPY = 0.01
FRAC = 1.0 / 3.0


# --------------------------------------------------------------------------
# scale_out_targets
# --------------------------------------------------------------------------
def test_long_ladder_prices():
    ladder = tc.scale_out_targets(1.1000, 30, "BUY", PIP_STD)
    assert ladder == [
        (pytest.approx(1.1015), pytest.approx(FRAC)),
        (pytest.approx(1.1030), pytest.approx(FRAC)),
        (pytest.approx(1.1060), pytest.approx(FRAC)),
    ]


def test_short_ladder_mirrors_below_entry():
    ladder = tc.scale_out_targets(1.1000, 30, "SELL", PIP_STD)
    assert ladder == [
        (pytest.approx(1.0985), pytest.approx(FRAC)),
        (pytest.approx(1.0970), pytest.approx(FRAC)),
        (pytest.approx(1.0940), pytest.approx(FRAC)),
    ]


def test_ladder_is_monotonic_and_on_profit_side():
    entry, tp0, pip = 1.2000, 25, PIP_STD
    long_prices = [p for p, _ in tc.scale_out_targets(entry, tp0, "LONG", pip)]
    short_prices = [p for p, _ in tc.scale_out_targets(entry, tp0, "SHORT", pip)]

    assert all(p > entry for p in long_prices)
    assert all(p < entry for p in short_prices)
    # strictly increasing distance from entry, k = 0.5,1,2
    assert long_prices == [entry + k * tp0 * pip for k in (0.5, 1, 2)]
    assert short_prices == [entry - k * tp0 * pip for k in (0.5, 1, 2)]


def test_ladder_fractions_sum_to_one():
    ladder = tc.scale_out_targets(150.0, 30, "BUY", PIP_JPY)
    assert sum(frac for _, frac in ladder) == pytest.approx(1.0)
    assert [p for p, _ in ladder] == [
        pytest.approx(150.15),
        pytest.approx(150.30),
        pytest.approx(150.60),
    ]


@pytest.mark.parametrize(
    "tp0,pip",
    [(0, PIP_STD), (-5, PIP_STD), (30, 0), (30, -0.0001), (None, PIP_STD), (30, None)],
)
def test_invalid_inputs_return_empty_ladder(tp0, pip):
    assert tc.scale_out_targets(1.1000, tp0, "BUY", pip) == []


# --------------------------------------------------------------------------
# reduce_position — residual floor (never zero)
# --------------------------------------------------------------------------
class _FakeClient:
    def __init__(self):
        self.last_payload = None
        self.last_endpoint = None

    def request(self, endpoint):
        self.last_payload = endpoint.data
        self.last_endpoint = endpoint
        return {"orderFillTransaction": {"price": "1.00000"}}


def _position(long_units=0, short_units=0):
    return {
        "long": {"units": str(long_units)},
        "short": {"units": str(short_units)},
    }


def _run_reduce(monkeypatch, *, long_units=0, short_units=0, **kwargs):
    monkeypatch.setattr(
        tc,
        "get_open_position",
        lambda instrument, api=None, account_id=None: _position(
            long_units, short_units
        ),
    )
    fake = _FakeClient()
    monkeypatch.setattr(tc, "oanda_client", fake)
    result = tc.reduce_position("EUR_USD", **kwargs)
    return result, fake.last_payload


def _sent_units(payload):
    return int(payload["order"]["units"])


def test_full_close_clamped_to_floor(monkeypatch):
    # Held 10000, asked to close everything, floor=1 → keep 1 unit (trim 9999).
    result, payload = _run_reduce(monkeypatch, long_units=10000, units=10000, min_lot=1)
    assert result is not None
    assert _sent_units(payload) == -9999  # long closes with a SELL


def test_live_min_lot_floor(monkeypatch):
    result, payload = _run_reduce(monkeypatch, long_units=10000, units=10000, min_lot=1000)
    assert result is not None
    assert _sent_units(payload) == -9000


def test_short_position_sign(monkeypatch):
    result, payload = _run_reduce(
        monkeypatch, short_units=-10000, units=10000, min_lot=1
    )
    assert result is not None
    assert _sent_units(payload) == 9999  # short closes with a BUY


def test_small_position_with_large_floor_is_noop(monkeypatch):
    # Held 1000, floor=1000 → nothing to trim; no order sent.
    result, payload = _run_reduce(monkeypatch, long_units=1000, units=500, min_lot=1000)
    assert result is None
    assert payload is None


def test_held_equals_floor_is_noop(monkeypatch):
    result, payload = _run_reduce(monkeypatch, long_units=1, units=1, min_lot=1)
    assert result is None
    assert payload is None


def test_fraction_records_partial_trim(monkeypatch):
    result, payload = _run_reduce(
        monkeypatch, long_units=10000, fraction=0.333, min_lot=1
    )
    assert result is not None
    assert _sent_units(payload) == -3330


def test_fraction_out_of_range_rejected(monkeypatch):
    result, payload = _run_reduce(monkeypatch, long_units=10000, fraction=1.0, min_lot=1)
    assert result is None
    assert payload is None


def test_both_units_and_fraction_rejected(monkeypatch):
    result, payload = _run_reduce(
        monkeypatch, long_units=10000, units=5, fraction=0.5, min_lot=1
    )
    assert result is None
    assert payload is None


def test_reduce_uses_explicit_client_and_account(monkeypatch):
    # P1 regression: the trim must hit the caller's account + client, not the
    # module-level OANDA_ENV defaults (which would trim the wrong account).
    seen = {}

    def _gop(instrument, api=None, account_id=None):
        seen["api"] = api
        seen["account_id"] = account_id
        return _position(long_units=10000)

    monkeypatch.setattr(tc, "get_open_position", _gop)
    fake = _FakeClient()
    result = tc.reduce_position(
        "EUR_USD", units=1000, min_lot=1, api=fake, account_id="ACC-42"
    )
    assert result is not None
    assert seen["api"] is fake
    assert seen["account_id"] == "ACC-42"
    # the order itself is addressed to the same account
    assert "ACC-42" in fake.last_endpoint._endpoint


def test_reduce_falls_back_to_module_client_and_account(monkeypatch):
    # Backward compatibility: omitting both args keeps the module-level OANDA_ENV
    # client/account (existing callers must not break).
    seen = {}

    def _gop(instrument, api=None, account_id=None):
        seen["api"] = api
        seen["account_id"] = account_id
        return _position(long_units=10000)

    monkeypatch.setattr(tc, "get_open_position", _gop)
    fake = _FakeClient()
    monkeypatch.setattr(tc, "oanda_client", fake)
    monkeypatch.setattr(tc, "OANDA_ACCOUNT_ID", "MOD-DEFAULT")
    result = tc.reduce_position("EUR_USD", units=1000, min_lot=1)
    assert result is not None
    assert seen["api"] is fake
    assert seen["account_id"] == "MOD-DEFAULT"
    assert "MOD-DEFAULT" in fake.last_endpoint._endpoint
