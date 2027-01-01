"""P3 — 28 对离线回放的**行为验证**（只读；不连 OANDA、不下单）。

Spec: docs/C2/C2_DEVELOPMENT_SPEC_v2_20261231.md §4（P3）；任务书
docs/C2/C2_TASKBOOK_20270102.md §1。方案 (b)：历史离线驱动。

覆盖点：
  * mock 行情确定性、``_raw_df`` 形状、``_steps`` 边界、``_dist``/``_quantile``
  * **回归**：``CandleProvider`` 缓存键含 ``count``（否则强弱矩阵的 39 根 M15
    会被逐对特征的 200 根复用 → ``INSUFFICIENT_BARS``）
  * **端到端**：mock provider 单 as-of 回放，28 对覆盖 + 分量产出
  * **门控**：``--consensus-off`` 观察模式产出 28 对完整分量（非实盘 gate）

Run:  python -m pytest tests/test_replay_28_pairs.py -q
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from utils import replay_28_pairs as rp

AS_OF = datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc)


# ── mock 行情：确定性 + 形状 ────────────────────────────────────────────────
def test_mock_candles_deterministic():
    a = rp._mock_candles("EUR_USD", "M15", 20, AS_OF)
    b = rp._mock_candles("EUR_USD", "M15", 20, AS_OF)
    assert a == b
    assert len(a) == 20
    assert all(c["complete"] is True for c in a)


def test_mock_candles_vary_by_instrument():
    a = rp._mock_candles("EUR_USD", "M15", 20, AS_OF)
    b = rp._mock_candles("NZD_CAD", "M15", 20, AS_OF)
    assert [c["mid"]["c"] for c in a] != [c["mid"]["c"] for c in b]


def test_raw_df_shape_sorted_index():
    candles = rp._mock_candles("EUR_USD", "M15", 30, AS_OF)
    df = rp._raw_df(candles)
    assert df is not None
    assert list(df.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert df.index.is_monotonic_increasing
    # 无 look-ahead：最后一根的收盘时间不超过 as-of。
    assert df.index[-1].to_pydatetime() <= AS_OF + timedelta(minutes=30)


def test_raw_df_empty_on_garbage():
    assert rp._raw_df([]) is None
    assert rp._raw_df([{"no_mid": 1}]) is None


# ── 回归：缓存键必须含 count ────────────────────────────────────────────────
def test_provider_cache_key_includes_count():
    provider = rp.CandleProvider("mock")
    fetch = provider.bind(AS_OF)
    short = fetch("EUR_USD", "M15", 39)   # 强弱矩阵的取数
    long = fetch("EUR_USD", "M15", 200)   # 逐对特征的取数
    assert len(short) == 39
    assert len(long) == 200
    # 同 (instrument, gran, count, end) 命中缓存 → 同一对象。
    assert fetch("EUR_USD", "M15", 39) is short


# ── 纯统计 ──────────────────────────────────────────────────────────────────
def test_steps_inclusive_bounds():
    out = rp._steps(AS_OF, AS_OF + timedelta(hours=8), 4)
    assert out == [AS_OF, AS_OF + timedelta(hours=4), AS_OF + timedelta(hours=8)]


def test_steps_single_point():
    assert rp._steps(AS_OF, AS_OF, 4) == [AS_OF]


def test_quantile_and_dist():
    assert rp._quantile([], 0.5) is None
    assert rp._quantile([5.0], 0.9) == 5.0
    d = rp._dist([0.0, 10.0])
    assert d["n"] == 2 and d["min"] == 0.0 and d["max"] == 10.0 and d["mean"] == 5.0
    assert rp._dist([None, None]) == {"n": 0}


def test_summarize_coverage_and_scored():
    records = [
        {"pair": "A", "gap_raw": 1.0, "FINAL": 60.0, "S": 50.0, "PASS": True,
         "xgb_source": "SYNTHETIC", "mc_source": "DEFAULT50"},
        {"pair": "B", "gap_raw": None, "reason": "STRENGTH_MISSING"},
        {"pair": "C", "gap_raw": -2.0, "FINAL": 30.0, "S": 100.0, "PASS": False,
         "xgb_source": "SIDECAR", "mc_source": "SIDECAR"},
    ]
    s = rp.summarize(records)
    assert s["n_records"] == 3
    assert s["coverage_n"] == 2 and s["coverage_pct"] == 66.7
    assert s["scored_n"] == 2
    assert s["S_saturation_pct"] == 50.0
    assert s["final_pass_pct"] == 50.0
    assert s["xgb_synthetic_n"] == 1 and s["mc_default_n"] == 1


# ── 端到端：mock 单 as-of 回放（装载主代码实函数） ─────────────────────────
@pytest.fixture(scope="module")
def provider():
    return rp.CandleProvider("mock")


def test_replay_mock_coverage_and_components(provider):
    universe = ["EUR_USD", "AUD_NZD", "NZD_CAD"]
    records = rp.replay_as_of(AS_OF, provider, signals=None, universe=universe)
    assert {r["pair"] for r in records} == set(universe)
    # 观测模式：逐对方向取 gap 符号 → 28 对全部分量可用。
    _bot = rp._load_bot()
    saved = _bot.REQUIRE_DIRECTION_CONSENSUS
    _bot.REQUIRE_DIRECTION_CONSENSUS = False
    try:
        records = rp.replay_as_of(AS_OF, provider, signals=None, universe=universe)
    finally:
        _bot.REQUIRE_DIRECTION_CONSENSUS = saved
    assert all(r["coverage"] for r in records)
    assert all(r["gap_raw"] is not None for r in records)
    assert all("FINAL" in r for r in records)
    for r in records:
        for comp in ("S", "R", "G", "A", "X", "M", "FINAL"):
            assert comp in r


def test_live_gate_drops_non_consensus(provider):
    # 缺省（实盘 gate）下，合成 X/M 无可共识 → 记录带 NO_CONSENSUS 且无 FINAL。
    _bot = rp._load_bot()
    saved = _bot.REQUIRE_DIRECTION_CONSENSUS
    _bot.REQUIRE_DIRECTION_CONSENSUS = True
    try:
        records = rp.replay_as_of(AS_OF, provider, signals=None, universe=["EUR_USD"])
    finally:
        _bot.REQUIRE_DIRECTION_CONSENSUS = saved
    assert len(records) == 1
    assert "FINAL" not in records[0]
    assert records[0].get("reason") == "NO_CONSENSUS"


# ── 报告戳 ──────────────────────────────────────────────────────────────────
def _replay_consensus_off(provider, universe):
    """在观测模式下回放（bot 返回 numpy 标量 → 校验原生化）。"""
    _bot = rp._load_bot()
    saved = _bot.REQUIRE_DIRECTION_CONSENSUS
    _bot.REQUIRE_DIRECTION_CONSENSUS = False
    try:
        return rp.replay_as_of(AS_OF, provider, signals=None, universe=universe)
    finally:
        _bot.REQUIRE_DIRECTION_CONSENSUS = saved


def test_records_are_json_serializable(provider):
    # 回归：bot 返回 numpy 标量，未原生化时 json.dumps 抛
    # TypeError: Object of type bool_ is not JSON serializable。
    records = _replay_consensus_off(provider, ["EUR_USD", "NZD_CAD"])
    json.dumps({"records": records})  # 不抛即通过


def test_report_marks_observation_and_partial(provider):
    records = _replay_consensus_off(provider, ["EUR_USD", "NZD_CAD"])
    summary = rp.summarize(records)
    md = rp.render_report(
        (AS_OF.isoformat(), AS_OF.isoformat()), "mock", None,
        records, summary, consensus_off=True,
    )
    assert "PARTIAL" in md
    assert "OBSERVATION" in md
    assert "gap_raw 分布" in md
