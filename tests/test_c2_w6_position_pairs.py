"""
C2 W6 bugfix — POSITION_PAIRS must include the account's own bot-owned pairs.

Spec: docs/C2/C2_DEVELOPMENT_SPEC_v2_20261231.md §W6 (L72-88): the position
roster is "everything we could possibly be holding", i.e. it must include the
pairs of open positions this bot owns in the account.

Before this fix, POSITION_PAIRS was derived only from EVAL/EXEC at import. With
C2_EVAL_ENABLED=0 and no C2_EXEC_EXTRA, a pair that is no longer in the roster
(a rolled-back canary, e.g. EUR_NZD) got NO trailing / time-expiry handling even
while a bot position was still open on it. The account-wide open trades are now
grafted in at the start of the run via the shipped pure helper
`_owned_position_pairs`, driven by a read-only OpenTrades lookup.

No network, no OANDA calls, no orders.

Run:  python -m pytest tests/test_c2_w6_position_pairs.py -q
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
    """Exec the shipped module once with `env` applied to a clean C2 env."""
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
    return _load({}, "fx_trade_bot_v685_position_pairs")


def _o2y():
    # Synthetic OANDA→Yahoo map keeps the test independent of profile config.
    return {
        "EUR_NZD": "EUR_NZD",
        "NZD_CAD": "NZD_CAD",
        "GBP_NZD": "GBP_NZD",
        "EUR_USD": "EUR_USD",
    }


# ── the shipped helper (no logic copy) ──────────────────────────────────────
def test_owned_pairs_grafted_into_position_roster(bot):
    roster = ["EUR_USD"]
    trades = [
        # owned via clientExtensions.id
        {"instrument": "EUR_NZD", "client_ext": {"id": bot.OWNER_CLIENT_EXT_ID}},
        # owned via clientExtensions.tag
        {"instrument": "NZD_CAD", "client_ext": {"tag": bot.OWNER_CLIENT_EXT_TAG}},
        # owned via the full tag set
        {"instrument": "GBP_NZD", "client_ext": {}, "tags": list(bot.OWNER_TAGS)},
        # NOT owned — another process / older bot
        {"instrument": "AUD_CAD", "client_ext": {"id": "someone_else"}, "tags": ["other"]},
        # owned but not a known instrument → dropped, not trusted blindly
        {"instrument": "ZZZ_YYY", "client_ext": {"id": bot.OWNER_CLIENT_EXT_ID}},
    ]
    extended, added = bot._owned_position_pairs(
        roster,
        trades,
        _o2y(),
        bot.OWNER_CLIENT_EXT_ID,
        bot.OWNER_CLIENT_EXT_TAG,
        bot.OWNER_TAGS,
    )
    assert added == ["EUR_NZD", "NZD_CAD", "GBP_NZD"]
    # Original members are preserved, order-first.
    assert extended[0] == "EUR_USD"
    assert set(extended) == {"EUR_USD", "EUR_NZD", "NZD_CAD", "GBP_NZD"}
    assert "AUD_CAD" not in extended  # not owned
    assert "ZZZ_YYY" not in extended  # unmapped instrument


def test_owned_pairs_are_deduplicated(bot):
    roster = ["EUR_USD", "EUR_NZD"]
    trades = [
        # already in the roster → must not be added twice
        {"instrument": "EUR_NZD", "client_ext": {"id": bot.OWNER_CLIENT_EXT_ID}},
        # a pair that maps back to an existing roster member
        {"instrument": "EUR_USD", "client_ext": {"id": bot.OWNER_CLIENT_EXT_ID}},
        # duplicate open trade on the same instrument
        {"instrument": "EUR_NZD", "client_ext": {"tag": bot.OWNER_CLIENT_EXT_TAG}},
    ]
    extended, added = bot._owned_position_pairs(
        roster,
        trades,
        _o2y(),
        bot.OWNER_CLIENT_EXT_ID,
        bot.OWNER_CLIENT_EXT_TAG,
        bot.OWNER_TAGS,
    )
    assert added == []
    assert extended == ["EUR_USD", "EUR_NZD"]


def test_no_trades_leaves_roster_unchanged(bot):
    roster = ["EUR_USD", "GBP_USD"]
    extended, added = bot._owned_position_pairs(
        roster, [], _o2y(), bot.OWNER_CLIENT_EXT_ID, bot.OWNER_CLIENT_EXT_TAG, bot.OWNER_TAGS
    )
    assert extended == roster
    assert added == []


# ── wiring guards: the run grafts the account's owned pairs in ──────────────
def test_run_grafts_owned_pairs_before_the_scan():
    src = _src()
    assert "global POSITION_PAIRS" in src
    assert "POSITION_PAIRS, _added_pos_pairs = _owned_position_pairs(" in src
    # The account-wide lookup must precede the max-open early gate / Step 6 scan.
    graft = src.index("POSITION_PAIRS, _added_pos_pairs = _owned_position_pairs(")
    early_gate = src.index("MAX_OPEN EARLY-GATE")
    step6_scan = src.index('POSITION_PAIRS if _opt("OWNED_SCAN_ALL_PAIRS", True)')
    assert graft < early_gate < step6_scan
    # Read-only: a failed lookup must not abort the run.
    assert "list_open_trades(api, OANDA_ACCOUNT_ID)" in src


def test_reverse_map_exists():
    m = _load({}, "fx_trade_bot_v685_o2y")
    assert m._OANDA_TO_YAHOO, "reverse instrument map is empty"
    # Round-trip on a known pair.
    assert m._OANDA_TO_YAHOO.get(m.YAHOO_TO_OANDA["EUR_USD"]) == "EUR_USD"
