"""SHORT EXIT COOLDOWN (WHIPSAW-FIX 2026-12-25) — regression guard.

The user asked to "enable" a SHORT cooling window for every exit. This adds a
broker-side TP/SL trigger to the same REMOVE_COOLDOWN-immune dict the forced
TIME_EXPIRY lock uses, so a protective exit buys the pair a short no-re-entry
window (the cheap guard against 15-minute "close then re-open" churn).

Part 1 — functional: record_cooldown_from_closed_trades arms the short lock on
         an owned TP / SL close, does NOT on OTHER (no closingTransactionIDs or
         bot-initiated), skips stale closes, and is immune to remove_cooldown.
Part 2 — wiring (AST, same style as tests/test_post_exit_lock.py): the bot
         passes the shared lock dict + hours, and the duration defaults > 0.

Run:  python -m pytest tests/test_short_exit_cooldown.py -q
"""

import ast
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from strategy_decision import Direction
from fx_trade_bot_utils_v1 import record_cooldown_from_closed_trades

BASE_DIR = Path(__file__).resolve().parent.parent
BOT = BASE_DIR / "fx_trade_bot_v685.py"
UTILS = BASE_DIR / "fx_trade_bot_utils_v1.py"


class _FakeAPI:
    """Minimal OANDA stub: answers TradesList + TransactionDetails only."""

    def __init__(self, closed_trade, reason):
        self._closed = closed_trade
        self._reason = reason

    def request(self, req):
        name = type(req).__name__
        if name == "TradesList":
            return {"trades": [self._closed] if self._closed else []}
        if name == "TransactionDetails":
            return {"transaction": {"reason": self._reason}}
        raise AssertionError(f"unexpected request {name}")


def _closed(reason_closing_ids, close_ago_hours=0.0, ce=None):
    close_ts = datetime.now(timezone.utc) - timedelta(hours=close_ago_hours)
    return {
        "id": "42",
        "closeTime": close_ts.isoformat(),
        "clientExtensions": ce if ce is not None else {"id": "owner", "tag": "T"},
        "closingTransactionIDs": reason_closing_ids,
    }


def _run(reason, closing_ids=("1",), close_ago_hours=0.0, remove_cooldown=True,
         short_hours=2.0):
    api = _FakeAPI(_closed(list(closing_ids), close_ago_hours), reason)
    legacy, short = {}, {}
    record_cooldown_from_closed_trades(
        api, "acct", ["EUR_JPY"], "owner", "T",
        0.0, remove_cooldown, legacy, Direction,
        short_cooldown_state=short, short_cooldown_hours=short_hours,
    )
    return legacy, short


# ── Part 1 — functional ─────────────────────────────────────────────────────

def test_sl_close_arms_short_cooldown_even_with_remove_cooldown():
    legacy, short = _run("STOP_LOSS_ORDER", remove_cooldown=True)
    assert legacy == {}, "legacy TP-cooldown must stay disabled under REMOVE_COOLDOWN"
    assert "EUR_JPY" in short, "SL close must arm the short cooldown"
    direction, until_ts = short["EUR_JPY"]
    assert direction is Direction.NONE
    assert until_ts > datetime.now(timezone.utc).timestamp()


def test_tp_close_arms_short_cooldown():
    _, short = _run("TAKE_PROFIT_ORDER")
    assert "EUR_JPY" in short


def test_other_close_does_not_arm_short_cooldown():
    """Bot-initiated closes (DIRECTION_FLIP / REBALANCE) arrive as OTHER and must
    stay unlocked so a signal-driven reverse remains atomic."""
    _, short = _run("MARKET_ORDER")
    assert short == {}


def test_stale_close_is_skipped():
    _, short = _run("STOP_LOSS_ORDER", close_ago_hours=5.0, short_hours=2.0)
    assert short == {}, "a close older than the short window must not arm it"


def test_short_cooldown_expiry_anchored_at_close_time():
    _, short = _run("STOP_LOSS_ORDER", close_ago_hours=0.5, short_hours=2.0)
    _, until_ts = short["EUR_JPY"]
    # anchored at close (0.5h ago) + 2h → ~1.5h from now, not a fresh 2h.
    remain_h = (until_ts - datetime.now(timezone.utc).timestamp()) / 3600
    assert 1.0 < remain_h < 1.9


# ── Part 2 — shipped-bot wiring (AST) ───────────────────────────────────────

def test_utils_exposes_short_cooldown_params():
    tree = ast.parse(UTILS.read_text(encoding="utf-8"))
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef)
        and n.name == "record_cooldown_from_closed_trades"
    )
    args = {a.arg for a in fn.args.args} | {a.arg for a in fn.args.kwonlyargs}
    assert "short_cooldown_state" in args
    assert "short_cooldown_hours" in args


def test_bot_wires_short_cooldown_into_record_call():
    tree = ast.parse(BOT.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", "")
        if name != "record_cooldown_from_closed_trades":
            continue
        kws = {k.arg for k in n.keywords}
        assert "short_cooldown_state" in kws and "short_cooldown_hours" in kws, (
            "bot must pass the shared lock dict + hours into the record call"
        )
        return
    raise AssertionError("record_cooldown_from_closed_trades call not found in bot")


def test_short_cooldown_duration_defaults_positive_and_env_overridable():
    src = BOT.read_text(encoding="utf-8")
    m = re.search(
        r'SHORT_EXIT_COOLDOWN_HOURS\s*=\s*float\(\s*os\.environ\.get\(\s*'
        r'["\']SHORT_EXIT_COOLDOWN_HOURS["\']\s*,\s*["\']([\d.]+)["\']',
        src,
    )
    assert m, "SHORT_EXIT_COOLDOWN_HOURS env default not found"
    assert float(m.group(1)) > 0, "default short-cooldown duration must be > 0"
