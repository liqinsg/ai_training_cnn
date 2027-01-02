#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P3 — 28 对离线回放（只读，零副作用）。

方案 (b)：历史离线驱动（Owner 2027-01-02 签字，任务书 §1.3）。用**同一份主代码**
的实函数离线回放 28 对，产出 P3 要求的分布，供 P3.5 / W5 定 S 除数：

  * ``strength_scores`` : ``utils.strategy_helpers.build_strength_matrix(c2_ccy8=True)``
  * ``gap``             : ``utils.entry_arbitration.strength_gap``
  * 打分                : ``fx_trade_bot_v685.calc_weighted_score``

取数走 **OANDA 只读历史 K 线**（``utils.trading_core.get_candles(..., end=T)``）：
不连交易接口、不下单、不写任何状态，坏点跳过，绝不抛给调用方。

产出（落 ``docs/C2/``，报告沿用 ``TOPIC_YYYYMMDD.md`` 风格）：
  1. 28 对分数分布（S / R / G / A / X / M、FINAL）
  2. ``gap_raw`` 分布 —— 供 **P3.5 / W5** 定 S 除数（旧 15 对不可外推）
  3. coverage —— 28 对中 ``gap != None`` 的占比
  4. ``M_RAW`` / ``RG`` / FINAL 达标率

前置信（任务书 §1.4）：``[ML-STATE]`` 须为 AVAILABLE。本骨架把 X（``xgb_prob``）/
M（``mc_pct_up``）做成**可选注入**（``--signals`` sidecar，**逐对逐 as-of** 对齐，
契约见 ``index_signals``）；缺省时走 bot 自身的 missing 行为，并在报告顶部打
``PARTIAL (X/M synthetic)`` 戳。接入真实 as-of XGB / 历史 MC bundle 对齐是 P3 的
下一步（不改主代码）。

纪律：一份主代码、单一事实来源 ``EVAL_UNIVERSE``；``--provider mock`` 仅供离线自测。
回滚 = 删产物，不动主代码。

用法：
    # 真实回放（post-T2 窗口，4h 步进）
    python utils/replay_28_pairs.py --provider oanda

    # 离线自测（合成行情，不连券商）
    python utils/replay_28_pairs.py --provider mock --window-start 2026-12-31T00:00:00+00:00

    # 观察模式：绕过共识门，取 28 对完整分量分布（非实盘 gate）
    python utils/replay_28_pairs.py --provider oanda --consensus-off
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BOT_PATH = ROOT / "fx_trade_bot_v685.py"
OUT_DIR = ROOT / "docs" / "C2"

# 项目根进 sys.path[0]：既让 `python utils/replay_28_pairs.py` 能解析
# `import config_bot` / `from utils.x import`，也避免被上方 utils/ 目录抢先
# 解析成非包（与 strength_matrix_28 的 namespace 守卫同源）。
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# P3 窗口默认：T2（MAX_PER_CURRENCY 3→5）上线日 2026-12-31 起（post-T2 口径）。
DEFAULT_WINDOW_START = "2026-12-31T00:00:00+00:00"
DEFAULT_STEP_HOURS = 4

# 回放所需的 K 线根数（与 bot 主链路一致：M15 200 根 + 强弱 39 根）。
_BOT_CANDLE_COUNT = 200
_STRENGTH_CANDLE_COUNT = 256

_CacheKey = tuple  # (instrument, granularity, count, end_iso)

_BOT: Optional[Any] = None


# ─────────────────────────────────────────────────────────────────────────────
# 主代码装载（argv 守卫；bot 在 import 期解析 argv）
# ─────────────────────────────────────────────────────────────────────────────
def _load_bot() -> Any:
    """惰性装载 ``fx_trade_bot_v685``，复用其 ``calc_weighted_score`` / 特征引擎。"""
    global _BOT
    if _BOT is not None:
        return _BOT
    saved_argv = sys.argv
    sys.argv = [str(BOT_PATH)]
    try:
        spec = importlib.util.spec_from_file_location("fx_trade_bot_v685_replay", BOT_PATH)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.argv = saved_argv
    _BOT = module
    return _BOT


def _eval_universe() -> List[str]:
    """单一事实来源：``config_bot.EVAL_UNIVERSE``（28 对，OANDA 命名）。"""
    import config_bot

    return list(config_bot.EVAL_UNIVERSE)


