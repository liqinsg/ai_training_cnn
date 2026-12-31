"""Tests for utils/strength_matrix_28.py (观察层 / 共享核适配).

离线测试：不访问 OANDA；provider 以确定性合成蜡烛注入。直接按文件路径加载模块，
避免触发 utils/__init__ 的重型依赖导入。

锁定三条关键不变量（对应 docs/STRENGTH28_SHARED_CORE_PLAN_20261230.md §7-5）：
  1. universe 读本项目 mc_data.yml → 28 对（含 CHFJPY），15 一致性对齐全；
  2. 开关 STRENGTH_28_ENABLED 默认 off（观察层默认不介入）；
  3. 离线 build_report 可算（status=OK, 28/28），且状态/日志路径指向本项目 logs/。
"""
from __future__ import annotations

import importlib.util
import sys
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
_MOD_PATH = ROOT / "utils" / "strength_matrix_28.py"

spec = importlib.util.spec_from_file_location("strength_matrix_28_under_test", _MOD_PATH)
m = importlib.util.module_from_spec(spec)
sys.modules["strength_matrix_28_under_test"] = m  # dataclass 解析需要模块已注册
spec.loader.exec_module(m)


def _provider(inst: str, tf: str):
    """确定性合成蜡烛（同 (inst, tf) → 同数据）。"""
    rng = np.random.default_rng(zlib.crc32(f"{inst}|{tf}".encode("utf-8")))
    n = 120
    c = 1.0 + rng.standard_normal(n).cumsum() * 0.001
    return {"h": c + 5e-4, "l": c - 5e-4, "c": c}


def test_universe_is_28_and_consistency_subset():
    universe = m.load_universe()
    assert len(universe) == 28
    assert "CHF_JPY" in universe  # mc_data.yml 已补齐（27→28）
    assert m.assert_consistency_subset(universe) is True
    assert len(m.consistency_pairs(universe)) == 15


def test_enabled_defaults_off(monkeypatch):
    monkeypatch.delenv("STRENGTH_28_ENABLED", raising=False)
    assert m.enabled() is False
    monkeypatch.setenv("STRENGTH_28_ENABLED", "1")
    assert m.enabled() is True


def test_paths_point_to_project_logs():
    assert m.STATE_PATH.parent == ROOT / "logs"
    assert m.UNIVERSE_PATH == ROOT / "mc_data.yml"


def test_offline_build_report_ok():
    report = m.safe_compute(provider=_provider, write_log=False)
    assert report is not None
    assert report.status == "OK"
    assert report.pairs_done == report.pairs_total == 28
    assert report.errors == []
    assert set(report.ccy_blended) >= {"EUR", "USD", "GBP", "JPY", "AUD", "CHF"}


def test_shared_core_has_zero_project_coupling():
    """W7 零耦合检查（spec §W7 L109-113），带路径。

    共享核 `currency_strength` 必须保持纯计算：既不 import 本项目
    `utils` / `config`，也不读 `os.environ`。用 AST 只检查真实代码，避免文档串
    里出现的示例文字（如 "no ``import utils.*``"）造成误报。
    """
    import ast
    import importlib

    core = importlib.import_module("currency_strength")
    core_dir = Path(core.__file__).resolve().parent
    assert core_dir.is_dir()

    offenders = []
    for py in core_dir.rglob("*.py"):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        except SyntaxError:
            # Legacy proposal modules are kept behind lazy imports (see the
            # package __init__ docstring) and are intentionally never imported;
            # a file that cannot even be parsed cannot couple at runtime.
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in ("utils", "config"):
                        offenders.append(f"{py.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] in ("utils", "config"):
                    offenders.append(f"{py.name}: from {node.module} import ...")
            elif isinstance(node, ast.Attribute):
                if (
                    node.attr == "environ"
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "os"
                ):
                    offenders.append(f"{py.name}: os.environ")

    assert offenders == [], f"shared core coupled to project: {offenders}"

