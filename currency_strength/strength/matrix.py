from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

SHORT_TFS = ("M30", "H1")
LONG_TFS = ("H4", "D1")
TF_GRANULARITY = {"M15": "M15", "M30": "M30", "H1": "H1", "H4": "H4", "D1": "D", "D": "D"}
MIN_PAIRS = 24
REQUIRED_CCY = ("USD", "EUR", "GBP", "JPY", "AUD", "CHF")
CONSISTENCY_CCY = ("EUR", "USD", "GBP", "AUD", "JPY", "CHF")
CONSISTENCY_PAIR_COUNT = 5
DEFAULT_CONSISTENCY = 1.0
HALF_LIFE_SEC = 6 * 3600
CLIP_MULT_LOW, CLIP_MULT_HIGH = 0.5, 1.5
CANDLE_COUNT = 101
MIN_CANDLES = 50

CandleProvider = Callable[[str, str], Optional[Dict[str, np.ndarray]]]


@dataclass
class PairMomentum:
    pair: str
    short: Optional[float] = None
    long: Optional[float] = None
    blended: Optional[float] = None
    atrs: Dict[str, float] = field(default_factory=dict)
    tfs_used: List[str] = field(default_factory=list)


@dataclass
class StrengthReport:
    ts_iso: str
    status: str
    pairs_done: int
    pairs_total: int
    missing_ccy: List[str]
    pair_momentum: Dict[str, PairMomentum]
    ccy_short: Dict[str, float]
    ccy_long: Dict[str, float]
    ccy_blended_raw: Dict[str, float]
    ccy_blended: Dict[str, float]
    coverage: float
    errors: List[str] = field(default_factory=list)
    ccy_consistency: Dict[str, float] = field(default_factory=dict)
    ccy_trend: Dict[str, Dict[str, int]] = field(default_factory=dict)

    def alignment(self, inst: str, side: str) -> float:
        base, quote = inst.replace("/", "_").split("_")
        score = float(self.ccy_blended.get(base, 0.0)) - float(self.ccy_blended.get(quote, 0.0))
        return score if str(side).upper() in ("BUY", "LONG") else -score

    def ccy_trend_lines(self) -> str:
        ranked = sorted(self.ccy_consistency.items(), key=lambda item: item[1], reverse=True)
        return "\n".join(
            f"[CCY-TREND] {ccy}: UP={self.ccy_trend.get(ccy, {}).get('up', 0)} "
            f"DOWN={self.ccy_trend.get(ccy, {}).get('down', 0)} "
            f"-> consistency={consistency:.2f}"
            for ccy, consistency in ranked
        )

    def ranking_lines(self, top: int = 4) -> str:
        ranked = sorted(self.ccy_blended.items(), key=lambda item: item[1], reverse=True)
        strong = ", ".join(f"{ccy}:{value:+.2f}" for ccy, value in ranked[:top])
        weak = ", ".join(f"{ccy}:{value:+.2f}" for ccy, value in ranked[-top:])
        head = (
            f"[STRENGTH28] status={self.status} coverage={self.pairs_done}/{self.pairs_total} "
            f"({self.coverage:.0%}) missing_ccy={self.missing_ccy or 'none'}\n"
            f"[STRENGTH28] strong: {strong}\n[STRENGTH28] weak:   {weak}"
        )
        trend = self.ccy_trend_lines()
        return f"{head}\n{trend}" if trend else head

    def to_record(self) -> Dict[str, Any]:
        return {
            "event": "STRENGTH28_CYCLE",
            "ts": self.ts_iso,
            "status": self.status,
            "pairs_done": self.pairs_done,
            "pairs_total": self.pairs_total,
            "coverage": round(self.coverage, 4),
            "missing_ccy": self.missing_ccy,
            "pairs": {
                pair: {
                    "short": None if momentum.short is None else round(momentum.short, 6),
                    "long": None if momentum.long is None else round(momentum.long, 6),
                    "blended": round(momentum.blended, 6),
                    "tfs_used": momentum.tfs_used,
                    "atrs": {key: round(value, 8) for key, value in momentum.atrs.items()},
                }
                for pair, momentum in self.pair_momentum.items()
            },
            "ccy_short": {key: round(value, 6) for key, value in self.ccy_short.items()},
            "ccy_long": {key: round(value, 6) for key, value in self.ccy_long.items()},
            "ccy_blended": {key: round(value, 6) for key, value in self.ccy_blended.items()},
            "ccy_consistency": {key: round(value, 4) for key, value in self.ccy_consistency.items()},
            "ccy_trend": {key: dict(value) for key, value in self.ccy_trend.items()},
            "errors": self.errors,
        }


