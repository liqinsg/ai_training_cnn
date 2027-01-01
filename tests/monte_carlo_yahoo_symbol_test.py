"""Regression tests for Yahoo Finance ticker normalization."""

import ast
from pathlib import Path

import pandas as pd
import pytest

from utils.prob_zone_sizing import to_mc_key


SCRIPT = Path(__file__).resolve().parent.parent / "fx_h4_monte_carlo.py"


class FakeYahooFinance:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.calls = []

    def download(self, symbol, **kwargs):
        self.calls.append((symbol, kwargs))
        return next(self.frames)


class RealisticYahooFinance:
    """Mimics yfinance's default column layout.

    By default yfinance returns a two-level (MultiIndex) column frame, e.g.
    ``(Close, EURUSD=X)``; passing ``multi_level_index=False`` keeps the columns
    flat. The fetch code slices ``df[["Open", ...]]`` and resamples, both of which
    only work on the flat layout — so this double fails the same way the real
    library does when the flag is missing.
    """

    def __init__(self, frames, symbol):
        self.frames = iter(frames)
        self.symbol = symbol
        self.calls = []

    def download(self, symbol, **kwargs):
        self.calls.append((symbol, kwargs))
        df = next(self.frames).copy()
        if kwargs.get("multi_level_index", True):
            df.columns = pd.MultiIndex.from_product([df.columns, [symbol]])
        return df


def _ohlc(n, freq):
    return pd.DataFrame(
        {
            "Open": [1.0 + i for i in range(n)],
            "High": [1.2 + i for i in range(n)],
            "Low": [0.9 + i for i in range(n)],
            "Close": [1.1 + i for i in range(n)],
        },
        index=pd.date_range("2026-01-01", periods=n, freq=freq),
    )


def _load_fetch_h4_data(fake_yf):
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "fetch_h4_data"
    )
    namespace = {
        "yf": fake_yf,
        "pd": pd,
        "to_mc_key": to_mc_key,
        "LOOKBACK_H4": 2,
    }
    exec(
        compile(ast.Module(body=[function], type_ignores=[]), str(SCRIPT), "exec"),
        namespace,
    )
    return namespace["fetch_h4_data"]


@pytest.mark.parametrize(
    ("pair", "yahoo_symbol"),
    [
        ("EUR_USD", "EURUSD=X"),
        ("GBP_JPY", "GBPJPY=X"),
    ],
)
def test_fetch_h4_data_translates_oanda_pair_for_yahoo(pair, yahoo_symbol):
    frame = pd.DataFrame(
        {
            "Open": [1.0, 1.1],
            "High": [1.2, 1.3],
            "Low": [0.9, 1.0],
            "Close": [1.1, 1.2],
        }
    )
    yahoo = FakeYahooFinance([frame])

    result = _load_fetch_h4_data(yahoo)(pair)

    assert not result.empty
    assert yahoo.calls[0][0] == yahoo_symbol
    assert len(yahoo.calls) == 1
    assert yahoo.calls[0][1].get("multi_level_index") is False


def test_fetch_h4_data_uses_yahoo_symbol_for_fallback_download_too():
    yahoo = FakeYahooFinance([pd.DataFrame(), pd.DataFrame()])

    result = _load_fetch_h4_data(yahoo)("EUR_USD")

    assert result.empty
    assert [call[0] for call in yahoo.calls] == ["EURUSD=X", "EURUSD=X"]
    assert all(call[1].get("multi_level_index") is False for call in yahoo.calls)


def test_two_level_columns_are_disabled_so_the_4h_path_slices_cleanly():
    """With yfinance's default two-level columns, df[["Open", ...]] fails; the
    flag must be set so the 4h path returns flat OHLC."""
    yahoo = RealisticYahooFinance([_ohlc(2, "4h")], "EURUSD=X")

    result = _load_fetch_h4_data(yahoo)("EUR_USD")  # LOOKBACK_H4 == 2

    assert list(result.columns) == ["Open", "High", "Low", "Close"]
    assert len(result) == 2


def test_two_level_columns_are_disabled_so_the_1h_fallback_resamples():
    """The 1h→4h fallback also slices and resamples; two-level columns make it
    raise (caught → empty frame → pair silently skipped)."""
    frames = [_ohlc(0, "4h"), _ohlc(4, "1h")]  # 4h too short → 1h fallback
    yahoo = RealisticYahooFinance(frames, "EURUSD=X")

    result = _load_fetch_h4_data(yahoo)("EUR_USD")

    assert not result.empty
    assert list(result.columns) == ["Open", "High", "Low", "Close"]
    assert len(yahoo.calls) == 2
