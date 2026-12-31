"""
C2 W4 — execution-path full scan (fx_trade_bot_v685.py).

Spec: docs/C2/C2_DEVELOPMENT_SPEC_v2_20261231.md §W4 (L116-120).

The Step-1 candidate source is chosen by the pure helper `_select_scan_source`:
  * C2_EVAL_ENABLED  → "eval"  (full 28-pair universe; switch wins)
  * Top-3×3 builder  → "top"   (USE_TOP_PAIRS_ONLY, hard-wired True in baseline)
  * C2_EXEC_FULL_SCAN→ "full"  (whole EXEC_PAIRS roster; W4)

OFF ⇒ identical to the baseline Top-3×3 selection. The switch is read from the
process env (default OFF) so demo / live / shadow can differ without a second
code path. No network, no OANDA calls, no orders.

Run:  python -m pytest tests/test_c2_w4_full_scan.py -q
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"

C2_KEYS = ("C2_EVAL_ENABLED", "C2_CCY8_ENABLED", "C2_EXEC_EXTRA", "C2_EXEC_FULL_SCAN")


def _src():
    return BOT.read_text(encoding="utf-8")


def _load(env, name):
    """Exec the shipped module once with `env` applied to a clean C2 env.

    The bot parses argv at import time (unguarded `parse_args()`), so pytest's
    own arguments are hidden while the module is executed.
    """
    saved_argv = sys.argv
    saved_env = {k: os.environ.get(k) for k in C2_KEYS}
    for k in C2_KEYS:
        os.environ.pop(k, None)
    os.environ.update({k: str(v) for k, v in env.items()})
    try:
        spec = importlib.util.spec_from_file_location(name, BOT)
        module = importlib.util.module_from_spec(spec)
        sys.argv = ["fx_trade_bot_v685.py"]
        spec.loader.exec_module(module)
    finally:
        sys.argv = saved_argv
        for k in C2_KEYS:
            os.environ.pop(k, None)
            if saved_env[k] is not None:
                os.environ[k] = saved_env[k]
    return module


@pytest.fixture(scope="module")
def bot():
    return _load({}, "fx_trade_bot_v685_w4")


# ── the real shipped decision function (no logic copy) ──────────────────────
def test_select_scan_source_truth_table(bot):
    f = bot._select_scan_source
    # (eval_enabled, top_pairs_only, exec_full_scan) -> source
    assert f(True, True, False) == "eval"   # eval universe wins
    assert f(True, True, True) == "eval"    # …even with full scan on
    assert f(True, False, False) == "eval"
    assert f(False, True, False) == "top"   # baseline: Top-3×3
    assert f(False, True, True) == "full"   # W4: full scan overrides Top-3×3
    assert f(False, False, False) == "full"  # Top-3×3 already disabled
    assert f(False, False, True) == "full"


def test_baseline_still_selects_top_pairs(bot):
    # With every switch off, the baseline Top-3×3 builder is still the source.
    assert bot.C2_EVAL_ENABLED is False
    assert bot.C2_EXEC_FULL_SCAN is False
    assert bot.USE_TOP_PAIRS_ONLY is True
    assert bot._select_scan_source(
        bot.C2_EVAL_ENABLED, bot.USE_TOP_PAIRS_ONLY, bot.C2_EXEC_FULL_SCAN
    ) == "top"


# ── the switch is read from the process env, default OFF ────────────────────
def test_full_scan_switch_defaults_off():
    assert 'C2_EXEC_FULL_SCAN = _c2_flag("C2_EXEC_FULL_SCAN", False)' in _src()


def test_full_scan_switch_reads_env():
    m = _load({"C2_EXEC_FULL_SCAN": "1"}, "fx_trade_bot_v685_w4_on")
    assert m.C2_EXEC_FULL_SCAN is True
    assert m._select_scan_source(False, m.USE_TOP_PAIRS_ONLY, m.C2_EXEC_FULL_SCAN) == "full"


# ── wiring guards: Step-1 dispatches on the helper ──────────────────────────
def test_step1_dispatches_on_scan_source():
    src = _src()
    assert "_scan_source = _select_scan_source(" in src
    assert 'elif _scan_source == "top":' in src
    assert 'if _scan_source == "eval":' in src