def _true_range_atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int = 14) -> Optional[float]:
    if len(c) < n + 1:
        return None
    true_range = np.maximum.reduce(
        [h[1:] - l[1:], np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])]
    )
    value = float(true_range[-n:].mean())
    return value + 1e-12 if value > 0 else None


def tf_momentum(data: Dict[str, np.ndarray]) -> Tuple[Optional[float], Optional[float]]:
    c = np.asarray(data.get("c"), dtype=float)
    h = np.asarray(data.get("h"), dtype=float)
    l = np.asarray(data.get("l"), dtype=float)
    if len(c) < MIN_CANDLES:
        return None, None
    slope = float(np.polyfit(np.arange(len(c)), c, 1)[0])
    atr = _true_range_atr(h, l, c)
    if atr is None or atr <= 0:
        return None, None
    return slope / atr, float(atr)


def zscore(raw: Dict[str, float]) -> Dict[str, float]:
    if not raw:
        return {}
    values = np.array(list(raw.values()), dtype=float)
    std = max(float(values.std()), 1e-6)
    mean = float(values.mean())
    return {key: float((value - mean) / std) for key, value in raw.items()}


def _weighted_mean(items: List[Tuple[float, float]]) -> Optional[float]:
    if not items:
        return None
    total_weight = sum(weight for weight, _ in items)
    if total_weight <= 0:
        return None
    return sum(weight * value for weight, value in items) / total_weight


def _bucketize(pairs: Dict[str, PairMomentum], attr: str) -> Dict[str, float]:
    buckets: Dict[str, List[float]] = {}
    for inst, momentum in pairs.items():
        value = getattr(momentum, attr, None)
        if value is None:
            continue
        base, quote = inst.split("_")
        buckets.setdefault(base, []).append(value)
        buckets.setdefault(quote, []).append(-value)
    return {ccy: float(np.mean(values)) for ccy, values in buckets.items() if values}


def _pair_trend(momentum: Optional[PairMomentum]) -> Optional[str]:
    if momentum is None or momentum.blended is None:
        return None
    return "UP" if momentum.blended > 0 else "DOWN"


def consistency_pairs(universe: Optional[List[str]] = None) -> List[str]:
    universe_set = set(universe or [])
    pairs: List[str] = []
    for left, right in combinations(CONSISTENCY_CCY, 2):
        forward, reverse = f"{left}_{right}", f"{right}_{left}"
        if forward in universe_set:
            pairs.append(forward)
        elif reverse in universe_set:
            pairs.append(reverse)
        else:
            pairs.append(forward)
    return pairs


def assert_consistency_subset(universe: Optional[List[str]] = None) -> bool:
    universe_set = set(universe or [])
    pairs = consistency_pairs(universe_set)
    missing = [pair for pair in pairs if pair not in universe_set]
    if missing:
        raise AssertionError(f"consistency pairs not in 28-pair universe: {missing}")
    if len(pairs) != 15:
        raise AssertionError(f"expected 15 consistency pairs, got {len(pairs)}")
    return True


def compute_ccy_consistency(
    pair_momentum: Dict[str, PairMomentum],
    universe: Optional[List[str]] = None,
) -> Tuple[Dict[str, float], Dict[str, Dict[str, int]]]:
    counts = {ccy: {"up": 0, "down": 0, "missing": 0} for ccy in CONSISTENCY_CCY}
    for inst in consistency_pairs(universe):
        base, quote = inst.split("_")
        trend = _pair_trend(pair_momentum.get(inst))
        for ccy, is_base in ((base, True), (quote, False)):
            if ccy not in counts:
                continue
            entry = counts[ccy]
            if trend is None:
                entry["missing"] += 1
            elif (trend == "UP") == is_base:
                entry["up"] += 1
            else:
                entry["down"] += 1
    consistency = {
        ccy: (
            DEFAULT_CONSISTENCY
            if values["missing"] > 0
            else max(values["up"], values["down"]) / CONSISTENCY_PAIR_COUNT
        )
        for ccy, values in counts.items()
    }
    return consistency, counts


