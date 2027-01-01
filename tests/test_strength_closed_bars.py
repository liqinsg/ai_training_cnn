"""行为测试：强弱矩阵只吃「已收盘」bar（实盘 = P3 回放口径）。

实盘 `get_candles` 原样返回 OANDA candles，最后一根常是正在形成的
`complete=False`（`get_pair_momentum` 取 `closes[-1]` 会吃到它）。而 P3 回放
只喂 as-of 前已收盘的 bar。两边口径必须一致，回放定的 S 除数才能直接用于实盘。

Run:  python -m pytest tests/test_strength_closed_bars.py -q
"""
from __future__ import annotations

import pytest

from utils import strategy_helpers as sh

_NEEDED = sh.STRENGTH_SLOW_LOOKBACK + sh.STRENGTH_ATR_PERIOD + 5


def _bar(close: float, complete: bool = True) -> dict:
    s = str(close)
    return {"mid": {"o": s, "h": s, "l": s, "c": s}, "complete": complete}


def _series(n: int) -> list:
    """n 根已收盘 bar，收盘价单调整，保证 ATR > 0。"""
    return [_bar(1.0 + i * 0.001) for i in range(n)]


def test_incomplete_last_bar_is_ignored(monkeypatch):
    """末根 complete=False 必须被忽略：动量按最后一根已收盘 bar 算。"""
    full = _series(_NEEDED)
    sent = full + [_bar(9.9, complete=False)]  # 多一根未收盘、且价格明显异动

    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: sent)
    with_incomplete = sh.get_pair_momentum("EUR_USD", "H4")

    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: full)
    baseline = sh.get_pair_momentum("EUR_USD", "H4")

    assert with_incomplete == pytest.approx(baseline)


def test_filtering_below_threshold_returns_none(monkeypatch):
    """丢完未收盘 bar 后不足 SLOW_LOOKBACK+1 根 → 返回 None（不硬算）。"""
    sent = _series(sh.STRENGTH_SLOW_LOOKBACK) + [_bar(9.9, complete=False)]
    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: sent)
    assert sh.get_pair_momentum("EUR_USD", "H4") is None


def test_all_complete_series_is_unchanged(monkeypatch):
    """全已收盘 → 过滤是 no-op，行为与改动前一致。"""
    full = _series(_NEEDED)
    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: full)
    assert sh.get_pair_momentum("EUR_USD", "H4") is not None
