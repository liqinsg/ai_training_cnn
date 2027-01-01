"""C2 — 28 对 universe 单一事实来源一致性测试.

Spec: docs/C2/C2_DEVELOPMENT_SPEC_v2_20261231.md §W1 (L227) / §W7 (L108).

单一事实来源 = ``forex_pairs.json`` 的 ``EVAL_UNIVERSE``（经 ``config_bot`` 暴露）。
本测试锁定「禁止第三份 28 对定义」：

  1. 孤儿路由器 ``global_portfolio_router*.py`` 的 ``UNIVERSE`` 就是
     ``EVAL_UNIVERSE``（接线复用，不再内联字面量）；
  2. ``mc_data.yml`` 的 28 对（清洁符号）与 ``EVAL_UNIVERSE`` 同集合，防漂移。

离线：不访问 OANDA、不下单。

Run:  python -m pytest tests/test_c2_universe_single_source.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import config_bot  # noqa: E402

ROUTER_FILES = (
    BASE_DIR / "global_portfolio_router.py",
    BASE_DIR / "global_portfolio_router_v1_1_4.py",
)


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = mod
    spec.loader.exec_module(mod)
    return mod


def _normalize(sym: str) -> str:
    """清洁符号 → OANDA 名：``EURUSD`` → ``EUR_USD``。"""
    s = str(sym).strip().upper().replace("/", "").replace("_", "")
    return f"{s[:3]}_{s[3:]}"


def test_eval_universe_is_28():
    assert len(config_bot.EVAL_UNIVERSE) == 28


def test_routers_resolve_to_single_source():
    for path in ROUTER_FILES:
        mod = _load(path)
        assert mod.UNIVERSE == list(config_bot.EVAL_UNIVERSE), path.name


def test_routers_do_not_reinline_universe():
    # 源码守卫：UNIVERSE 必须来自 config_bot，不得再出现内联的 28 对清单。
    for path in ROUTER_FILES:
        src = path.read_text(encoding="utf-8")
        assert "from config_bot import EVAL_UNIVERSE as UNIVERSE" in src, path.name
        assert "UNIVERSE = [" not in src, path.name


def test_mc_data_matches_eval_universe():
    import yaml

    cfg = yaml.safe_load((BASE_DIR / "mc_data.yml").read_text(encoding="utf-8"))
    pairs = cfg["pairs"]
    assert len(pairs) == 28
    assert {_normalize(p) for p in pairs} == set(config_bot.EVAL_UNIVERSE)
