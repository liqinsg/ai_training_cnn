"""Integration tests for the entry-anchored scale-out wiring (Stage B).

Drives ``DynamicPositionManager.update_all`` with a stubbed broker (open trades,
live price, ``reduce_position``) to assert the Stage B behaviour:

- the ladder is entry-anchored: rung k = entry ± k·tp0·pip, tp0 frozen from the
  trade's ``SO_TP0`` stamp (fallen back to the live TP order distance);
- at most ONE rung fires per cycle, with progression (rung k needs rung k-1);
- the residual NEVER drops below the min-lot floor (D5);
- state carries ``{orig, side, tp0_pips, entry, fired, floor}`` and is persisted;
- ``SCALE_OUT_ENABLED=0`` (module flag) is a zero-behaviour no-op.
"""

import json
from datetime import datetime, timezone

import pytest

import fx_trade_bot_utils_v1 as U
import utils.trading_core as tc

PAIR = "EURUSD"
INSTR = "EUR_USD"
ACCOUNT = "ACC"
KEY = f"{INSTR}|T1"
TP0 = 30
PIP = 0.0001


class _ReduceSpy:
    """Stand-in for ``trading_core.reduce_position``: records trims, shrinks held."""

    def __init__(self, holder):
        self.calls = []
        self.holder = holder

    def __call__(self, instrument, units=None, fraction=None, min_lot=1):
        self.calls.append(
            {"instrument": instrument, "units": units, "min_lot": min_lot}
        )
        if units:
            self.holder["units"] -= units
        return {"price": "1.00000", "units": str(units)}


def _install(monkeypatch, tmp_path):
    monkeypatch.setattr(U, "_SCALE_OUT_ENABLED", True)
    monkeypatch.setattr(U, "_SCALE_OUT_STATE_DIR", tmp_path)
    monkeypatch.setattr(U, "get_safe_series", lambda *a, **k: [1.0, 1.0])
    monkeypatch.setattr(U, "safe_last", lambda *a, **k: 0.0010)
    monkeypatch.setattr(U, "price_decimals", lambda pair: 5)
    monkeypatch.setattr(U, "utcnow_safe", lambda: datetime.now(timezone.utc))


def _build(
    monkeypatch,
    tmp_path,
    *,
    held,
    price,
    entry,
    side="long",
    comment="SO_TP0=30",
    tp_price=None,
    dry_run=False,
    min_lot=1,
):
    _install(monkeypatch, tmp_path)
    holder = {"units": held}
    spy = _ReduceSpy(holder)
    monkeypatch.setattr(tc, "reduce_position", spy)

    mgr = U.DynamicPositionManager(
        api=None,
        account_id=ACCOUNT,
        timeframe="1H",
        max_hold_bars=12,
        dry_run=dry_run,
        enabled=False,
        scale_out_min_lot=min_lot,
    )

    def _trades(instrument):
        return [
            {
                "id": "T1",
                "currentUnits": str(
                    holder["units"] if side == "long" else -holder["units"]
                ),
                "price": str(entry),
                "openTime": datetime.now(timezone.utc).isoformat(),
                "clientExtensions": ({"comment": comment} if comment else {}),
                "stopLossOrder": None,
                "takeProfitOrder": (
                    {"price": str(tp_price)} if tp_price is not None else None
                ),
            }
        ]

    mgr._get_open_trades = _trades
    mgr._current_price = lambda instrument, s: price
    pair_data = {PAIR: {"oanda": INSTR, "df": None}}
    return mgr, spy, holder, pair_data


def _state(tmp_path):
    path = tmp_path / f"scale_out_state_{ACCOUNT}.json"
    return json.loads(path.read_text()) if path.exists() else {}


# --------------------------------------------------------------------------
# one rung per cycle + progression
# --------------------------------------------------------------------------
def test_single_cycle_fires_only_lowest_crossed_rung(monkeypatch, tmp_path):
    # price 1.1070 is above rung0 (1.1030) AND rung1 (1.1060) — but only rung0
    # may fire this cycle (D3).
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=10000, price=1.1070, entry=1.1000
    )
    mgr.update_all(pd)
    assert len(spy.calls) == 1
    assert spy.calls[0]["units"] == round(10000 / 3)
    assert holder["units"] == 10000 - round(10000 / 3)
    assert _state(tmp_path)[KEY]["fired"] == [0]