class TimeEma:
    def __init__(self, state_path: Path, half_life_sec: float = HALF_LIFE_SEC):
        self.state_path = Path(state_path)
        self.half_life_sec = half_life_sec
        self._state: Dict[str, Dict[str, float]] = {}
        self._load()

    def _load(self) -> None:
        try:
            if self.state_path.exists():
                self._state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            self._state = {}

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self._state, indent=1), encoding="utf-8")
            temporary.replace(self.state_path)
        except Exception:
            pass

    def update(self, scores: Dict[str, float], now: Optional[float] = None) -> Dict[str, float]:
        timestamp = float(now if now is not None else time.time())
        output: Dict[str, float] = {}
        for ccy, value in scores.items():
            previous = self._state.get(ccy)
            if previous is None:
                alpha = 1.0
                smoothed = float(value)
            else:
                elapsed = max(timestamp - float(previous.get("ts", timestamp)), 0.0)
                alpha = 1.0 - 0.5 ** (elapsed / self.half_life_sec)
                smoothed = alpha * float(value) + (1.0 - alpha) * float(previous.get("v", value))
            output[ccy] = smoothed
            self._state[ccy] = {"v": smoothed, "ts": timestamp}
        self._save()
        return output


def compute_pair_momentum(
    inst: str,
    provider: CandleProvider,
    pair_config: Callable[[str], Dict[str, Any]],
) -> Optional[PairMomentum]:
    config = pair_config(inst)
    weights = config.get("weights", {"H1": 1.0})
    short_items: List[Tuple[float, float]] = []
    long_items: List[Tuple[float, float]] = []
    all_items: List[Tuple[float, float]] = []
    atrs: Dict[str, float] = {}
    used: List[str] = []
    for timeframe, weight in weights.items():
        granularity = TF_GRANULARITY.get(timeframe, timeframe)
        data = provider(inst, granularity)
        if not data:
            continue
        momentum, atr = tf_momentum(data)
        if momentum is None:
            continue
        atrs[timeframe] = atr
        used.append(timeframe)
        if timeframe in SHORT_TFS:
            short_items.append((float(weight), momentum))
        else:
            long_items.append((float(weight), momentum))
        all_items.append((float(weight), momentum))
    blended = _weighted_mean(all_items)
    if blended is None:
        return None
    return PairMomentum(
        pair=inst,
        short=_weighted_mean(short_items),
        long=_weighted_mean(long_items),
        blended=blended,
        atrs=atrs,
        tfs_used=used,
    )


def build_report(
    provider: CandleProvider,
    universe: List[str],
    pair_config: Callable[[str], Dict[str, Any]],
    ema: Optional[TimeEma] = None,
    now: Optional[float] = None,
) -> StrengthReport:
    errors: List[str] = []
    pairs: Dict[str, PairMomentum] = {}
    for inst in universe:
        try:
            momentum = compute_pair_momentum(inst, provider, pair_config)
            if momentum is not None:
                pairs[inst] = momentum
        except Exception as exc:
            errors.append(f"{inst}: {type(exc).__name__}: {exc}")

    ccy_short = zscore(_bucketize(pairs, "short"))
    ccy_long = zscore(_bucketize(pairs, "long"))
    ccy_blended_raw = zscore(_bucketize(pairs, "blended"))
    smoother = ema or TimeEma(state_path=Path("/tmp/strength_28_state.json"))
    ccy_blended = smoother.update(ccy_blended_raw, now=now)

    present = {ccy for inst in pairs for ccy in inst.split("_")}
    missing = [ccy for ccy in REQUIRED_CCY if ccy not in present]
    coverage = len(pairs) / len(universe) if universe else 0.0
    status = "OK" if len(pairs) >= MIN_PAIRS and not missing else "INCOMPLETE"

    try:
        assert_consistency_subset(universe)
    except AssertionError as exc:
        errors.append(str(exc))

    ccy_consistency, ccy_trend = compute_ccy_consistency(pairs, universe)
    return StrengthReport(
        ts_iso=datetime.now(timezone.utc).isoformat(),
        status=status,
        pairs_done=len(pairs),
        pairs_total=len(universe),
        missing_ccy=missing,
        pair_momentum=pairs,
        ccy_short=ccy_short,
        ccy_long=ccy_long,
        ccy_blended_raw=ccy_blended_raw,
        ccy_blended=ccy_blended,
        coverage=coverage,
        errors=errors,
        ccy_consistency=ccy_consistency,
        ccy_trend=ccy_trend,
    )


def basket_multiplier(report: Optional[StrengthReport], inst: str, side: str, weight: float = 0.15) -> float:
    if report is None:
        return 1.0
    try:
        base, quote = inst.replace("/", "_").split("_")
        consensus = float(report.ccy_blended.get(base, 0.0)) - float(report.ccy_blended.get(quote, 0.0))
        if str(side).upper() in ("SELL", "SHORT"):
            consensus = -consensus
    except Exception:
        return 1.0
    if abs(consensus) < 1e-12:
        return 1.0
    multiplier = 1.0 + max(-1.0, min(1.0, consensus)) * weight
    return max(CLIP_MULT_LOW, min(CLIP_MULT_HIGH, multiplier))
