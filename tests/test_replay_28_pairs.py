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
    # 无 look-ahead：每根都在 as-of 前已收盘（M15 周期 15 分钟）。
    assert df.index[-1].to_pydatetime() + timedelta(minutes=15) <= AS_OF


# ── 无 look-ahead：跨 as-of 的 bar 必须被丢弃 ──────────────────────────────
def _c(t, complete=True):
    return {"time": t, "mid": {"o": "1", "h": "1", "l": "1", "c": "1"}, "complete": complete}


def test_mock_candles_use_open_time_and_close_at_end():
    end = datetime(2026, 12, 31, 0, tzinfo=timezone.utc)
    cands = rp._mock_candles("EUR_USD", "H4", 3, end)
    # 开始时间语义：末根 open = end - 240min（收于 end）。
    assert rp._parse_dt(cands[-1]["time"]) + timedelta(minutes=240) == end
    assert all(rp._parse_dt(c["time"]) + timedelta(minutes=240) <= end for c in cands)


def test_drop_unfinished_h4_cross_t_dropped():
    # 实测复现：H4 22:00 起的 bar 收于次日 02:00 > as-of 00:00 → 必须丢弃。
    end = datetime(2026, 12, 31, 0, tzinfo=timezone.utc)
    cands = [
        _c("2026-12-30T14:00:00.000000000Z"),
        _c("2026-12-30T18:00:00.000000000Z"),
        _c("2026-12-30T22:00:00.000000000Z"),
    ]
    kept = rp._drop_unfinished(cands, "H4", end)
    assert [c["time"] for c in kept] == [
        "2026-12-30T14:00:00.000000000Z",
        "2026-12-30T18:00:00.000000000Z",
    ]


def test_drop_unfinished_h4_boundary_kept():
    # 收于 02:00 的 H4 bar 对 as-of 04:00 是合法的已收盘 bar。
    end = datetime(2026, 12, 31, 4, tzinfo=timezone.utc)
    assert len(rp._drop_unfinished([_c("2026-12-30T22:00:00.000000000Z")], "H4", end)) == 1


def test_drop_unfinished_m15_close_exactly_at_end_kept():
    # M15 23:45 收于 00:00 == as-of → 保留（无未来信息）。
    end = datetime(2026, 12, 31, 0, tzinfo=timezone.utc)
    assert len(rp._drop_unfinished([_c("2026-12-30T23:45:00.000000000Z")], "M15", end)) == 1


def test_drop_unfinished_drops_incomplete():
    end = datetime(2026, 12, 31, 0, tzinfo=timezone.utc)
    assert rp._drop_unfinished([_c("2026-12-30T18:00:00.000000000Z", complete=False)], "H4", end) == []


def test_drop_unfinished_unknown_granularity_passthrough():
    end = datetime(2026, 12, 31, 0, tzinfo=timezone.utc)
    assert len(rp._drop_unfinished([_c("2026-12-30T22:00:00.000000000Z")], "XXX", end)) == 1


# ── 休市去重：无新收盘 bar 的 as-of 点跳过 ─────────────────────────────────
def test_run_skips_repeated_closed_market_points(monkeypatch):
    # 休市 → 参考 H4 冻结 → 4 个点只保留首点。
    monkeypatch.setattr(rp, "_market_sig", lambda prov, end, ref="EUR_USD", gran="H4":
                        "2026-12-30T18:00:00.000000000Z")
    start = datetime(2026, 12, 31, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
    recs, summary = rp.run(start, end, 4, "mock", None, universe=["EUR_USD"])
    assert summary["skipped_closed_points"] == 3
    assert summary["n_records"] == len(recs) == 1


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
def _replay_consensus_off(provider, universe, signals=None):
    """在观测模式下回放（bot 返回 numpy 标量 → 校验原生化）。"""
    _bot = rp._load_bot()
    saved = _bot.REQUIRE_DIRECTION_CONSENSUS
    _bot.REQUIRE_DIRECTION_CONSENSUS = False
    try:
        return rp.replay_as_of(AS_OF, provider, signals=signals, universe=universe)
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


# ── per-as-of signals sidecar（Claude 第 5 条：按 as-of 取值） ──────────────
def test_index_signals_normalizes_asof_to_utc():
    idx = rp.index_signals(
        {"EUR_USD": {"2026-12-31T00:00:00Z": {"xgb_prob": 0.7, "mc_pct_up": 60.0}}}
    )
    # Z 写法归一到同一 UTC 键，可被 datetime as_of 命中。
    assert rp.lookup_signals(idx, AS_OF, "EUR_USD") == {"xgb_prob": 0.7, "mc_pct_up": 60.0}


def test_index_signals_tolerates_offset_and_naive():
    idx = rp.index_signals(
        {
            "EUR_USD": {"2026-12-31T08:00:00+08:00": {"xgb_prob": 0.4}},  # == 00:00Z
            "NZD_CAD": {"2026-12-31T00:00:00": {"xgb_prob": 0.2}},       # naive → UTC
        }
    )
    assert rp.lookup_signals(idx, AS_OF, "EUR_USD")["xgb_prob"] == 0.4
    assert rp.lookup_signals(idx, AS_OF, "NZD_CAD")["xgb_prob"] == 0.2


def test_index_signals_skips_malformed():
    idx = rp.index_signals(
        {
            "EUR_USD": {"not-a-date": {"xgb_prob": 0.5}},      # 坏时间戳 → 跳过
            "AUD_USD": "not-a-dict",                            # 非 dict → 跳过
            "NZD_CAD": {"2026-12-31T00:00:00Z": "nope"},       # 值非 dict → 跳过
        }
    )
    assert idx == {}
    assert rp.index_signals(None) == {}
    assert rp.lookup_signals({}, AS_OF, "EUR_USD") == {}


def test_replay_signals_scoped_per_asof(provider):
    # sidecar 只覆盖 EUR_USD 在本 as-of 的 X/M；其它对走 bot missing 默认。
    sig = {"EUR_USD": {AS_OF.isoformat(): {"xgb_prob": 0.7, "mc_pct_up": 60.0}}}
    records = _replay_consensus_off(provider, ["EUR_USD", "NZD_CAD"], signals=sig)
    by = {r["pair"]: r for r in records}
    assert by["EUR_USD"]["xgb_source"] == "SIDECAR"
    assert by["EUR_USD"]["mc_source"] == "SIDECAR"
    assert by["NZD_CAD"]["xgb_source"] == "SYNTHETIC"
    assert by["NZD_CAD"]["mc_source"] == "DEFAULT50"


def test_replay_signals_wrong_asof_falls_back(provider):
    # sidecar 的键是别的时点 → 本 as-of 不命中 → 回落默认。这**正是**按 as-of 取值
    # 的关键：旧实现每对只有一组值、会套用到所有历史时点。
    sig = {"EUR_USD": {"2026-12-30T00:00:00+00:00": {"xgb_prob": 0.7, "mc_pct_up": 60.0}}}
    records = _replay_consensus_off(provider, ["EUR_USD"], signals=sig)
    assert records[0]["xgb_source"] == "SYNTHETIC"
    assert records[0]["mc_source"] == "DEFAULT50"