# ─────────────────────────────────────────────────────────────────────────────
# 行情提供者（OANDA 只读历史 / mock 合成）
# ─────────────────────────────────────────────────────────────────────────────
# OANDA 按 K 线**开始时间**截取 ``to``：跨过 as-of 的那根会带最终收盘价返回
# （实测 end=2026-12-31T00:00Z 时 H4 返回 22:00 起、02:00 才收盘的 bar，且
# ``complete=True``）→ **look-ahead**。H4 对齐在 02/06/10/14/18/22 UTC，本回放的
# 4h 步进（00/04/08…）每点会多看 2 小时；H4 又是强弱里权重最大的一档（3/7.5）。
# 故必须按 ``开始时间 + 周期 <= end`` 过滤，只留 as-of 前**已收盘**的 bar。
_GRAN_MINUTES = {
    "M15": 15, "M30": 30, "H1": 60, "H4": 240,
    "H6": 360, "H8": 480, "H12": 720, "D": 1440, "W": 10080,
}


def _parse_dt(s: str) -> datetime:
    """OANDA 时间戳（可含纳秒 + ``Z``）→ tz-aware ``datetime``。"""
    return pd.to_datetime(s, utc=True).to_pydatetime()


def _norm_asof(dt: datetime) -> datetime:
    """归一到 UTC，用于 sidecar 键匹配（容忍 ``Z`` / ``+00:00`` / 无时区）。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def index_signals(signals: Optional[Dict[str, Any]]) -> Dict[Any, Dict[str, float]]:
    """``--signals`` sidecar → ``{(as_of_utc, pair): {xgb_prob, mc_pct_up}}``。

    契约（影子 XGB/MC bundle）：``{pair: {as_of_iso: {xgb_prob, mc_pct_up}}}``。每个
    真实 as-of 取它**那一刻**的 XGB/MC，逐对逐时点对齐；缺项即回落 bot 的 missing
    默认（报告打 ``SYNTHETIC`` / ``DEFAULT50``）。键按 UTC 归一，容忍 ``Z``/``+00:00``。
    """
    idx: Dict[Any, Dict[str, float]] = {}
    for pair, per_asof in (signals or {}).items():
        if not isinstance(per_asof, dict):
            continue
        for asof_iso, vals in per_asof.items():
            if not isinstance(vals, dict):
                continue
            try:
                key = (_norm_asof(_parse_dt(str(asof_iso))), pair)
            except (TypeError, ValueError):
                continue
            idx[key] = vals
    return idx


def lookup_signals(
    idx: Dict[Any, Dict[str, float]], as_of: datetime, pair: str
) -> Dict[str, float]:
    """按 as-of + pair 取该时点的注入值；无则空 dict（→ bot missing 默认）。"""
    return idx.get((_norm_asof(as_of), pair), {}) or {}


def _drop_unfinished(candles: List[dict], granularity: str, end: datetime) -> List[dict]:
    """只保留 ``开始时间 + 周期 <= end`` 的已收盘 bar（无 look-ahead）。

    快于 as-of 的最后一根（如 M15 23:45，收盘正好 00:00）保留；跨过 as-of 的
    （如 H4 22:00，收盘 02:00）丢弃。未知周期则退回 ``complete`` 过滤。
    """
    period = _GRAN_MINUTES.get(granularity)
    out: List[dict] = []
    for c in candles or []:
        if not c.get("complete", True):
            continue
        if period is None:
            out.append(c)
            continue
        try:
            start = _parse_dt(c["time"])
        except (KeyError, TypeError, ValueError):
            continue
        if start + timedelta(minutes=period) <= end:
            out.append(c)
    return out


def _fetch_oanda(instrument: str, granularity: str, count: int, end: datetime) -> List[dict]:
    """只读历史 K 线，仅保留截止 ``end`` 已收盘的 bar（跨 as-of 者丢弃）。"""
    from utils.trading_core import get_candles

    return _drop_unfinished(get_candles(instrument, granularity, count, end=end), granularity, end)


def _mock_candles(instrument: str, granularity: str, count: int, end: datetime) -> List[dict]:
    """确定性合成行情（离线自测用；种子取自 instrument+granularity，可复现）。

    ``time`` 用**开始时间**语义（与 OANDA 一致）：末根开于 ``end - 周期``、收于
    ``end`` → 全部为 as-of 前已收盘的 bar，不制造 look-ahead。
    """
    import numpy as np

    steps = {"M15": 15, "M30": 30, "H1": 60, "H4": 240, "D": 1440}
    minutes = steps.get(granularity, 60)
    seed = abs(hash((instrument, granularity))) % (2**31)
    rng = np.random.default_rng(seed)
    base = 1.0 + (abs(hash(instrument)) % 100) / 100.0
    closes = base + rng.normal(0, 0.0015, count).cumsum()
    out: List[dict] = []
    t0 = end - timedelta(minutes=minutes * count)
    for i, close in enumerate(closes):
        o = closes[i - 1] if i else close
        h = max(o, close) + abs(rng.normal(0, 0.0005))
        low = min(o, close) - abs(rng.normal(0, 0.0005))
        out.append(
            {
                # 开始时间；末根 opens at end-step（closes at end）。
                "time": (t0 + timedelta(minutes=minutes * i)).isoformat(),
                "mid": {"o": f"{o:.5f}", "h": f"{h:.5f}", "l": f"{low:.5f}", "c": f"{close:.5f}"},
                "volume": 100,
                "complete": True,
            }
        )
    return out


class CandleProvider:
    """as-of 行情缓存：按 (instrument, granularity, count, end) 缓存，零写盘。

    缓存键**必须含 count**：强弱矩阵取 M15 只取 39 根（``STRENGTH_SLOW_LOOKBACK
    + STRENGTH_ATR_PERIOD + 5``），而逐对特征要 200 根；若共用键会把短序列喂给
    特征引擎 → ``INSUFFICIENT_BARS``。
    """

    def __init__(self, kind: str = "oanda"):
        self.kind = kind
        self._cache: Dict[_CacheKey, List[dict]] = {}

    def bind(self, end: datetime) -> Callable[[str, str, int], List[dict]]:
        """绑定一个 as-of 时刻，返回可直接注入 strategy_helpers 的取数函数。"""

        def _fetch(instrument: str, granularity: str, count: int = _STRENGTH_CANDLE_COUNT) -> List[dict]:
            key = (instrument, granularity, int(count), end.isoformat())
            if key not in self._cache:
                fn = _fetch_oanda if self.kind == "oanda" else _mock_candles
                self._cache[key] = fn(instrument, granularity, count, end)
            return self._cache[key]

        return _fetch


@contextlib.contextmanager
def as_of_provider(fetch_fn: Callable[[str, str, int], List[dict]]):
    """临时把 ``strategy_helpers.get_candles`` 换成 as-of 取数，退出即还原。"""
    import utils.strategy_helpers as sh

    original = sh.get_candles
    sh.get_candles = fetch_fn
    try:
        yield
    finally:
        sh.get_candles = original


# ─────────────────────────────────────────────────────────────────────────────
# 单 as-of 回放
# ─────────────────────────────────────────────────────────────────────────────
def _raw_df(candles: List[dict]) -> Optional[pd.DataFrame]:
    """OANDA candles → OHLCV DataFrame（与 DataFetcher._from_oanda 同形）。"""
    rows = []
    for c in candles:
        mid = c.get("mid", {})
        if not mid:
            continue
        try:
            rows.append(
                {
                    "time": pd.to_datetime(c["time"]),
                    "Open": float(mid["o"]),
                    "High": float(mid["h"]),
                    "Low": float(mid["l"]),
                    "Close": float(mid["c"]),
                    "Volume": float(c.get("volume", 0)),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not rows:
        return None
    return pd.DataFrame(rows).set_index("time").sort_index()


def compute_strength(fetch_fn: Callable[[str, str, int], List[dict]]) -> Dict[str, float]:
    """实调用 ``build_strength_matrix(c2_ccy8=True)``（C2 W2 全 8 币锚点）。"""
    import utils.strategy_helpers as sh

    with as_of_provider(fetch_fn):
        return sh.build_strength_matrix(c2_ccy8=True)


def replay_as_of(
    as_of: datetime,
    provider: CandleProvider,
    signals: Optional[Dict[str, Any]] = None,
    universe: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """回放一个 as-of 时刻：每对 record 含 gap_raw + 六分量 + FINAL。

    ``signals`` 契约（见 ``index_signals``）：``{pair: {as_of_iso: {xgb_prob, mc_pct_up}}}``，
    按当前 ``as_of`` 取值；缺项走 bot missing 默认。
    """
    bot = _load_bot()
    from utils.entry_arbitration import strength_gap

    pairs = list(universe if universe is not None else _eval_universe())
    fetch = provider.bind(as_of)
    scores = compute_strength(fetch)
    sig_idx = index_signals(signals)  # 逐对逐时点索引；缺项回落 bot missing 默认

    records: List[Dict[str, Any]] = []
    for oanda in pairs:
        parts = oanda.split("_")
        if len(parts) != 2:
            continue
        base, quote = parts
        gap = strength_gap(scores, base, quote)
        rec: Dict[str, Any] = {
            "as_of": as_of.isoformat(),
            "pair": oanda,
            "base_ccy": base,
            "quote_ccy": quote,
            "gap_raw": round(float(gap), 4) if gap is not None else None,
            "coverage": gap is not None,
        }
        if gap is None:
            rec["reason"] = "STRENGTH_MISSING"
            records.append(rec)
            continue

        # 特征（RSI/ADX/closes）——复用手里的 _build_pair_features
        candles = fetch(oanda, "M15", _BOT_CANDLE_COUNT)
        raw = _raw_df(candles)
        if raw is None or len(raw) < 55:
            rec["reason"] = "INSUFFICIENT_BARS"
            records.append(rec)
            continue
        try:
            df = bot._build_pair_features(raw).replace([float("inf"), float("-inf")], pd.NA).ffill().bfill()
        except Exception as e:  # pragma: no cover - 特征引擎环境相关
            rec["reason"] = f"FEATURE_ERROR:{type(e).__name__}"
            records.append(rec)
            continue
        df = df.fillna(0)
        rsi_val = float(df.iloc[-1].get("rsi", 50.0))
        adx_val = float(df.iloc[-1].get("adx", -1.0))
        closes = df["Close"].dropna().reset_index(drop=True) if "Close" in df else None

        sig = lookup_signals(sig_idx, as_of, oanda)
        xgb_prob = sig.get("xgb_prob")
        mc_pct_up = sig.get("mc_pct_up")

        try:
            direction, w = bot.calc_weighted_score(
                oanda, gap, rsi_val, adx_val, xgb_prob, mc_pct_up,
                closes=closes, regime_str="",
            )
        except Exception as e:  # pragma: no cover
            rec["reason"] = f"SCORE_ERROR:{type(e).__name__}"
            records.append(rec)
            continue

        if not (direction and w):
            rec["reason"] = "NO_CONSENSUS"
            records.append(rec)
            continue
        rec.update(
            {
                "direction": direction,
                # bot 返回的是 numpy 标量 → 显式转原生类型，否则 json.dumps 失败
                # (TypeError: Object of type bool_ is not JSON serializable)。
                "S": float(w["S"]), "R": float(w["R"]), "G": float(w["G"]),
                "A": float(w["A"]), "X": float(w["X"]), "M": float(w["M"]),
                "M_RAW": float(w["M_RAW"]), "RG": float(w["RG"]),
                "FINAL": float(w["FINAL"]), "PASS": bool(w["PASS"]),
                "THRESHOLD": float(w["THRESHOLD"]),
                "xgb_source": "SIDECAR" if xgb_prob is not None else "SYNTHETIC",
                "mc_source": "SIDECAR" if mc_pct_up is not None else "DEFAULT50",
            }
        )
        records.append(rec)
    return records


# ─────────────────────────────────────────────────────────────────────────────
# 分布统计
# ─────────────────────────────────────────────────────────────────────────────
def _quantile(values: List[float], q: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    pos = (len(s) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _dist(values: List[float]) -> Dict[str, Any]:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return {"n": 0}
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    return {
        "n": len(vals),
        "mean": round(mean, 3),
        "std": round(var**0.5, 3),
        "min": round(min(vals), 3),
        "p10": round(_quantile(vals, 0.10), 3),
        "p50": round(_quantile(vals, 0.50), 3),
        "p90": round(_quantile(vals, 0.90), 3),
        "max": round(max(vals), 3),
    }


def summarize(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    gaps = [r["gap_raw"] for r in records if r.get("gap_raw") is not None]
    scored = [r for r in records if "FINAL" in r]
    summary: Dict[str, Any] = {
        "n_records": len(records),
        "coverage_n": len(gaps),
        "coverage_pct": round(100.0 * len(gaps) / len(records), 1) if records else 0.0,
        "gap_raw": _dist(gaps),
        "gap_abs": _dist([abs(g) for g in gaps]),
        "scored_n": len(scored),
    }
    for comp in ("S", "R", "G", "A", "X", "M", "M_RAW", "RG", "FINAL"):
        summary[comp] = _dist([r.get(comp) for r in scored])
    if scored:
        sat = sum(1 for r in scored if float(r["S"]) >= 100.0)
        summary["S_saturation_pct"] = round(100.0 * sat / len(scored), 1)
        passed = sum(1 for r in scored if r.get("PASS"))
        summary["final_pass_pct"] = round(100.0 * passed / len(scored), 1)
        summary["xgb_synthetic_n"] = sum(1 for r in scored if r.get("xgb_source") == "SYNTHETIC")
        summary["mc_default_n"] = sum(1 for r in scored if r.get("mc_source") == "DEFAULT50")
    return summary


# ─────────────────────────────────────────────────────────────────────────────
# 报告
# ─────────────────────────────────────────────────────────────────────────────
def _steps(start: datetime, end: datetime, step_hours: float) -> List[datetime]:
    out: List[datetime] = []
    t = start
    step = timedelta(hours=step_hours)
    while t <= end:
        out.append(t)
        t = t + step
    return out or [start]


def render_report(
    window: tuple, provider: str, signals_path: Optional[str],
    all_records: List[Dict[str, Any]], summary: Dict[str, Any],
    consensus_off: bool = False,
) -> str:
    partial = summary.get("xgb_synthetic_n", 0) > 0 or summary.get("mc_default_n", 0) > 0
    L: List[str] = []
    L.append(f"# P3 · 28 对离线回放报告（{datetime.now(timezone.utc):%Y-%m-%d}）")
    L.append("")
    L.append(f"- 窗口：`{window[0]}` → `{window[1]}`")
    L.append(f"- 数据源：`{provider}`（oanda=只读历史 K 线；mock=合成自测）")
    L.append(f"- XGB/MC 注入：`{signals_path or '（未提供 → 走 bot missing 默认）'}`")
    L.append(f"- 口径：{'**PARTIAL（X/M 合成 → `FINAL` / 达标率不可用；`gap_raw` 有效）**' if partial else '**FULL（X/M 已注入）**'}")
    if consensus_off:
        L.append("- 门控：**OBSERVATION（`REQUIRE_DIRECTION_CONSENSUS=False`，逐对方向取 gap 符号）**"
                 " —— 仅为取得 28 对分量分布，**非实盘 gate**；FINAL/PASS 仍用真实权重与 `MIN_CONVICTION`。")
    else:
        L.append("- 门控：**LIVE（`REQUIRE_DIRECTION_CONSENSUS=True`）** —— 仅共识对产出 FINAL。")
    L.append("")
    L.append("## 1. Coverage")
    L.append(f"- 记录数 `{summary['n_records']}` | `gap != None` `{summary['coverage_n']}`"
             f"（`{summary['coverage_pct']}%`）| 成功打分 `{summary['scored_n']}`")
    L.append(f"- 跳过休市 / 无新收盘 bar 的 as-of 点：`{summary.get('skipped_closed_points', 0)}`")
    L.append("")
    L.append("## 2. gap_raw 分布（**供 P3.5 / W5 定 S 除数**）")
    L.append(f"  原始： {summary['gap_raw']}")
    L.append(f"  |gap|： {summary['gap_abs']}")
    L.append("")
    L.append("## 3. 分量分布（S / R / G / A / X / M）")
    for comp in ("S", "R", "G", "A", "X", "M", "M_RAW", "RG", "FINAL"):
        L.append(f"  {comp:<6} {summary.get(comp)}")
    L.append("")
    L.append("## 4. 达标 / 饱和")
    L.append(f"- S 顶格率(S>=100)：`{summary.get('S_saturation_pct', 0)}%`")
    L.append(f"- FINAL 达标率：`{summary.get('final_pass_pct', 0)}%`")
    L.append(f"- X 走合成：`{summary.get('xgb_synthetic_n', 0)}` 条 | M 走默认 50：`{summary.get('mc_default_n', 0)}` 条")
    L.append("")
    L.append("## 5. 逐对最新快照（尾部 12）")
    L.append("  pair      gap_raw   S     R     G     A     X     M     FINAL  pass")
    for r in all_records[-12:]:
        if "FINAL" in r:
            L.append(
                f"  {r['pair']:<9} {r['gap_raw']:>7} {r['S']:>5} {r['R']:>5} {r['G']:>5} "
                f"{r['A']:>5} {r['X']:>5} {r['M']:>5} {r['FINAL']:>6}  {r['PASS']}"
            )
        else:
            L.append(f"  {r['pair']:<9} {str(r.get('gap_raw')):>7}  reason={r.get('reason')}")
    L.append("")
    L.append("## 6. 说明")
    L.append("- 只读回放：不连交易接口、不下单、不写状态；坏点跳过。")
    L.append("- 无 look-ahead：只取**开始时间 + 周期 <= as-of** 的已收盘 bar；跨过 as-of 的 bar"
             "（如 H4 22:00 收于 02:00）被丢弃。")
    L.append("- `gap_raw` **与 X/M 无关**（纯 `build_strength_matrix` + `strength_gap`）→"
             " **可用于 P3.5 / W5 定 S 除数**。")
    L.append("- ⚠️ `FINAL` / 达标率在 PARTIAL 口径下**失真**：合成 X ≈ `0.3·S + 0.3·R` 与强弱分"
             "高度相关，等于把强弱分再算一遍 → **不可用于 `MIN_CONVICTION` 校准**（需按 as-of 注入真实 X/M）。")
    L.append("- 任务书 §1.1-4 的 `alignment`（三态投委会一致性）非 `calc_weighted_score` 返回项，"
             "**不重复实现**（红线：禁第三份强弱实现）；如需，另接 bot 投票日志。")
    L.append("- 与任务书 §1.1 产出物对齐；原始数据见同名 `.json`。")
    return "\n".join(L)


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────
def _parse_ts(s: str) -> datetime:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _market_sig(provider: "CandleProvider", end: datetime, ref: str = "EUR_USD", gran: str = "H4"):
    """as-of 时点最新**已收盘** H4 bar 的开始时间（休市则冻结不变）。

    用 ``H4`` 作参考：它是强弱里权重最大的一档。休市 / 假期无新 bar → 与上一
    as-of 相同 → 调用方跳过该点，避免重复样本撑大分布。
    """
    candles = provider.bind(end)(ref, gran, 2)
    return candles[-1]["time"] if candles else None


def run(
    window_start: datetime,
    window_end: datetime,
    step_hours: float,
    provider_kind: str,
    signals: Optional[Dict[str, Any]],
    universe: Optional[List[str]] = None,
    consensus_off: bool = False,
) -> tuple:
    if consensus_off:
        # 观察模式：仅用于取得 28 对完整分量分布（非实盘 gate）。改的是**已装载模块**
        # 的运行时属性，主代码文件不动，进程结束即失效。
        _load_bot().REQUIRE_DIRECTION_CONSENSUS = False
    provider = CandleProvider(provider_kind)
    all_records: List[Dict[str, Any]] = []
    skipped = 0
    last_sig = None
    has_prev = False
    for as_of in _steps(window_start, window_end, step_hours):
        sig = _market_sig(provider, as_of)
        if has_prev and sig is not None and sig == last_sig:
            skipped += 1  # 无新收盘 bar（休市 / 假期）→ 跳过重复样本
            continue
        if sig is not None:
            last_sig, has_prev = sig, True
        all_records.extend(replay_as_of(as_of, provider, signals, universe))
    summary = summarize(all_records)
    summary["skipped_closed_points"] = skipped
    return all_records, summary


def main() -> int:
    ap = argparse.ArgumentParser(description="P3 28-pair offline replay (read-only)")
    ap.add_argument("--provider", choices=["oanda", "mock"], default="oanda")
    ap.add_argument("--window-start", default=DEFAULT_WINDOW_START)
    ap.add_argument("--window-end", default=None)
    ap.add_argument("--step-hours", type=float, default=DEFAULT_STEP_HOURS)
    ap.add_argument("--signals", default=None,
                    help="as-of XGB/MC sidecar JSON：{pair: {as_of_iso: {xgb_prob, mc_pct_up}}}")
    ap.add_argument("--consensus-off", action="store_true",
                    help="观察模式：绕过共识门以取 28 对完整分量分布（非实盘 gate）")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--dry-run", action="store_true", help="只打印，不落盘")
    args = ap.parse_args()

    window_start = _parse_ts(args.window_start)
    window_end = _parse_ts(args.window_end) if args.window_end else datetime.now(timezone.utc)
    signals = json.loads(Path(args.signals).read_text(encoding="utf-8")) if args.signals else None

    records, summary = run(
        window_start, window_end, args.step_hours, args.provider, signals,
        consensus_off=args.consensus_off,
    )
    report = render_report(
        (window_start.isoformat(), window_end.isoformat()), args.provider, args.signals,
        records, summary, consensus_off=args.consensus_off,
    )
    print(report)
    if args.dry_run:
        return 0

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    (out_dir / f"P3_REPLAY_{day}.json").write_text(
        json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (out_dir / f"P3_REPLAY_{day}.md").write_text(report + "\n", encoding="utf-8")
    print(f"\n[P3] wrote {out_dir}/P3_REPLAY_{day}.{{json,md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
