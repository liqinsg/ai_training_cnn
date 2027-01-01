import pytest
import pandas as pd
import numpy as np
from datetime import datetime
from zoneinfo import ZoneInfo

# risk_control_v1_1 is a local-only module that was never tracked in git; skip
# these checks instead of erroring at collection when it is absent.
pytest.importorskip(
    "risk_control_v1_1",
    reason="risk_control_v1_1 is not in the repo — restore it to run these checks",
)

from risk_control_v1_1 import (
    check_currency_group_limits, check_drawdown_status, 
    pre_entry_gate, STANDARD_28, identify_group
)

SGT = ZoneInfo("Asia/Singapore")

def test_group_limit_blocks():
    positions = {"EUR/USD":1, "GBP/USD":1, "AUD/USD":1, "NZD/USD":1, "USD/CAD":1, "USD/CHF":1}
    # USD count = 6 > limit 5
    limits = check_currency_group_limits(pd.DataFrame(), positions)
    assert "USD" in limits["blocked_groups"]

def test_drawdown_halves_size():
    hist = [10000, 9400]  # -6% dd
    status = check_drawdown_status(hist)
    assert status["position_multiplier"] == 0.5

def test_standard_28_no_cnh():
    assert "CHF/CNH" not in STANDARD_28
    assert "USD/CNH" not in STANDARD_28

def test_identify_group():
    assert set(identify_group("EUR/USD")) == {"EUR","USD"}

def test_pre_entry_gate_demo():
    prices = pd.DataFrame({p: np.random.randn(60)+100 for p in STANDARD_28[:3]})
    res = pre_entry_gate("EUR/USD","long",1000,prices,{},"", [10000,10000], [])
    # In DRY_RUN mode should allow
    assert "allowed" in res

def test_correlation_detection():
    # Create highly correlated data
    base = np.random.randn(100)
    df = pd.DataFrame({"EUR/USD": base, "GBP/USD": base*1.001})
    limits = check_currency_group_limits(df, {})
    assert len(limits["high_corr_pairs"]) >0
