"""28-pair cross-sectional strength matrix — **ai_training_cnn 薄适配层（观察层）**.

计算逻辑来自零依赖共享核 ``currency_strength.strength``（见
``docs/STRENGTH28_SHARED_CORE_PLAN_20261230.md`` §6.2 / §7-5 / §7-4）。

职责划分：
  - **共享核**：所有纯计算（tf_momentum / z-score / EMA / consistency / 报告）。
  - **本适配层（项目侧注入）**：取数 (:func:`default_provider` → 包住
    ``utils.trading_core.get_candles``)、universe (:func:`load_universe` 读本项目
    ``mc_data.yml``)、时间框架模板 (:func:`pair_config`)、日志/状态路径
    (本项目 ``logs/``)、env 开关 (:func:`enabled` / :func:`basket_weight`)。

**观察层**：仅产出 28 对强弱报告 + 落 ``logs/strength_28_*.jsonl``，
**不参与任何候选/排序/下单决策**；开关 ``STRENGTH_28_ENABLED`` 默认 **off**，
且全程 fail-safe（异常/零数据 → ``None``，主链路行为不变）。

与 ``gemini_ai/utils/strength_matrix_28.py`` 的 shim 同 API，故两 bot 共享同一份
共享核实现，只是注入项各自不同。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

try:  # PyYAML 仅在 universe 加载时需要
    import yaml
except ImportError:  # pragma: no cover - 环境依赖
    yaml = None

# ---------- 共享核（实现来源） ----------
# 防御：仓库内若残留一个只剩 __pycache__ 的 ``currency_strength/`` 目录，Python 会把它
# 当成 namespace package，且在 sys.path 上抢在已安装包之前 → ``currency_strength.strength``
# 解析到空目录，CandleProvider 等导出全缺失（收集期 ERROR），整个观察层被静默禁用。
# 这里在真正 import 之前 fail-fast，把「环境劫持」变成一条可操作的报错。
import currency_strength as _core_pkg

_ROOT = Path(__file__).resolve().parent.parent
_core_paths = [Path(p).resolve() for p in getattr(_core_pkg, "__path__", [])]
if not _core_paths or any(_ROOT == p or _ROOT in p.parents for p in _core_paths):
    raise ImportError(
        f"currency_strength 解析到了仓库内目录 {_core_paths or '<namespace package>'} "
        f"(仓库根 {_ROOT})。仓库里残留的 currency_strength/（通常只剩 __pycache__）会作为 "
        "namespace package 抢在已安装的 pip 包之前，导致 CandleProvider 等导出缺失"
        "（表现为收集期 ImportError，观察层被静默禁用）。请删除该残留目录后重跑，例如："
        f" rm -rf {_ROOT / 'currency_strength'}"
    )

from currency_strength import strength as _core
from currency_strength.strength import (
    CandleProvider,
    PairMomentum,
    StrengthReport,
    assert_consistency_subset as _core_assert_consistency_subset,
    compute_ccy_consistency as _core_compute_ccy_consistency,
    compute_pair_momentum as _core_compute_pair_momentum,
    consistency_pairs as _core_consistency_pairs,
    tf_momentum,
    zscore,
)
from currency_strength.strength.matrix import (
    _bucketize,
    _pair_trend,
    _true_range_atr,
    _weighted_mean,
)
from currency_strength.strength import matrix as _core_m

# 可调常量（与共享核默认值一致；env 覆盖见 enabled()/basket_weight()）
SHORT_TFS = _core_m.SHORT_TFS
LONG_TFS = _core_m.LONG_TFS
TF_GRANULARITY = _core_m.TF_GRANULARITY
MIN_PAIRS = _core_m.MIN_PAIRS
REQUIRED_CCY = _core_m.REQUIRED_CCY
CONSISTENCY_CCY = _core_m.CONSISTENCY_CCY
CONSISTENCY_PAIR_COUNT = _core_m.CONSISTENCY_PAIR_COUNT
DEFAULT_CONSISTENCY = _core_m.DEFAULT_CONSISTENCY
HALF_LIFE_SEC = _core_m.HALF_LIFE_SEC
CLIP_MULT_LOW, CLIP_MULT_HIGH = _core_m.CLIP_MULT_LOW, _core_m.CLIP_MULT_HIGH
CANDLE_COUNT = _core_m.CANDLE_COUNT
MIN_CANDLES = _core_m.MIN_CANDLES
DEFAULT_BASKET_WEIGHT = 0.15

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
STATE_PATH = LOG_DIR / "strength_28_state.json"
UNIVERSE_PATH = ROOT / "mc_data.yml"  # 本项目 28 对 universe 来源


def _truthy(raw: Optional[str], default: bool) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "t", "yes", "y", "on")


def enabled() -> bool:
    """观察层总开关：env 优先，**默认 off（谨慎）**。"""
    return _truthy(os.environ.get("STRENGTH_28_ENABLED"), False)


def basket_weight() -> float:
    """篮子排序融合权重；0 = 只记录不参与排序（观察层不调用，保留 API 一致性）。"""
    raw = os.environ.get("STRENGTH_28_BASKET_WEIGHT")
    try:
        w = float(raw) if raw not in (None, "") else DEFAULT_BASKET_WEIGHT
    except ValueError:
        w = DEFAULT_BASKET_WEIGHT
    return max(0.0, min(1.0, w))


# ---------- universe ----------
def _normalize(inst: str) -> Optional[str]:
    s = str(inst).strip().upper().replace("/", "").replace("_", "")
    if len(s) == 6 and s.isalpha():
        return f"{s[:3]}_{s[3:]}"
    return None


def _fallback_universe(path: Path) -> List[str]:
    if yaml is None or not path.exists():
        return []
    try:
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        raw = cfg.get("pairs") or []
    except Exception:
        return []
    out: List[str] = []
    for item in raw:
        inst = _normalize(item)
        if inst and inst not in out:
            out.append(inst)
    return out


def load_universe(path: Optional[str] = None) -> List[str]:
    """28 对 OANDA instrument 列表（EUR_USD 形式）。读本项目 ``mc_data.yml``。"""
    return _fallback_universe(Path(path or str(UNIVERSE_PATH)))


# ---------- 模板配置（本项目不依赖 router；用共享核内置兜底） ----------
def pair_config(inst: str) -> Dict[str, Any]:  # noqa: ARG001 - 注入签名需保留 inst
    return {"primary": "H1", "confirm": ["H4"], "weights": {"H1": 0.4, "H4": 0.6}}


# ---------- 计算（转发共享核，注入项目 pair_config / universe） ----------
def compute_pair_momentum(inst: str, provider: CandleProvider) -> Optional[PairMomentum]:
    return _core_compute_pair_momentum(inst, provider, pair_config)


class TimeEma(_core.TimeEma):
    """项目默认把状态持久化到 ``STATE_PATH``（共享核默认纯内存）。"""

    def __init__(self, state_path: Path = STATE_PATH, half_life_sec: float = HALF_LIFE_SEC):
        super().__init__(state_path=state_path, half_life_sec=half_life_sec)


def consistency_pairs(universe: Optional[List[str]] = None) -> List[str]:
    return _core_consistency_pairs(list(universe) if universe is not None else load_universe())


def assert_consistency_subset(universe: Optional[List[str]] = None) -> bool:
    return _core_assert_consistency_subset(
        list(universe) if universe is not None else load_universe()
    )


def compute_ccy_consistency(pair_momentum, universe: Optional[List[str]] = None):
    return _core_compute_ccy_consistency(
        pair_momentum, list(universe) if universe is not None else load_universe()
    )


# ---------- 默认 provider（接入本项目已验证的 OANDA 取数） ----------
def default_provider(inst: str, tf: str) -> Optional[Dict[str, np.ndarray]]:
    """经 utils.trading_core.get_candles（OANDA InstrumentsCandles）取数。"""
    try:
        from utils.trading_core import get_candles

        candles = get_candles(inst, tf, CANDLE_COUNT)
    except Exception as e:  # pragma: no cover - 网络/凭据环境相关
        print(f"[STRENGTH28] provider {inst} {tf} failed: {e}")
        return None
    if not candles:
        return None
    try:
        return {
            "h": np.array([float(c["mid"]["h"]) for c in candles]),
            "l": np.array([float(c["mid"]["l"]) for c in candles]),
            "c": np.array([float(c["mid"]["c"]) for c in candles]),
        }
    except Exception:
        return None


def build_report(
    provider: Optional[CandleProvider] = None,
    universe: Optional[List[str]] = None,
    ema: Optional[_core.TimeEma] = None,
    now: Optional[float] = None,
) -> StrengthReport:
    return _core.build_report(
        provider or default_provider,
        universe if universe is not None else load_universe(),
        pair_config=pair_config,
        ema=ema or TimeEma(),
        now=now,
    )


def append_record(record: Dict[str, Any]) -> Optional[Path]:
    """观察日志：按日期追加 JSONL（分析副产品，不参与交易决策）。"""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        day = record.get("ts", "")[:10].replace("-", "") or "unknown"
        path = LOG_DIR / f"strength_28_{day}.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return path
    except Exception as e:
        print(f"[STRENGTH28] append_record failed: {e}")
        return None


def safe_compute(
    provider: Optional[CandleProvider] = None,
    write_log: bool = True,
) -> Optional[StrengthReport]:
    """fail-safe 入口：异常或零可用数据返回 ``None``，调用方保持原行为。"""
    try:
        report = build_report(provider=provider)
        if report.pairs_done == 0:
            print("[STRENGTH28] no usable pair data this cycle → skipped (no change)")
            return None
        if write_log:
            append_record(report.to_record())
        return report
    except Exception as e:
        print(f"[STRENGTH28] safe_compute disabled this cycle: {type(e).__name__}: {e}")
        return None


def basket_multiplier(report: Optional[StrengthReport], inst: str, side: str) -> float:
    """供排序使用：0.5–1.5 截断的排序乘子；无报告/覆盖不全 → 1.0（观察层默认不用）。"""
    return _core.basket_multiplier(report, inst, side, basket_weight())


def main() -> int:  # pragma: no cover - CLI 手动验证入口
    report = safe_compute()
    if report is None:
        print("[STRENGTH28] no report (provider/credentials unavailable)")
        return 1
    print(report.ranking_lines())
    print(f"[STRENGTH28] pairs={report.pairs_done}/{report.pairs_total} "
          f"errors={len(report.errors)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