def test_progression_across_cycles(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=9000, price=1.1100, entry=1.1000
    )
    mgr.update_all(pd)
    assert _state(tmp_path)[KEY]["fired"] == [0]
    mgr.update_all(pd)
    assert _state(tmp_path)[KEY]["fired"] == [0, 1]
    mgr.update_all(pd)
    assert _state(tmp_path)[KEY]["fired"] == [0, 1, 2]
    assert len(spy.calls) == 3
    # last trim is clamped by the residual floor (9000 → 1 unit)
    assert [c["units"] for c in spy.calls] == [3000, 3000, 2999]
    assert holder["units"] == 1


def test_never_zero_after_full_ladder(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=10000, price=1.1100, entry=1.1000
    )
    for _ in range(5):
        mgr.update_all(pd)
    assert holder["units"] == 1  # residual floor, never 0
    assert len(spy.calls) == 3  # exactly the three rungs, once each
    assert sum(c["units"] for c in spy.calls) == 9999


def test_floor_blocks_further_trim(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=1, price=1.1100, entry=1.1000, min_lot=1
    )
    mgr.update_all(pd)
    assert spy.calls == []
    assert _state(tmp_path)[KEY]["fired"] == []


# --------------------------------------------------------------------------
# tp0 source / ladder anchoring
# --------------------------------------------------------------------------
def test_tp0_falls_back_to_tp_order(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch,
        tmp_path,
        held=10000,
        price=1.1100,
        entry=1.1000,
        comment=None,
        tp_price=1.1030,  # 30p above entry
    )
    mgr.update_all(pd)
    st = _state(tmp_path)[KEY]
    assert st["tp0_pips"] == pytest.approx(30.0)
    assert st["entry"] == pytest.approx(1.1000)
    assert st["fired"] == [0]


def test_no_tp0_means_no_ladder(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=10000, price=1.1100, entry=1.1000, comment=None
    )
    mgr.update_all(pd)
    assert spy.calls == []
    assert _state(tmp_path) == {}


def test_short_ladder_below_entry(monkeypatch, tmp_path):
    # short at 1.1000, tp0=30p → rungs 1.0970/1.0940/1.0910; 1.0930 crosses rung0.
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=10000, price=1.0930, entry=1.1000, side="short"
    )
    mgr.update_all(pd)
    assert len(spy.calls) == 1
    assert spy.calls[0]["units"] == 3333


# --------------------------------------------------------------------------
# state / floor contract
# --------------------------------------------------------------------------
def test_state_schema_and_floor_passed_to_reduce(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=10000, price=1.1100, entry=1.1000, min_lot=1000
    )
    mgr.update_all(pd)
    st = _state(tmp_path)[KEY]
    assert set(st) == {"orig", "side", "tp0_pips", "entry", "fired", "floor"}
    assert st["orig"] == 10000
    assert st["side"] == "long"
    assert st["tp0_pips"] == pytest.approx(30.0)
    assert st["floor"] == 1000
    assert spy.calls[0]["min_lot"] == 1000
    assert spy.calls[0]["units"] == 3333  # min(3333, 10000-1000)


# --------------------------------------------------------------------------
# gating
# --------------------------------------------------------------------------
def test_dry_run_does_not_trim(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=10000, price=1.1100, entry=1.1000, dry_run=True
    )
    mgr.update_all(pd)
    assert spy.calls == []
    assert _state(tmp_path) == {}


def test_disabled_flag_is_noop(monkeypatch, tmp_path):
    mgr, spy, holder, pd = _build(
        monkeypatch, tmp_path, held=10000, price=1.1100, entry=1.1000
    )
    monkeypatch.setattr(U, "_SCALE_OUT_ENABLED", False)
    mgr.update_all(pd)
    assert spy.calls == []
    assert _state(tmp_path) == {}


# --------------------------------------------------------------------------
# SO_TP0 token parsing
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "blob,expected",
    [
        ("SO_TP0=30", 30.0),
        ("note;SO_TP0=45;x", 45.0),
        ("SO_TP0=30,OTHER=1", 30.0),
        ("so_tp0=12", 12.0),
        ("SO_TP0=0", None),
        ("SO_TP0=abc", None),
        ("no token here", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_so_tp0(blob, expected):
    assert U._parse_so_tp0(blob) == expected
