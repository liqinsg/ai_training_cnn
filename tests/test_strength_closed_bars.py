"""行为测试：强弱矩阵「只吃已收盘 bar」开关（STRENGTH_CLOSED_BARS_ONLY，默认关）。

实盘 `get_candles` 原样返回 OANDA candles，最后一根常是正在形成的
`complete=False`（`get_pair_momentum` 取 `closes[-1]` 会吃到它）。而 P3 回放
只喂 as-of 前已收盘的 bar。两边口径必须一致，回放定的 S 除数才能直接用于实盘。

开关语义（`utils.strategy_helpers.STRENGTH_CLOSED_BARS_ONLY`）：
  开   → 丢弃未收盘 bar（complete=False），与 P3 回放口径一致；
  关   → 不过滤，保持历史行为（默认）。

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


def test_switch_defaults_off():
    """默认关：环境/配置未开启时模块级开关为 False（见任务要求 3）。"""
    assert sh.STRENGTH_CLOSED_BARS_ONLY is False


# ── 开关 开：丢弃未收盘 bar（= P3 回放口径） ────────────────────────────────

def test_on_incomplete_last_bar_is_ignored(monkeypatch):
    """开：末根 complete=False 必须被忽略：动量按最后一根已收盘 bar 算。"""
    monkeypatch.setattr(sh, "STRENGTH_CLOSED_BARS_ONLY", True)
    full = _series(_NEEDED)
    sent = full + [_bar(9.9, complete=False)]  # 多一根未收盘、且价格明显异动

    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: sent)
    with_incomplete = sh.get_pair_momentum("EUR_USD", "H4")

    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: full)
    baseline = sh.get_pair_momentum("EUR_USD", "H4")

    assert with_incomplete == pytest.approx(baseline)


def test_on_filtering_below_threshold_returns_none(monkeypatch):
    """开：丢完未收盘 bar 后不足 SLOW_LOOKBACK+1 根 → 返回 None（不硬算）。"""
    monkeypatch.setattr(sh, "STRENGTH_CLOSED_BARS_ONLY", True)
    sent = _series(sh.STRENGTH_SLOW_LOOKBACK) + [_bar(9.9, complete=False)]
    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: sent)
    assert sh.get_pair_momentum("EUR_USD", "H4") is None


def test_on_all_complete_series_is_unchanged(monkeypatch):
    """开：全已收盘 → 过滤是 no-op，正常返回。"""
    monkeypatch.setattr(sh, "STRENGTH_CLOSED_BARS_ONLY", True)
    full = _series(_NEEDED)
    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: full)
    assert sh.get_pair_momentum("EUR_USD", "H4") is not None


# ── 开关 关（默认）：与旧行为一致，不过滤 ───────────────────────────────────

def test_off_keeps_incomplete_last_bar(monkeypatch):
    """关：末根 complete=False 照吃 —— 结果随该未收盘 bar 的收盘价变化。"""
    monkeypatch.setattr(sh, "STRENGTH_CLOSED_BARS_ONLY", False)
    full = _series(_NEEDED)
    sent = full + [_bar(9.9, complete=False)]

    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: sent)
    with_incomplete = sh.get_pair_momentum("EUR_USD", "H4")

    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: full)
    baseline = sh.get_pair_momentum("EUR_USD", "H4")

    # 未收盘 bar 被算进去 → 与只用已收盘 bar 的结果不同（9.9 显著偏离）。
    assert with_incomplete is not None
    assert with_incomplete != pytest.approx(baseline)


def test_off_keeps_series_at_threshold(monkeypatch):
    """关：不过滤，故「SLOW_LOOKBACK 根已收盘 + 1 根未收盘」仍 ≥ 阈值 → 不返回 None。"""
    monkeypatch.setattr(sh, "STRENGTH_CLOSED_BARS_ONLY", False)
    sent = _series(sh.STRENGTH_SLOW_LOOKBACK) + [_bar(9.9, complete=False)]
    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: sent)
    assert sh.get_pair_momentum("EUR_USD", "H4") is not None


def test_off_all_complete_series_is_unchanged(monkeypatch):
    """关：全已收盘序列的结果与开时一致（过滤是 no-op）。"""
    monkeypatch.setattr(sh, "STRENGTH_CLOSED_BARS_ONLY", False)
    full = _series(_NEEDED)
    monkeypatch.setattr(sh, "get_candles", lambda *a, **k: full)
    off_val = sh.get_pair_momentum("EUR_USD", "H4")

    monkeypatch.setattr(sh, "STRENGTH_CLOSED_BARS_ONLY", True)
    on_val = sh.get_pair_momentum("EUR_USD", "H4")

    assert off_val is not None
    assert off_val == pytest.approx(on_val)
