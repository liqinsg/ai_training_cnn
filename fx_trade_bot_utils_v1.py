# fx_trade_bot_utils_v1.py
import csv
import fcntl
import json
import os
import time
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from enum import Enum
import numpy as np
import pandas as pd
from data_guard import get_safe_series, safe_last, trim_to_closed_candles
# from telegram_message import send_telegram_message
from utils.strategy_helpers import get_live_prices
from utils.logging_utils import get_logger

# OANDA Endpoints — VERIFIED against your installed oandapyV20
from oandapyV20.endpoints.instruments import InstrumentsCandles
from oandapyV20.endpoints.positions import PositionDetails
from oandapyV20.endpoints.orders import OrderCreate
from oandapyV20.endpoints.trades import OpenTrades, TradeCRCDO, TradesList
from oandapyV20.endpoints.pricing import PricingInfo
from oandapyV20.endpoints.transactions import (
    TransactionList,
    TransactionDetails,
    TransactionsSinceID,
)
from oandapyV20.endpoints.accounts import AccountDetails

logger = get_logger("fx_trade_bot_utils")


# ============================================================================
# SCALE-OUT (batch take-profit) — one trade, trimmed in parts
# ============================================================================
# Gated OFF by default. When SCALE_OUT_ENABLED=1, DynamicPositionManager trims
# an open trade in parts along an ENTRY-ANCHORED ladder (entry ± k·tp0·pip for
# k=1,2,3, each 1/3) with REDUCE_ONLY MARKET orders, so the surviving units
# keep their SL/TP. At most one rung fires per evaluation cycle (progression:
# rung k needs rung k-1 already fired), and the position NEVER goes to zero —
# a residual floor of ``min_lot`` units is always kept. This changes the SIZE
# taken off the table, never the R:R itself.
_SCALE_OUT_ENABLED = os.getenv("SCALE_OUT_ENABLED", "0").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
_SCALE_OUT_STATE_DIR = Path(__file__).resolve().parent / "logs"


def _scale_out_state_path(account_id: str) -> Path:
    return _SCALE_OUT_STATE_DIR / f"scale_out_state_{account_id}.json"


def _parse_so_tp0(blob) -> float | None:
    """Extract the frozen ``SO_TP0=<pips>`` value from clientExtensions text.

    The entry TP distance is stamped onto the order (clientExtensions) so the
    ladder stays anchored to entry across process restarts. Returns ``None``
    when the token is absent or not a positive number.
    """
    if not blob:
        return None
    for token in str(blob).replace(",", ";").replace("|", ";").split(";"):
        token = token.strip().upper()
        if not token.startswith("SO_TP0"):
            continue
        _, _, raw = token.partition("=")
        try:
            val = float(raw)
        except (TypeError, ValueError):
            return None
        return val if val > 0 else None
    return None


def _load_scale_out_state(account_id: str) -> dict:
    path = _scale_out_state_path(account_id)
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as e:
        logger.warning(
            f"⚠️ load scale_out state FAILED ({path.name}): {e} — starting fresh"
        )
        return {}


def _save_scale_out_state(account_id: str, state: dict) -> None:
    path = _scale_out_state_path(account_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # F7: the state file is per ACCOUNT, so two cron processes on the same
        # account could clobber each other. Serialise writers with an exclusive
        # flock and publish atomically (tmp + os.replace) so a reader never
        # sees a half-written file.
        with open(path.with_suffix(path.suffix + ".lock"), "w") as _lk:
            fcntl.flock(_lk, fcntl.LOCK_EX)
            try:
                tmp = path.with_suffix(path.suffix + ".tmp")
                with open(tmp, "w") as f:
                    json.dump(state, f, indent=2, sort_keys=True)
                os.replace(tmp, path)
            finally:
                fcntl.flock(_lk, fcntl.LOCK_UN)
    except Exception as e:
        logger.warning(f"⚠️ save scale_out state FAILED ({path.name}): {e}")


# ============================================================================
# OANDA READ RETRY
# ============================================================================
# OANDA intermittently rejects a *burst* of read calls with HTTP 403
# "Insufficient authorization to perform request" (observed cross-account,
# cross-endpoint, in clusters — not a credential problem). Every read caller
# here is fail-open (returns "not owned" / [] / None), so a single transient
# rejection silently drops a gate or ownership check for that whole cycle.
# Retry once with a short backoff and log the HTTP status code so the failure
# mode is visible. WRITE endpoints (OrderCreate / TradeCRCDO) are deliberately
# NOT wrapped — retrying an order would risk a duplicate fill.
def _oanda_request(api, request, label: str = "", attempts: int = 2, base_delay: float = 0.6):
    """``api.request()`` for READ endpoints: one retry + status-code logging."""
    last_exc = None
    for attempt in range(1, attempts + 1):
        try:
            return api.request(request)
        except Exception as e:  # noqa: BLE001 — re-raised below on the final attempt
            last_exc = e
            code = getattr(e, "code", None)
            msg = getattr(e, "msg", None) or str(e)
            if attempt < attempts:
                logger.warning(
                    f"⚠️  OANDA read failed [{label}] attempt {attempt}/{attempts} "
                    f"(status={code}): {str(msg)[:160]} — retrying in {base_delay:.1f}s"
                )
                time.sleep(base_delay)
            else:
                logger.error(
                    f"❌ OANDA read failed [{label}] after {attempts} attempts "
                    f"(status={code}): {str(msg)[:200]}"
                )
    raise last_exc


REASON_TAKE_PROFIT = "TAKE_PROFIT"
REASON_TRAIL_STOP = "TRAIL_STOP"
REASON_TIME_EXPIRY = "TIME_EXPIRY"
REASON_DIRECTION_FLIP = "DIRECTION_FLIP"
REASON_SCORE_DROP = "SCORE_DROP"
REASON_MC_SHIFT = "MC_SHIFT"
REASON_MAX_DRAWDOWN = "MAX_DRAWDOWN"
REASON_REBALANCE = "REBALANCE"
REASON_USER_MANUAL = "USER_MANUAL"
REASON_OTHER = "OTHER"

_VALID_REASON_CODES = {
    REASON_TAKE_PROFIT,
    REASON_TRAIL_STOP,
    REASON_TIME_EXPIRY,
    REASON_DIRECTION_FLIP,
    REASON_SCORE_DROP,
    REASON_MC_SHIFT,
    REASON_MAX_DRAWDOWN,
    REASON_REBALANCE,
    REASON_USER_MANUAL,
    REASON_OTHER,
}


# ============================================================================
# CONSTANTS & HELPERS
# ============================================================================
class PositionStatus(Enum):
    OPEN = "open"
    NONE = "none"
    ERROR = "error"  # Distinguishes failure from truly no position


def price_decimals(pair: str) -> int:
    """Return correct decimal places for OANDA pricing."""
    return 3 if "JPY" in pair.upper() else 5


def pip_size(pair: str) -> float:
    """Return 1 pip value for pair."""
    return 0.01 if "JPY" in pair.upper() else 0.0001


def utcnow_safe() -> datetime:
    """Python 3.12+ aware UTC timestamp — no naive datetime."""
    return datetime.now(timezone.utc)


# ============================================================================
# MARKET STATUS CHECK — FIXED: uses tradeable flag + PER-INSTRUMENT CACHE
# ============================================================================
# MARKET_GATE_ENABLED = os.getenv("MARKET_GATE", "1") == "1"
MARKET_PROBE = os.getenv("MARKET_PROBE", "EUR_USD")
MARKET_TTL_SEC = int(os.getenv("MARKET_TTL_SEC", "30"))
MIN_CONVICTION = float(os.getenv("MIN_CONVICTION", "45.0"))

_market_cache = {
    "ts": 0.0,
    "closed": None,
    "halted_instruments": {},  # per-instrument cache: {name: {ts, closed}}
}


def forex_market_closed(
    api, oanda_account_id: str, oanda_granularity=None, instrument: str | None = None
) -> bool:
    """
    Check if market is CLOSED/HALTED — returns True = SKIP TRADES.
    - Per-instrument caching: AUD_JPY halted ≠ affect USD_CHF
    - Fail-closed: any error → treat as halted (safe)
    - Positive results cached; errors = NO cache → retry next cycle
    """
    target = instrument or MARKET_PROBE
    now = time.time()

    # 1. Per-instrument cache hit
    halted = _market_cache["halted_instruments"]
    if target in halted:
        rec = halted[target]
        if (now - rec["ts"]) < MARKET_TTL_SEC:
            return rec["closed"]

    # 2. Global cache (only when probing default instrument)
    if (
        _market_cache["closed"] is not None
        and (now - _market_cache["ts"]) < MARKET_TTL_SEC
        and instrument is None
    ):
        return _market_cache["closed"]

    # if not MARKET_GATE_ENABLED:
    #     return False  # Gate disabled = always open

    # 3. Fresh check from OANDA
    try:
        resp = _oanda_request(
            api,
            PricingInfo(
                accountID=oanda_account_id,
                params={"instruments": target},
            ),
            label="PricingInfo/market-gate",
        )
        prices = resp.get("prices", [])
        if not prices:
            logger.warning(f"[{target}] No price data → treat as HALTED")
            return True

        tradeable = prices[0].get("tradeable", False)
        is_halted = not tradeable

        # Write cache
        halted[target] = {"ts": now, "closed": is_halted}
        if instrument is None:
            _market_cache.update(ts=now, closed=is_halted)

        return is_halted

    except Exception as e:
        logger.warning(f"[{target}] Market check failed: {repr(e)} → SAFE HALT")
        return True  # No cache on error → retry next cycle


def can_trade(api, oanda_account_id: str, instrument: str) -> bool:
    """Gatekeeper: True = proceed; False = skip open/close/update."""
    return not forex_market_closed(api, oanda_account_id, instrument=instrument)


def mark_instrument_halted(instrument: str, ttl_sec: int = 300):
    """Call when OANDA explicitly returns MARKET_HALTED — cache immediately."""
    _market_cache["halted_instruments"][instrument] = {
        "ts": time.time(),
        "closed": True,
    }
    logger.info(f"🔴 CACHED {instrument} as HALTED for {ttl_sec}s")


def _detect_and_cache_halt(instrument: str, resp: dict):
    """Helper: parse OANDA cancel/reject response → cache if MARKET_HALTED."""
    reason = next(
        (
            str(resp[key])
            for key in ("reason", "rejectReason", "message")
            if key in resp
        ),
        "",
    )
    if "MARKET_HALTED" in reason or "MARKET_HALTED".upper() in reason.upper():
        mark_instrument_halted(instrument)
        return True
    return False


# ============================================================================
# COOLDOWN MANAGEMENT — TIME-BASED (not run-based)
# State format: {pair: {"direction": "LONG"/"SHORT", "until_ts": float}}
# ============================================================================
def load_cooldown(cooldown_file: Path, Direction):
    if cooldown_file.exists():
        try:
            with open(cooldown_file) as f:
                raw = json.load(f)
            now_ts = datetime.now(timezone.utc).timestamp()
            result = {}
            legacy_keys = []
            for k, v in raw.items():
                if isinstance(v, dict) and "until_ts" in v:
                    if v["until_ts"] > now_ts:
                        result[k] = (Direction(v["direction"]), v["until_ts"])
                        if "_" not in k and len(k) == 3 and k.isalpha():
                            legacy_keys.append(k)
                elif isinstance(v, list) and len(v) == 2:
                    if isinstance(v[1], (int, float)) and v[1] > 0:
                        result[k] = (Direction(v[0]), v[1])
                        if "_" not in k and len(k) == 3 and k.isalpha():
                            legacy_keys.append(k)
            if legacy_keys:
                logger.warning(
                    f"⚠️ Legacy bare-currency cooldown keys detected in {cooldown_file.name}: "
                    f"{legacy_keys} — these are CURRENCY-level, not pair-level, and will "
                    f"be cleaned on next save. Recommend migrating to OANDA pair keys "
                    f"(e.g. EUR_USD)."
                )
            logger.info(f"✅ Cooldown loaded: {len(result)} entries from {cooldown_file.name}")
            return result
        except Exception as e:
            logger.warning(
                f"⚠️ load_cooldown FAILED ({cooldown_file.name}): {e} — "
                f"returning empty state. If this recurs, delete the file so "
                f"it rebuilds cleanly, or check Direction enum compatibility."
            )
    else:
        logger.info(f"📭 No cooldown file at {cooldown_file.name} — starting fresh")
    return {}


def save_cooldown(cooldown_file: Path, state: dict):
    serializable = {
        k: {"direction": v[0].value, "until_ts": float(v[1])}
        for k, v in state.items()
    }
    with open(cooldown_file, "w") as f:
        json.dump(serializable, f)


def check_and_record_tp_cooldown(
    api,
    oanda_account_id: str,
    instrument: str,
    tag_filter: str | None,
    cooldown_hours: float,
    cooldown_state: dict,
) -> bool:
    """Check the latest CLOSED trade for *instrument*.  If it was closed by
    TAKE_PROFIT_ORDER, add the instrument to ``cooldown_state`` for
    ``cooldown_hours``.  Returns True if a TP-triggered cooldown was added."""
    if cooldown_hours <= 0:
        return False
    try:
        resp = _oanda_request(
            api,
            TradesList(
                oanda_account_id,
                params={"state": "CLOSED", "count": 10},
            ),
            label="TradesList/tp-cooldown-check",
        )
    except Exception as e:
        logger.warning(f"TradesList failed for TP-cooldown check: {e!s}")
        return False

    closed_trades = resp.get("trades", [])
    if not closed_trades:
        return False

    def _match_tag(t: dict) -> bool:
        if not tag_filter:
            return True
        ce = t.get("clientExtensions", {}) or {}
        cid = ce.get("id", "")
        ctag = ce.get("tag", "")
        return tag_filter in cid or tag_filter in ctag or instrument in cid

    target_trade = None
    for t in closed_trades:
        if t.get("instrument") != instrument:
            continue
        if _match_tag(t):
            target_trade = t
            break

    if target_trade is None:
        return False

    closing_ids = target_trade.get("closingTransactionIDs") or []
    if not closing_ids:
        return False

    try:
        acct = _oanda_request(
            api, AccountDetails(oanda_account_id), label="AccountDetails/tp-cooldown"
        )
        last_tid = int(acct["account"]["lastTransactionID"])
        min_tid = max(0, last_tid - 500)
        tx_resp = _oanda_request(
            api,
            TransactionsSinceID(
                oanda_account_id,
                params={"id": str(min_tid), "count": 500},
            ),
            label="TransactionsSinceID/tp-cooldown",
        )
        tx_map = {tx["id"]: tx for tx in tx_resp.get("transactions", [])}
    except Exception as e:
        logger.warning(f"TransactionsSinceID failed for TP-cooldown: {e!s}")
        return False

    for cid_str in closing_ids:
        tx = tx_map.get(str(cid_str))
        if tx and tx.get("reason") == "TAKE_PROFIT_ORDER":
            until = time.time() + cooldown_hours * 3600
            cooldown_state[instrument] = (Direction.NONE, until)
            logger.info(
                f"❄️  TP-COOLDOWN  {instrument} locked for "
                f"{cooldown_hours:.1f}h (closed by TAKE_PROFIT)"
            )
            return True
    return False


def refresh_tp_cooldown_from_recent_tx(
    api,
    oanda_account_id: str,
    cooldown_hours: float,
    cooldown_state: dict,
    Direction=None,
) -> list[str]:
    """Bulk scan of recent transactions — find any ORDER_FILL whose reason is
    TAKE_PROFIT_ORDER, extract the instrument from that trade, and add it to
    cooldown_state.  Returns list of instrument names newly locked.

    ``Direction`` is the caller-provided enum used to construct the state
    tuples (same shape as ``load_cooldown`` and ``set_cooldown``).  When not
    supplied, string ``"NONE"`` is used — load_cooldown() accepts both.
    """
    if cooldown_hours <= 0:
        return []
    _NONE = Direction.NONE if Direction is not None else "NONE"
    try:
        acct = _oanda_request(
            api, AccountDetails(oanda_account_id), label="AccountDetails/refresh-tp-cooldown"
        )
        last_tid = int(acct["account"]["lastTransactionID"])
        min_tid = max(0, last_tid - 500)
        tx_resp = _oanda_request(
            api,
            TransactionsSinceID(
                oanda_account_id,
                params={"id": str(min_tid), "count": 500},
            ),
            label="TransactionsSinceID/refresh-tp-cooldown",
        )
    except Exception as e:
        logger.warning(f"refresh_tp_cooldown: tx fetch failed: {e!s}")
        return []

    new_locks: list[str] = []
    for tx in tx_resp.get("transactions", []):
        if tx.get("type") != "ORDER_FILL":
            continue
        if tx.get("reason") != "TAKE_PROFIT_ORDER":
            continue
        inst = tx.get("instrument", "")
        trade_id = tx.get("tradeID") or next(
            (c.get("tradeID") for c in tx.get("tradesClosed", []) if c.get("tradeID")),
            "",
        )
        if not inst or not trade_id:
            continue
        # Find the actual instrument — ORDER_FILL on close reason carries the
        # instrument directly, double-check via TradesList if needed.
        # But reason=TAKE_PROFIT_ORDER on ORDER_FILL already gives us the
        # instrument.
        # ── 从 TP close 时刻开始算 cooldown，不是从 refresh 时刻 ──
        from datetime import timezone as _tz
        _tx_time_str = tx.get("time", "")
        try:
            _close_ts = datetime.fromisoformat(
                _tx_time_str.replace("Z", "+00:00")
            ).timestamp() if _tx_time_str else time.time()
        except Exception:
            _close_ts = time.time()
        _until_ts = _close_ts + cooldown_hours * 3600
        _remain = _until_ts - time.time()
        if _remain <= 0:
            continue
        base, _, quote = inst.partition("_")
        if "_" not in inst or not base or not quote:
            continue
        _prev = cooldown_state.get(inst)
        if not (_prev and _prev[1] > _until_ts):
            cooldown_state[inst] = (_NONE, _until_ts)
            if inst not in new_locks:
                new_locks.append(inst)
            logger.info(
                f"❄️  TP-COOLDOWN  {inst} locked for "
                f"{cooldown_hours:.1f}h (trade {trade_id}, "
                f"closes-in {_remain / 3600:.1f}h)"
            )
    return new_locks


# ============================================================================
# POSITION HELPERS — FIXED: returns ERROR sentinel on failure
# ============================================================================
def _get_open_position(api, oanda_account_id, instrument):
    resp = _oanda_request(
        api,
        PositionDetails(accountID=oanda_account_id, instrument=instrument),
        label=f"PositionDetails/{instrument}",
    )
    pos = resp.get("position", {})
    long_units = pos.get("long", {}).get("units", "0")
    short_units = pos.get("short", {}).get("units", "0")
    if long_units != "0":
        return PositionStatus.OPEN, {"units": int(long_units), "side": "long"}
    if short_units != "0":
        return PositionStatus.OPEN, {"units": int(short_units), "side": "short"}
    return PositionStatus.NONE, None


def get_open_position(api, oanda_account_id: str, instrument: str):
    """Returns: (status, data) — status: OPEN/NONE/ERROR"""
    oanda_logger = get_logger("oandapyV20")
    original_level = oanda_logger.getEffectiveLevel()
    oanda_logger.setLevel(logging.CRITICAL + 10)
    try:
        return _get_open_position(api, oanda_account_id, instrument)
    except Exception as e:
        err_text = str(e)
        if "NO_SUCH_POSITION" in err_text or "404" in err_text:
            return PositionStatus.NONE, None
        logger.error(f"⚠️ Position check FAILED {instrument}: {err_text[:120]}")
        return PositionStatus.ERROR, {"error": err_text}
    finally:
        oanda_logger.setLevel(original_level)


def has_open_trade_with_tags(
    api,
    oanda_account_id: str,
    instrument: str,
    required_tags: list[str],
    client_ext_id: str | None = None,
    client_ext_tag: str | None = None,
) -> tuple[bool, dict | None]:
    """
    Check if ANY open trade on `instrument` carries ownership metadata.

    Priority: clientExtensions (trade-level, PERSISTED by OANDA v20) > tags/comment (order-level, NOT persisted).

    OANDA v20 API behavior for MARKET orders:
      - tags / comment → NOT persisted to Trade objects (order-only metadata)
      - clientExtensions → Order-level metadata, NOT on Trade
      - tradeClientExtensions → Persisted as trade.clientExtensions = {id, tag}

    Returns: (found: bool, trade_or_None)
    """
    try:
        resp = _oanda_request(
            api, OpenTrades(accountID=oanda_account_id), label="OpenTrades/ownership"
        )
    except Exception as e:
        logger.error(f"❌ OpenTrades fetch FAILED: {e}")
        return False, None

    for trade in resp.get("trades", []):
        if trade.get("instrument") != instrument:
            continue

        trade_ce = trade.get("clientExtensions") or {}
        trade_ce_id = trade_ce.get("id", "")
        trade_ce_tag = trade_ce.get("tag", "")

        owned = False
        if client_ext_id and trade_ce_id == client_ext_id:
            owned = True
        elif client_ext_tag and trade_ce_tag == client_ext_tag:
            owned = True
        elif required_tags:
            trade_tags = set(trade.get("tags") or [])
            if set(required_tags).issubset(trade_tags):
                owned = True

        if owned:
            direction = "long" if float(trade.get("currentUnits", 0)) > 0 else "short"
            return True, {
                "trade_id": trade.get("id", ""),
                "direction": direction,
                "units": trade.get("currentUnits", "0"),
                "price": trade.get("price", ""),
                "open_time": trade.get("openTime", ""),
                "tags": list(trade.get("tags") or []),
                "client_ext": trade_ce,
                "sl": (
                    float(trade["stopLossOrder"]["price"])
                    if trade.get("stopLossOrder")
                    else None
                ),
                "tp": (
                    float(trade["takeProfitOrder"]["price"])
                    if trade.get("takeProfitOrder")
                    else None
                ),
            }
    return False, None


def list_open_trades(
    api, oanda_account_id: str, instrument: str | None = None
) -> list[dict]:
    """Return all open trades (optionally filtered by instrument) with clientExtensions."""
    try:
        resp = _oanda_request(
            api, OpenTrades(accountID=oanda_account_id), label="OpenTrades/list"
        )
    except Exception as e:
        logger.error(f"❌ OpenTrades fetch FAILED: {e}")
        return []
    return [
        {
            "trade_id": trade.get("id", ""),
            "instrument": trade.get("instrument", ""),
            "units": trade.get("currentUnits", "0"),
            "price": trade.get("price", ""),
            "tags": trade.get("tags") or [],
            "client_ext": trade.get("clientExtensions") or {},
            "client_ext_id": (trade.get("clientExtensions") or {}).get("id", ""),
            "client_ext_tag": (trade.get("clientExtensions") or {}).get("tag", ""),
        }
        for trade in resp.get("trades", [])
            if not instrument or trade.get("instrument") == instrument
    ]


def close_position(
    api,
    oanda_account_id: str,
    instrument: str,
    telegram_send=None,
    dry_run: bool = False,
    reason_code: str | None = None,
    detail_msg: str = "",
    json_log=None,
):
    reason_code = reason_code if reason_code in _VALID_REASON_CODES else REASON_OTHER
    reason_header = f"📤 {reason_code}"
    reason_body = f" | {detail_msg}" if detail_msg else ""

    if not can_trade(api, oanda_account_id, instrument):
        logger.info(f"⏭️ [SKIP CLOSE] {instrument}: MARKET_HALTED / not tradeable")
        return True

    try:
        status, pos = get_open_position(api, oanda_account_id, instrument)
        if status != PositionStatus.OPEN:
            logger.info(f"No open position to close: {instrument}")
            return True
        units = pos["units"]
        close_units = -units
        if dry_run:
            logger.info(
                f"🧪 DRY_RUN CLOSE {instrument}: {units} units @ would close "
                f"(dry_run=True, no OANDA OrderCreate write call issued)"
            )
            logger.info(f"📤 CLOSE {instrument} → {reason_code}{reason_body}")
            if telegram_send:
                telegram_send(
                    f"📤 CLOSED: {instrument}\n└─ Reason: {reason_code}"
                    + (f" — {detail_msg}" if detail_msg else "")
                    + "\n🧪 DRY-RUN (no real order)"
                )
            return True
        resp = api.request(
            OrderCreate(
                accountID=oanda_account_id,
                data={
                    "order": {
                        "type": "MARKET",
                        "instrument": instrument,
                        "units": str(close_units),
                        "positionFill": "REDUCE_ONLY",
                    }
                },
            )
        )
        if "orderCancelTransaction" in resp:
            cancel_reason = resp["orderCancelTransaction"].get("reason", "UNKNOWN")
            logger.error(f"❌ Close CANCELLED {instrument}: {cancel_reason}")
            _detect_and_cache_halt(instrument, {"reason": cancel_reason})
            return False
        if "orderFillTransaction" in resp:
            fill_price = resp["orderFillTransaction"].get("price", "?")
            trades_closed = resp["orderFillTransaction"].get("tradesClosed", [])
            total_pnl = 0.0
            trade_ids = []
            for tc in trades_closed:
                trade_ids.append(tc.get("tradeID", ""))
                try:
                    total_pnl += float(tc.get("realizedPL", 0))
                except (ValueError, TypeError):
                    pass
            logger.info(f"✅ Closed {instrument} @ {fill_price}")
            logger.info(f"📤 CLOSE {instrument} → {reason_code}{reason_body}")
            if json_log is not None:
                yahoo_pair = instrument.replace("_", "") + "=X"
                json_log.bot_close(
                    pair=yahoo_pair,
                    reason=reason_code,
                    units=units,
                    exit_price=float(fill_price),
                    pnl=total_pnl,
                    trade_id=",".join(trade_ids) if trade_ids else instrument,
                    detail_msg=detail_msg,
                )
            if telegram_send:
                telegram_send(
                    f"📤 CLOSED: {instrument}\n└─ Reason: {reason_code}"
                    + (f" — {detail_msg}" if detail_msg else "")
                    + f"\n💵 Fill @ {fill_price}"
                )
            return True
        else:
            logger.warning(f"⚠️ Close response unexpected keys: {list(resp.keys())}")
            return False
    except Exception as e:
        logger.error(f"❌ Close FAILED {instrument}: {e}")
        return False


# ============================================================================
# ACCOUNT EQUITY — FIXED: no silent fallback
# ============================================================================
def get_account_equity(api, oanda_account_id: str) -> float | None:
    """Returns equity or None on failure — NO silent fallback."""
    try:
        from oandapyV20.endpoints.accounts import AccountDetails

        resp = _oanda_request(
            api, AccountDetails(accountID=oanda_account_id), label="AccountDetails/equity"
        )
        return float(resp["account"]["balance"])
    except Exception as e:
        logger.error(
            f"❌ Failed to fetch account equity: {e} — sizing SKIPPED this cycle"
        )
        return None


# ============================================================================
# TRADE ID RESOLVER — NEW: finds THIS order's trade, not any existing one
# ============================================================================
def _resolve_trade_id_from_order(
    api,
    oanda_account_id: str,
    instrument: str,
    order_tx_id: str,
    timeout_s: float = 10.0,
    interval_s: float = 0.5,
) -> dict:
    import time

    start = utcnow_safe()
    since_id = str(int(order_tx_id) - 1) if order_tx_id.isdigit() else order_tx_id
    while (utcnow_safe() - start).total_seconds() < timeout_s:
        try:
            resp = api.request(
                TransactionsSinceID(accountID=oanda_account_id, params={"id": since_id})
            )
        except TypeError as te:
            logger.error(f"TransactionsSinceID signature error: {te}")
            return {"status": "ERROR", "trade_id": "", "reason": f"API_SIG: {te}"}
        except Exception as e:
            logger.debug(f"Trade poll retry after error: {type(e).__name__}: {e}")
            time.sleep(interval_s)
            continue
        for tx in reversed(resp.get("transactions", [])):
            t_type = tx.get("type", "")
            order_id_match = str(tx.get("orderID", "")) == str(order_tx_id)
            if t_type == "ORDER_CANCEL" and order_id_match:
                _detect_and_cache_halt(instrument, tx)
                return {
                    "status": "CANCELLED",
                    "trade_id": "",
                    "reason": tx.get("reason", "UNKNOWN"),
                }
            if t_type == "ORDER_REJECT" and order_id_match:
                _detect_and_cache_halt(instrument, tx)
                return {
                    "status": "REJECTED",
                    "trade_id": "",
                    "reason": tx.get("rejectReason", "UNKNOWN"),
                }
            if t_type == "ORDER_FILL" and order_id_match:
                trade_opened = tx.get("tradeOpened", {})
                if trade_opened:
                    return {
                        "status": "OK",
                        "trade_id": str(trade_opened.get("tradeID", "")),
                    }
                else:
                    return {"status": "REDUCED", "trade_id": ""}
        time.sleep(interval_s)
    return {"status": "TIMEDOUT", "trade_id": ""}


# ============================================================================
# CORE ORDER FUNCTION — FIXED: STRICT_FILL, dry_run, MARKET_HALTED SKIP
# ============================================================================
def open_oanda_order_simple(
    api,
    oanda_account_id: str,
    instrument: str,
    direction: str,
    units: int,
    sl_price: float | None,
    tp_price: float | None,
    dry_run: bool = False,
    max_sl_pips: int | None = None,
    tags: list[str] | None = None,
    comment: str | None = None,
    client_ext: dict | None = None,
) -> dict:
    """Submit order — SKIP immediately if market halted."""
    # ── NEW: SKIP if halted BEFORE any API call ──
    if not can_trade(api, oanda_account_id, instrument):
        logger.info(f"⏭️ [SKIP OPEN] {instrument}: MARKET_HALTED / not tradeable")
        return {
            "status": "SKIPPED",
            "trade_id": "",
            "reason": "MARKET_HALTED",
            "skipped": True,
        }

    dec = price_decimals(instrument)
    pip = pip_size(instrument)
    is_jpy = "JPY" in instrument.upper()

    # Pre-flight price check
    entry_check_price = None
    try:
        pr = _oanda_request(
            api,
            PricingInfo(accountID=oanda_account_id, params={"instruments": instrument}),
            label=f"PricingInfo/preflight/{instrument}",
        )["prices"][0]
        entry_check_price = float(
            pr["closeoutAsk"] if direction == "BUY" else pr["closeoutBid"]
        )
    except KeyError as ke:
        logger.warning(f"Price check key missing ({ke}) — validation skipped")
    except Exception as e:
        logger.warning(f"Price check skipped: {e} — validation may be incomplete")

    # SL guard
    if max_sl_pips is not None and sl_price and entry_check_price:
        dist = abs(entry_check_price - sl_price) / pip
        if dist > max_sl_pips:
            return {
                "status": "ERROR",
                "reason": "SL_TOO_WIDE",
                "message": f"SL {dist:.1f} pips > limit {max_sl_pips}",
            }
        if direction == "BUY" and sl_price >= entry_check_price:
            return {
                "status": "ERROR",
                "reason": "SL_INVALID",
                "message": "SL >= entry for BUY",
            }
        if direction == "SELL" and sl_price <= entry_check_price:
            return {
                "status": "ERROR",
                "reason": "SL_INVALID",
                "message": "SL <= entry for SELL",
            }

    if dry_run:
        logger.info(
            f"🧪 DRY_RUN — validated {direction} {units} {instrument} "
            f"SL={sl_price} TP={tp_price}"
        )
        return {"status": "DRY_RUN", "trade_id": "", "dry_run": True}

    # Build payload
    order_payload = {
        "order": {
            "type": "MARKET",
            "instrument": instrument,
            "units": str(units if direction == "BUY" else -units),
            "positionFill": "DEFAULT",
        }
    }
    # OANDA v20 API: tags/comment are NOT persisted to Trade objects for MARKET orders.
    # tradeClientExtensions is the ONLY ownership metadata that persists as trade.clientExtensions.
    if client_ext:
        order_payload["order"]["tradeClientExtensions"] = client_ext
        order_payload["order"]["clientExtensions"] = client_ext
    elif tags or comment:
        ext_id = comment or "_".join(tags) if tags else ""
        ext_tag = tags[-1] if tags else ""
        order_payload["order"]["tradeClientExtensions"] = {
            "id": ext_id,
            "tag": ext_tag,
        }
        order_payload["order"]["clientExtensions"] = {
            "id": ext_id,
            "tag": ext_tag,
        }
    if sl_price:
        order_payload["order"]["stopLossOnFill"] = {
            "price": str(round(float(sl_price), dec)),
            "timeInForce": "GTC",
        }
    if tp_price:
        order_payload["order"]["takeProfitOnFill"] = {
            "price": str(round(float(tp_price), dec)),
            "timeInForce": "GTC",
        }

    # Submit
    try:
        resp = api.request(OrderCreate(accountID=oanda_account_id, data=order_payload))

        # REJECT/CANCEL — detect and cache MARKET_HALTED
        if "orderRejectTransaction" in resp:
            rej = resp["orderRejectTransaction"]
            reason = rej.get("rejectReason", rej.get("reason", "UNKNOWN"))
            logger.error(f"❌ Order REJECTED {instrument}: {reason}")
            _detect_and_cache_halt(instrument, rej)
            return {
                "status": "REJECTED",
                "trade_id": "",
                "message": f"Order rejected: {reason}",
                "reason": reason,
                "response": resp,
            }
        if "orderCancelTransaction" in resp:
            can = resp["orderCancelTransaction"]
            reason = can.get("reason", "UNKNOWN")
            logger.error(f"❌ Order CANCELLED {instrument}: {reason}")
            _detect_and_cache_halt(instrument, can)
            return {
                "status": "CANCELLED",
                "trade_id": "",
                "message": f"Order cancelled: {reason}",
                "reason": reason,
                "response": resp,
            }

        logger.info(f"✅ OANDA order request submitted for {instrument}")

        # Resolve trade ID
        trade_id = ""
        entry_price = entry_check_price
        deferred_polled = None

        if "orderFillTransaction" in resp:
            tx = resp["orderFillTransaction"]
            entry_price = float(tx.get("price", entry_check_price))
            trade_opened = tx.get("tradeOpened", {})
            if trade_opened:
                trade_id = str(trade_opened.get("tradeID", ""))
                logger.info(
                    f"📦 Trade filled immediately: TradeID={trade_id} @ {entry_price}"
                )
            else:
                logger.info(f"📦 Fill reduced/closed existing position @ {entry_price}")
        elif "orderCreateTransaction" in resp:
            order_tx_id = str(resp["orderCreateTransaction"].get("id", ""))
            logger.info(
                f"⏳ Order created — resolving trade ID from chain: {order_tx_id}"
            )
            deferred_polled = _resolve_trade_id_from_order(
                api, oanda_account_id, instrument, order_tx_id
            )
            polled_status = deferred_polled.get("status", "TIMEDOUT")
            trade_id = deferred_polled.get("trade_id", "")

            if polled_status == "CANCELLED":
                logger.error(
                    f"❌ Order CANCELLED {instrument}: "
                    f"{deferred_polled.get('reason', 'UNKNOWN')}"
                )
                return {
                    "status": "CANCELLED",
                    "trade_id": "",
                    "reason": deferred_polled.get("reason", "UNKNOWN"),
                    "message": "Order cancelled by OANDA",
                    "response": resp,
                }
            if polled_status == "REJECTED":
                logger.error(
                    f"❌ Order REJECTED {instrument}: "
                    f"{deferred_polled.get('reason', 'UNKNOWN')}"
                )
                return {
                    "status": "REJECTED",
                    "trade_id": "",
                    "reason": deferred_polled.get("reason", "UNKNOWN"),
                    "message": "Order rejected",
                    "response": resp,
                }
            if polled_status == "REDUCED":
                logger.info(
                    f"📦 Order filled — reduced existing position (no new trade)"
                )
                return {
                    "status": "REDUCED",
                    "trade_id": "",
                    "message": "Fill reduced/closed existing position",
                    "response": resp,
                }
            if polled_status == "TIMEDOUT":
                logger.warning(
                    f"⚠️ Trade ID not confirmed after timeout — {instrument} state UNKNOWN"
                )
                return {
                    "status": "TIMEDOUT",
                    "trade_id": "",
                    "message": "Order accepted but fill not confirmed",
                    "response": resp,
                }
            if polled_status == "ERROR":
                logger.error(
                    f"❌ Resolver error {instrument}: "
                    f"{deferred_polled.get('reason', 'UNKNOWN')}"
                )
                return {
                    "status": "ERROR",
                    "trade_id": "",
                    "message": deferred_polled.get("reason", "RESOLVER_ERROR"),
                    "response": resp,
                }

        if not trade_id and deferred_polled is None:
            logger.warning(
                f"⚠️ No new trade opened (immediate fill reduced existing pos) — {instrument}"
            )
            return {
                "status": "REDUCED",
                "trade_id": "",
                "message": "No new trade — fill may have reduced an existing position",
                "response": resp,
            }

        logger.info(f"📌 Final TradeID={trade_id} confirmed for {instrument}")
        if sl_price:
            logger.info(f"   ✅ SL attached @ {sl_price}")
        if tp_price:
            logger.info(f"   ✅ TP attached @ {tp_price}")
        return {
            "status": "OK",
            "trade_id": trade_id,
            "entry_price": entry_price,
            "response": resp,
        }

    except Exception as e:
        logger.error(f"❌ FAILED {instrument}: {type(e).__name__}: {e}")
        return {
            "status": "ERROR",
            "trade_id": "",
            "message": f"{type(e).__name__}: {e}",
        }


# ============================================================================
# DYNAMIC TP UPDATE — WITH MARKET HALTED SKIP
# ============================================================================
def update_order_tp(
    api,
    account_id,
    trade_id,
    instrument,
    new_tp_price,
    send_telegram=None,
    dry_run: bool = False,
    old_tp_price=None,
    update_reason: str = "DYNAMIC_TP",
    json_log=None,
):
    """Update TP — SKIP if market halted."""
    if not can_trade(api, account_id, instrument):
        logger.info(f"⏭️ [SKIP TP-UPDATE] {instrument}: MARKET_HALTED")
        return {"ok": False, "status": "SKIPPED", "reason": "MARKET_HALTED"}

    dec = price_decimals(instrument)
    new_tp_str = f"{float(new_tp_price):.{dec}f}"
    old_tp_str = (
        f"{float(old_tp_price):.{dec}f}" if old_tp_price is not None else "None"
    )
    data = {"takeProfit": {"price": new_tp_str, "timeInForce": "GTC"}}

    if dry_run:
        logger.info(
            f"🧪 DRY_RUN TP UPDATE {instrument}: would set takeProfit → {new_tp_str} "
            f"(no TradeCRCDO write sent)"
        )
        logger.info(
            f"🔄 UPDATE {instrument} → TP_REVISED: {old_tp_str} → {new_tp_str} | {update_reason}"
        )
        if send_telegram:
            send_telegram(
                f"🔄 UPDATE TP: {instrument}\n"
                f"└─ {old_tp_str} → {new_tp_str} | {update_reason}\n"
                f"🧪 DRY-RUN (no real order)"
            )
        return {"ok": True, "status": "DRY_RUN", "new_tp": new_tp_price, "txid": ""}

    try:
        resp = api.request(
            TradeCRCDO(accountID=account_id, tradeID=trade_id, data=data)
        )
        if "takeProfitOrderTransaction" in resp:
            txid = resp["takeProfitOrderTransaction"]["id"]
            logger.info(
                f"🔄 UPDATE {instrument} → TP_REVISED: {old_tp_str} → {new_tp_str} | {update_reason}"
            )
            if send_telegram:
                send_telegram(
                    f"🔄 UPDATE TP: {instrument}\n"
                    f"└─ {old_tp_str} → {new_tp_str} | {update_reason}"
                )
            return {
                "ok": True,
                "status": "UPDATED",
                "new_tp": new_tp_price,
                "txid": txid,
            }
        return {"ok": False, "status": "UNEXPECTED", "response": resp}
    except Exception as e:
        err = f"❌ TP UPDATE FAILED {instrument}: {e}"
        logger.error(err)
        if send_telegram:
            send_telegram(err)
        return {"ok": False, "status": "ERROR", "error": str(e)}


def update_order_sl(
    api,
    account_id,
    trade_id,
    instrument,
    new_sl_price,
    send_telegram=None,
    dry_run: bool = False,
    old_sl_price=None,
    update_reason: str = "SL_REVISE",
    json_log=None,
):
    """Update SL — SKIP if market halted."""
    if not can_trade(api, account_id, instrument):
        logger.info(f"⏭️ [SKIP SL-UPDATE] {instrument}: MARKET_HALTED")
        return {"ok": False, "status": "SKIPPED", "reason": "MARKET_HALTED"}

    dec = price_decimals(instrument)
    new_sl_str = f"{float(new_sl_price):.{dec}f}"
    old_sl_str = (
        f"{float(old_sl_price):.{dec}f}" if old_sl_price is not None else "None"
    )
    data = {"stopLoss": {"price": new_sl_str, "timeInForce": "GTC"}}

    if dry_run:
        logger.info(
            f"🧪 DRY_RUN SL UPDATE {instrument}: would set stopLoss → {new_sl_str} "
            f"(no TradeCRCDO write sent)"
        )
        logger.info(
            f"🔄 UPDATE {instrument} → SL_REVISED: {old_sl_str} → {new_sl_str} | {update_reason}"
        )
        return {"ok": True, "status": "DRY_RUN", "new_sl": new_sl_price, "txid": ""}

    try:
        resp = api.request(
            TradeCRCDO(accountID=account_id, tradeID=trade_id, data=data)
        )
        if "stopLossOrderTransaction" in resp:
            txid = resp["stopLossOrderTransaction"]["id"]
            logger.info(
                f"🔄 UPDATE {instrument} → SL_REVISED: {old_sl_str} → {new_sl_str} | {update_reason}"
            )
            if send_telegram:
                send_telegram(
                    f"🔄 UPDATE SL: {instrument}\n"
                    f"└─ {old_sl_str} → {new_sl_str} | {update_reason}"
                )
            return {
                "ok": True,
                "status": "UPDATED",
                "new_sl": new_sl_price,
                "txid": txid,
            }
        return {"ok": False, "status": "UNEXPECTED", "response": resp}
    except Exception as e:
        err = f"❌ SL UPDATE FAILED {instrument}: {e}"
        logger.error(err)
        if send_telegram:
            send_telegram(err)
        return {"ok": False, "status": "ERROR", "error": str(e)}


# ============================================================================
# TP AUTO-ATTACH
# ============================================================================
def attach_tp_to_open_positions(
    api,
    oanda_account_id: str,
    instrument: str | None = None,
    atr_dist_pips: float = 30.0,
    force: bool = False,
) -> int:
    """Attach TP to trades missing one — runs only when explicitly called."""
    resp = _oanda_request(
        api, OpenTrades(accountID=oanda_account_id), label="OpenTrades/tp-attach"
    )
    trades = resp.get("trades", [])
    if instrument:
        trades = [t for t in trades if t["instrument"] == instrument]
    if not trades:
        logger.info("📋 No open trades to process")
        return 0
    attached = 0
    for trade in trades:
        tid = trade["id"]
        inst = trade["instrument"]
        units = float(trade["currentUnits"])
        entry = float(trade["price"])
        existing_tp = trade.get("takeProfitOrder", {}).get("price")
        if existing_tp and not force:
            logger.debug(f"   ✅ {inst} #{tid}: TP exists @ {existing_tp} — skipped")
            continue
        pip = 0.01 if "JPY" in inst else 0.0001
        dec = 3 if "JPY" in inst else 5
        is_long = units > 0
        if is_long:
            tp_price = round(entry + (atr_dist_pips * pip), dec)
        else:
            tp_price = round(entry - (atr_dist_pips * pip), dec)
        logger.info(f"🔧 Attach TP {inst} #{tid}: entry={entry} → TP={tp_price}")
        try:
            api.request(
                TradeCRCDO(
                    accountID=oanda_account_id,
                    tradeID=tid,
                    data={"takeProfit": {"price": f"{tp_price}", "timeInForce": "GTC"}},
                )
            )
            attached += 1
        except Exception as e:
            logger.warning(f"   ❌ Failed {inst} #{tid}: {e}")
    logger.info(f"📋 TP attach complete: {attached} updated")
    return attached


# ============================================================================
# DYNAMIC POSITION MANAGER
# ============================================================================
class DynamicPositionManager:
    def __init__(
        self,
        api,
        account_id: str,
        timeframe: str,
        be_trigger_atr_mult: float = 1.5,
        trail_trigger_atr_mult: float = 2.5,
        trail_atr_mult: float = 1.5,
        max_hold_bars: int = 12,
        dynamic_tp: bool = False,
        tp_raise_thresh_pips: int = 15,
        telegram_send=None,
        dry_run: bool = False,
        json_log=None,
        enabled: bool = False,
        scale_out_min_lot: int = 1,
    ):
        self.api = api
        self.account_id = account_id
        self.timeframe = timeframe
        self.be_trigger = be_trigger_atr_mult
        self.trail_trigger = trail_trigger_atr_mult
        self.trail_mult = trail_atr_mult
        self.max_hold = max_hold_bars
        self.dynamic_tp = dynamic_tp
        self.tp_thresh_pips = tp_raise_thresh_pips
        self.telegram = telegram_send
        self.dry_run = dry_run
        self.json_log = json_log
        self.enabled = enabled
        # Residual floor for scale-out trims (never zero out a position). The
        # Bot passes its MIN_LOT (LIVE=1 / DEMO=1000); default keeps 1 unit.
        self.scale_out_min_lot = max(0, int(scale_out_min_lot or 0))

    def _get_open_trades(self, instrument: str):
        """Open trades for ``instrument`` on the manager's account.

        Returns ``None`` (not ``[]``) when the broker read fails, so callers can
        tell "no open trade" apart from "could not read" and avoid pruning
        ladder state for a trade that may still exist.
        """
        try:
            resp = _oanda_request(
                self.api,
                OpenTrades(accountID=self.account_id),
                label=f"OpenTrades/dyn-mgr/{instrument}",
            )
            return [
                t for t in resp.get("trades", []) if t.get("instrument") == instrument
            ]
        except Exception as e:
            logger.error(f"  ❌ Failed to fetch trades {instrument}: {e}")
            return None

    def _current_price(self, instrument: str, side: str) -> float | None:
        try:
            prices = get_live_prices(instrument)
            if prices and "bid" in prices and "ask" in prices:
                return prices["bid"] if side == "long" else prices["ask"]
            return None
        except Exception as e:
            logger.warning(f"  ⚠️ Price fetch failed {instrument}: {e}")
            return None

    def _update_trade_sl(
        self,
        trade_id: str,
        new_sl: float,
        decimals: int,
        old_sl: float | None = None,
        pair: str = "",
        sl_action: str = "TRAIL_SL",
    ) -> bool:
        old_sl_str = f"{old_sl:.{decimals}f}" if old_sl is not None else "None"
        new_sl_str = f"{new_sl:.{decimals}f}"
        yahoo_pair = pair.replace("_", "") + "=X"
        if self.dry_run:
            logger.info(
                f"   🧪 DRY_RUN SL #{trade_id}: would set stopLoss → {new_sl_str} "
                f"(no TradeCRCDO write sent)"
            )
            logger.info(f"🔄 UPDATE {pair} → {sl_action}: {old_sl_str} → {new_sl_str}")
            if self.telegram:
                self.telegram(
                    f"🔄 UPDATE SL: {pair} #{trade_id}\n"
                    f"└─ {old_sl_str} → {new_sl_str} | {sl_action}\n"
                    f"🧪 DRY-RUN (no real order)"
                )
            if self.json_log is not None:
                self.json_log.bot_update_sl(
                    pair=yahoo_pair,
                    trade_id=trade_id,
                    old_sl=old_sl if old_sl is not None else 0.0,
                    new_sl=new_sl,
                    update_type=sl_action,
                    dry_run=True,
                )
            return True
        try:
            self.api.request(
                TradeCRCDO(
                    accountID=self.account_id,
                    tradeID=trade_id,
                    data={
                        "stopLoss": {
                            "price": f"{new_sl_str}",
                            "timeInForce": "GTC",
                        }
                    },
                )
            )
            logger.info(f"🔄 UPDATE {pair} → {sl_action}: {old_sl_str} → {new_sl_str}")
            if self.telegram:
                self.telegram(
                    f"🔄 UPDATE SL: {pair} #{trade_id}\n"
                    f"└─ {old_sl_str} → {new_sl_str} | {sl_action}"
                )
            if self.json_log is not None:
                self.json_log.bot_update_sl(
                    pair=yahoo_pair,
                    trade_id=trade_id,
                    old_sl=old_sl if old_sl is not None else 0.0,
                    new_sl=new_sl,
                    update_type=sl_action,
                )
            return True
        except Exception as e:
            logger.error(f"   ❌ SL update failed: {e}")
            return False

    def update_all(self, pair_data: dict, close_position_fn=None):
        BAR_HOURS = {"15m": 0.25, "1H": 1, "H4": 4, "D": 24}
        bar_hours = BAR_HOURS.get(self.timeframe, 4)

        # ── Scale-out setup (OFF unless SCALE_OUT_ENABLED=1) ──
        # The ladder is now built from the trade's frozen entry-anchored tp0
        # (clientExtensions / local state), not from MC quantile snapshots.
        reduce_position_fn = None
        scale_out_targets_fn = None
        if _SCALE_OUT_ENABLED:
            try:
                from utils.trading_core import (
                    reduce_position as reduce_position_fn,
                    scale_out_targets as scale_out_targets_fn,
                )
            except Exception as e:
                logger.warning(f"⚠️ scale-out import failed, disabled this run: {e}")
                reduce_position_fn = scale_out_targets_fn = None
        _scale_out_on = reduce_position_fn is not None and scale_out_targets_fn is not None
        scale_out_state = _load_scale_out_state(self.account_id) if _scale_out_on else {}
        scale_out_seen: set[str] = set()
        scale_out_scanned_ok: set[str] = set()
        scale_out_dirty = False

        for pair, info in pair_data.items():
            instrument = info["oanda"]
            df = info.get("df")
            atr_series = get_safe_series(
                df, "atr", min_bars=2, context=f"ExitManager {pair}"
            )
            if atr_series is None:
                continue
            atr_val = safe_last(atr_series, context=f"ExitManager {pair}")
            if atr_val is None or np.isnan(atr_val) or atr_val <= 0:
                continue
            decimals = price_decimals(pair)
            pip = 0.01 if "JPY" in pair.upper() else 0.0001
            trades = self._get_open_trades(instrument)
            if trades is None:
                # Transient read failure: we cannot confirm any trade is gone,
                # so this instrument's ladder state is left untouched.
                continue
            if _scale_out_on:
                scale_out_scanned_ok.add(instrument)
            if not trades:
                continue
            for trade in trades:
                tid = trade["id"]
                # A trade that is still present is "seen" even if a later check
                # (e.g. price fetch) skips it, so its ladder state is never
                # pruned while the trade lives.
                if _scale_out_on:
                    scale_out_seen.add(f"{instrument}|{tid}")
                units = int(trade["currentUnits"])
                side = "long" if units > 0 else "short"
                entry = float(trade["price"])
                current_sl = (
                    float(trade["stopLossOrder"]["price"])
                    if trade.get("stopLossOrder")
                    else None
                )
                current_tp = (
                    float(trade["takeProfitOrder"]["price"])
                    if trade.get("takeProfitOrder")
                    else None
                )
                current_price = self._current_price(instrument, side)
                if current_price is None:
                    continue
                profit_pips = (
                    (current_price - entry) / pip
                    if side == "long"
                    else (entry - current_price) / pip
                )
                open_time = datetime.fromisoformat(
                    trade["openTime"].replace("Z", "+00:00")
                )
                bars_held = (
                    (utcnow_safe() - open_time).total_seconds() / 3600 / bar_hours
                )
                # max_hold <= 0 disables the unconditional time-based forced
                # exit entirely (Owner 2026-12-28): slot release is delegated
                # to the signal-driven ROTATION path instead.
                if self.max_hold > 0 and bars_held >= self.max_hold:
                    detail = f"held {bars_held:.1f} bars >= max_hold={self.max_hold}"
                    logger.info(f"⏰ TIME EXIT {pair} #{tid}: {detail}")
                    logger.info(
                        f"🚪 EXIT_DECISION: CLOSE_FULL pair={pair} oanda={instrument} "
                        f"side={side} profit={profit_pips:.1f}p reason=TIME_EXPIRY"
                    )
                    if close_position_fn:
                        try:
                            close_position_fn(
                                instrument,
                                reason_code=REASON_TIME_EXPIRY,
                                detail_msg=detail,
                            )
                        except TypeError:
                            close_position_fn(instrument)
                    continue

                # ── Scale-out: bank parts on the entry-anchored TP ladder ──
                # tp0 (the entry TP distance, pips) is frozen the first time
                # the trade is seen — from the order's SO_TP0 stamp, else from
                # the live TP order — and persisted in state so it survives a
                # restart. At most ONE rung fires per cycle (D3); rung k>1 needs
                # rung k-1 already fired; the position never drops below the
                # min-lot floor (D5).
                if _scale_out_on and not self.dry_run:
                    _key = f"{instrument}|{tid}"
                    _entry = scale_out_state.get(_key)
                    if _entry is None:
                        _ce = trade.get("clientExtensions") or {}
                        _tp0 = _parse_so_tp0(_ce.get("comment")) or _parse_so_tp0(
                            _ce.get("tag")
                        )
                        if _tp0 is None and current_tp is not None:
                            _tp0 = abs(float(current_tp) - entry) / pip
                        if _tp0 and _tp0 > 0:
                            _entry = {
                                "orig": abs(units),
                                "side": side,
                                "tp0_pips": float(_tp0),
                                "entry": float(entry),
                                "fired": [],
                                "floor": int(self.scale_out_min_lot),
                            }
                            scale_out_state[_key] = _entry
                            scale_out_dirty = True
                            logger.info(
                                f"🪜 SCALE-OUT {pair} #{tid}: ladder armed "
                                f"entry={entry:.{decimals}f} tp0={_tp0:.0f}p "
                                f"floor={self.scale_out_min_lot}u"
                            )
                    if _entry:
                        scale_out_seen.add(_key)
                        _so_entry = float(_entry.get("entry") or entry)
                        _tp0_pips = float(_entry.get("tp0_pips") or 0)
                        _ladder = scale_out_targets_fn(
                            _so_entry, _tp0_pips, side, pip
                        )
                        _fired = set(_entry.get("fired") or [])
                        _held = abs(units)
                        _floor = max(0, int(_entry.get("floor") or self.scale_out_min_lot))
                        _orig = int(_entry.get("orig") or _held)
                        for _idx, (_target, _frac) in enumerate(_ladder):
                            if _idx in _fired:
                                continue
                            # Progression guard: rung k>1 requires rung k-1 fired.
                            if _idx > 0 and (_idx - 1) not in _fired:
                                break
                            _crossed = (
                                current_price >= _target
                                if side == "long"
                                else current_price <= _target
                            )
                            # Ladder is monotonic, so nothing higher is crossed
                            # before this rung — stop on the first miss.
                            if not _crossed:
                                break
                            _want = int(round(_orig * _frac))
                            _room = _held - _floor
                            _want = max(0, min(_want, _room))
                            if _want <= 0:
                                logger.info(
                                    f"🪜 SCALE-OUT {pair} #{tid}: at floor "
                                    f"(held={_held}u ≤ floor={_floor}u) — band{_idx} skipped"
                                )
                                break
                            logger.info(
                                f"🪜 SCALE-OUT {pair} #{tid}: price={current_price:.{decimals}f} "
                                f"crosses band{_idx}={_target:.{decimals}f} → reduce "
                                f"{_frac * 100:.0f}% ({_want}u of {_held}u left) "
                                f"src=tp0={_tp0_pips:.0f}p"
                            )
                            if reduce_position_fn(
                                instrument,
                                units=_want,
                                min_lot=_floor,
                                api=self.api,
                                account_id=self.account_id,
                            ):
                                _fired.add(_idx)
                                _entry["fired"] = sorted(_fired)
                                scale_out_dirty = True
                            break  # at most one rung per cycle (D3)

                tp_updated_this_cycle = False
                sl_updated_this_cycle = False

                if self.dynamic_tp:
                    atr_mult_tp = 3.0
                    if side == "long":
                        new_tp = current_price + (atr_mult_tp * atr_val)
                        if current_tp is None or new_tp > current_tp + (
                            self.tp_thresh_pips * pip
                        ):
                            old_tp_str = (
                                f"{current_tp:.{decimals}f}"
                                if current_tp is not None
                                else "None"
                            )
                            logger.info(
                                f"🚪 EXIT_DECISION: UPDATE_TP pair={pair} oanda={instrument} "
                                f"old={old_tp_str} new={new_tp:.{decimals}f} "
                                f"reason=DYNAMIC_TP_LONG"
                            )
                            update_order_tp(
                                self.api,
                                self.account_id,
                                tid,
                                instrument,
                                new_tp,
                                send_telegram=self.telegram,
                                dry_run=self.dry_run,
                                old_tp_price=current_tp,
                                update_reason=f"DYNAMIC_TP LONG (profit={profit_pips:.1f}p)",
                                json_log=self.json_log,
                            )
                            tp_updated_this_cycle = True
                    else:
                        new_tp = current_price - (atr_mult_tp * atr_val)
                        if current_tp is None or new_tp < current_tp - (
                            self.tp_thresh_pips * pip
                        ):
                            old_tp_str = (
                                f"{current_tp:.{decimals}f}"
                                if current_tp is not None
                                else "None"
                            )
                            logger.info(
                                f"🚪 EXIT_DECISION: UPDATE_TP pair={pair} oanda={instrument} "
                                f"old={old_tp_str} new={new_tp:.{decimals}f} "
                                f"reason=DYNAMIC_TP_SHORT"
                            )
                            update_order_tp(
                                self.api,
                                self.account_id,
                                tid,
                                instrument,
                                new_tp,
                                send_telegram=self.telegram,
                                dry_run=self.dry_run,
                                old_tp_price=current_tp,
                                update_reason=f"DYNAMIC_TP SHORT (profit={profit_pips:.1f}p)",
                                json_log=self.json_log,
                            )
                            tp_updated_this_cycle = True

                if self.enabled:
                    be_pips = self.be_trigger * atr_val / pip
                    trail_pips = self.trail_trigger * atr_val / pip
                    new_sl = action = None
                    if profit_pips >= be_pips:
                        be_sl = entry - pip if side == "long" else entry + pip
                        if current_sl is None or (
                            (side == "long" and be_sl > current_sl)
                            or (side == "short" and be_sl < current_sl)
                        ):
                            new_sl, action = be_sl, "BREAKEVEN"
                    if profit_pips >= trail_pips:
                        trail_sl = (
                            current_price - self.trail_mult * atr_val
                            if side == "long"
                            else current_price + self.trail_mult * atr_val
                        )
                        if current_sl is None or (
                            (side == "long" and trail_sl > current_sl)
                            or (side == "short" and trail_sl < current_sl)
                        ):
                            new_sl, action = trail_sl, "TRAIL_STOP"
                    if new_sl and action:
                        if current_sl and (
                            (side == "long" and new_sl < current_sl)
                            or (side == "short" and new_sl > current_sl)
                        ):
                            logger.info(
                                f"🚪 EXIT_DECISION: HOLD pair={pair} oanda={instrument} "
                                f"side={side} profit={profit_pips:.1f}p reason=SL_REGRESSION_BLOCKED "
                                f"(proposed={action} SL moves backward → keep {current_sl:.{decimals}f})"
                            )
                            continue
                        old_sl_str = (
                            f"{current_sl:.{decimals}f}"
                            if current_sl is not None
                            else "None"
                        )
                        logger.info(
                            f"🚪 EXIT_DECISION: UPDATE_SL pair={pair} oanda={instrument} "
                            f"side={side} profit={profit_pips:.1f}p "
                            f"old={old_sl_str} new={new_sl:.{decimals}f} reason={action}"
                        )
                        self._update_trade_sl(
                            tid,
                            new_sl,
                            decimals,
                            old_sl=current_sl,
                            pair=pair,
                            sl_action=f"{action} (profit={profit_pips:.1f}p)",
                        )
                        sl_updated_this_cycle = True

                if not tp_updated_this_cycle and not sl_updated_this_cycle:
                    if self.enabled:
                        be_pips = self.be_trigger * atr_val / pip
                        trail_pips = self.trail_trigger * atr_val / pip
                        reason = (
                            "UNDERWATER" if profit_pips < 0 else
                            "BE_TRIGGER_WAIT" if profit_pips < be_pips else
                            "TRAIL_TRIGGER_WAIT" if profit_pips < trail_pips else
                            "NO_IMPROVEMENT"
                        )
                        hold_extra = f" be={be_pips:.1f}p trail={trail_pips:.1f}p"
                    else:
                        reason = "UNDERWATER" if profit_pips < 0 else "TRAILING_DISABLED"
                        hold_extra = ""
                    logger.info(
                        f"🚪 EXIT_DECISION: HOLD pair={pair} oanda={instrument} "
                        f"side={side} "
                        f"bars_held={bars_held:.1f}/"
                        f"{self.max_hold if self.max_hold > 0 else 'off'} "
                        f"profit={profit_pips:.1f}p{hold_extra} "
                        f"reason={reason}"
                    )

        if _scale_out_on:
            # Prune only trades POSITIVELY confirmed gone: keep a key when it was
            # seen this cycle, or when its instrument was not successfully
            # scanned (transient read failure, or the pair was not evaluated).
            # Dropping a merely-unseen key would re-arm the ladder and re-fire a
            # rung that already banked.
            _keep = {
                k: v
                for k, v in scale_out_state.items()
                if k in scale_out_seen
                or k.split("|", 1)[0] not in scale_out_scanned_ok
            }
            # Persist when a rung was banked/armed (dirty) OR when a
            # confirmed-gone ladder was pruned; otherwise skip the write. A lone
            # confirmed closure must not wait for some unrelated ladder action
            # to be cleaned up.
            if scale_out_dirty or _keep != scale_out_state:
                _save_scale_out_state(self.account_id, _keep)


# ============================================================================
# REMAINING UTILITIES
# ============================================================================
def fetch_candles(api, oanda_instrument: str, gran: str, count: int = 100):
    resp = _oanda_request(
        api,
        InstrumentsCandles(
            instrument=oanda_instrument,
            params={"granularity": gran, "count": count, "price": "M"},
        ),
        label=f"InstrumentsCandles/{oanda_instrument}/{gran}",
    )
    df = pd.DataFrame(
        [
            {
                "Time": c["time"],
                "Open": float(c["mid"]["o"]),
                "High": float(c["mid"]["h"]),
                "Low": float(c["mid"]["l"]),
                "Close": float(c["mid"]["c"]),
            }
            for c in resp["candles"]
        ]
    ).set_index("Time")
    df = trim_to_closed_candles(df, granularity=gran, context=oanda_instrument)
    return df


def should_close_by_strength(
    pair: str, side: str, strength_scores: dict, threshold: float = 1.0
):
    clean = pair.replace("=X", "").replace("_", "")
    base, quote = clean[:3], (
        clean[3:] if len(clean) == 6 else pair.replace("=X", "").split("_", 1)
    )
    if isinstance(quote, list):
        return False, "Parse fail"
    base_score = strength_scores.get(base, 0)
    quote_score = strength_scores.get(quote, 0)
    gap = base_score - quote_score
    if side == "long" and -gap > threshold:
        return (
            True,
            f"Strength flip: {quote}+{quote_score:.2f} > {base}{base_score:.2f}",
        )
    if side == "short" and gap > threshold:
        return (
            True,
            f"Strength flip: {base}+{base_score:.2f} > {quote}{quote_score:.2f}",
        )
    return False, ""


def should_close_by_opposite_signal(
    open_trade: dict | None, candidate_direction: str, pair: str = ""
):
    """Return whether a fresh BUY/SELL signal should close the owned position."""
    if not open_trade or not candidate_direction:
        return False, ""

    open_side = str(open_trade.get("direction", "")).strip().lower()
    signal_dir = str(candidate_direction).strip().upper()
    is_opposite = (open_side == "long" and signal_dir == "SELL") or (
        open_side == "short" and signal_dir == "BUY"
    )
    if not is_opposite:
        return False, ""

    label = pair or str(open_trade.get("instrument", "")).strip() or "UNKNOWN_PAIR"
    return True, f"{label}: owned {open_side.upper()} but fresh signal={signal_dir}"


def load_mc_legacy(
    pair: str, results_dir: Path, today_str: str, max_age_hours: int = 24
):
    safe = pair.replace("=X", "").replace("=", "_")
    for f in [
        results_dir / f"fx_daily_{safe}_{today_str}.json",
        results_dir / f"daily_mc_{safe}_{today_str}.json",
        results_dir / f"h4_mc_{safe}_{today_str}.json",
    ]:
        if f.exists():
            mtime = datetime.fromtimestamp(f.stat().st_mtime, timezone.utc)
            if (utcnow_safe() - mtime).total_seconds() / 3600 <= max_age_hours:
                with open(f) as j:
                    return json.load(j), True
    return None, False


def normalize_mc_pair_key(raw_key):
    """Canonicalise an MC bundle key to OANDA-native form (e.g. EUR_USD).

    Handles every format the generator / consumers may emit:
      - Yahoo Finance : "EURUSD=X"  -> "EUR_USD"
      - slash         : "EUR/USD"   -> "EUR_USD"
      - bare          : "EURUSD"    -> "EUR_USD"
      - already native: "EUR_USD"   -> "EUR_USD"
    """
    if not isinstance(raw_key, str):
        return raw_key
    s = raw_key.strip().upper().replace("=X", "").replace("=", "")
    s = s.replace("/", "_").replace("-", "_").replace(" ", "")
    if "_" not in s and len(s) == 6:
        s = f"{s[:3]}_{s[3:]}"
    return s


def load_mc_bundle(mc_dir: Path, timeframe_prefix: str = "D"):
    """Load pre-computed MC bundle from mc_results/ based on filename date.

    D (Daily): match only files whose filename date == today (YYYYMMDD).
    W (Weekly): match only files whose filename date >= this Monday.

    Within the eligible set, the latest (by filename timestamp) is picked.

    Args:
        mc_dir: Path to the mc_results directory.
        timeframe_prefix: "D" or "W".

    Returns:
        (bundle_dict, ok, filename) tuple.
    """
    if not mc_dir or not mc_dir.is_dir():
        return None, False, None

    import re

    pattern = re.compile(
        rf"^mc_{timeframe_prefix}_all_pairs_(\d{{8}})_(\d{{4}})\.json$"
    )

    candidates = []
    for f in mc_dir.iterdir():
        if not f.is_file():
            continue
        m = pattern.match(f.name)
        if not m:
            continue
        candidates.append((f, m.group(1), m.group(2)))

    if not candidates:
        return None, False, None

    now = utcnow_safe()
    today_str = now.strftime("%Y%m%d")

    if timeframe_prefix == "D":
        eligible = [(f, d, t) for f, d, t in candidates if d == today_str]
        if not eligible:
            logger.warning(f"⚠️ 今日未找到 D 包 (今日={today_str})")
            return None, False, None
    elif timeframe_prefix == "W":
        monday = now - timedelta(days=now.weekday())
        monday_str = monday.strftime("%Y%m%d")
        eligible = [(f, d, t) for f, d, t in candidates if d >= monday_str]
        if not eligible:
            logger.warning(f"⚠️ 本周未找到 W 包 (本周一={monday_str})")
            return None, False, None
    else:
        return None, False, None

    eligible.sort(key=lambda x: (x[1], x[2]), reverse=True)
    f = eligible[0][0]

    try:
        with open(f) as j:
            data = json.load(j)
        raw_bundle = data.get("results", data) if isinstance(data, dict) else {}
        if not raw_bundle:
            logger.warning(f"⚠️ MC bundle {f.name} has empty 'results'")
            return None, False, None
        # Normalise every key to OANDA-native form so callers looking up
        # "EUR_USD" match bundles keyed by "EURUSD=X" / "EUR/USD" / "EURUSD".
        bundle = {}
        for k, v in raw_bundle.items():
            canon = normalize_mc_pair_key(k)
            if isinstance(v, dict):
                v = dict(v)
                v["pair"] = normalize_mc_pair_key(v.get("pair", canon))
            bundle[canon] = v
        return bundle, True, f.name
    except Exception as e:
        logger.warning(f"⚠️ Failed to load MC bundle {f.name}: {e}")
        return None, False, None


def get_mc_results_dir():
    """Return the mc_results directory as an ABSOLUTE path.

    Single source of truth (first hit wins):
      1. env var ``MC_RESULTS_DIR``
      2. config_profile.json → global.monte_carlo.MC_RESULTS_DIR
      3. known absolute fallbacks (siblings of this project)
    """
    def _resolve_existing_dir(raw_dir):
        if not raw_dir:
            return None
        resolved = Path(raw_dir).expanduser().resolve()
        return resolved if resolved.is_dir() else None

    env_dir = os.getenv("MC_RESULTS_DIR")
    resolved_env = _resolve_existing_dir(env_dir)
    if resolved_env is not None:
        return resolved_env

    try:
        import config_bot as _cb  # lazy import: avoid import-order coupling

        cfg_dir = _cb.GLOBAL.get("monte_carlo", {}).get("MC_RESULTS_DIR")
        resolved_cfg = _resolve_existing_dir(cfg_dir)
        if resolved_cfg is not None:
            return resolved_cfg
    except Exception:
        pass

    candidates = [
        Path.home() / "projects" / "fx_monte_carlo" / "mc_results",
        Path(__file__).resolve().parent.parent / "fx_monte_carlo" / "mc_results",
        Path("/home/ubuntu/projects/fx_monte_carlo/mc_results"),
    ]
    for c in candidates:
        if c.is_dir():
            return c.resolve()
    return candidates[0].resolve()


def build_mc_telegram(mc_results, title, tf, lookback, fcst, sims):
    now = utcnow_safe().strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"📊 **{title}**",
        f"📅 {now}",
        f"🔹 {tf} | LB:{lookback} FC:{fcst} Sims:{sims}",
        "",
    ]
    for r in mc_results:
        lo, hi = r["range_90"]
        lines.extend(
            [
                f"🔹 **{r['pair']}**",
                f"   Last: `{r['current_price']}` | Pctl: `{r['percentile_rank']}%`",
                f"   Up: `{r['p_up_pct']}%` Down: `{r['p_down_pct']}%`",
                f"   90%: `{lo}`–`{hi}` | {r['regime']}",
                "",
            ]
        )
    return "\n".join(lines)


def build_trade_telegram(trade_lines, mc_summary=None):
    now = utcnow_safe().strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"🤖 UPDATE — {now}"] + trade_lines
    if mc_summary:
        lines += ["", "📊 MC Context:"] + [f"   {s}" for s in mc_summary]
    return "\n".join(lines)


def fetch_weekly_ema100(oanda_instrument, api):
    try:
        resp = _oanda_request(
            api,
            InstrumentsCandles(
                instrument=oanda_instrument,
                params={"granularity": "W", "count": 105, "price": "M"},
            ),
            label=f"InstrumentsCandles/{oanda_instrument}/W",
        )
        candles = resp["candles"]
        if len(candles) < 100:
            return None
        closes = [float(c["mid"]["c"]) for c in candles]

        df = pd.DataFrame(
            [{"Time": c["time"], "Close": float(c["mid"]["c"])} for c in candles]
        ).set_index("Time")
        df = trim_to_closed_candles(df, granularity="W", context=oanda_instrument)
        if df.empty:
            return None

        series = df["Close"]
        if len(series) < 100:
            return None
        return series.ewm(span=100, adjust=False).mean().iloc[-1]
    except Exception as e:
        logger.warning(f"⚠️ Cannot fetch Weekly EMA100 for {oanda_instrument}: {e}")
        return None


def record_cooldown_from_closed_trades(
    api,
    oanda_account_id: str,
    instruments: list,
    owner_client_ext_id: str,
    owner_client_ext_tag: str,
    cooldown_hours: float,
    remove_cooldown: bool,
    cooldown_state: dict,
    Direction,
    short_cooldown_state: dict | None = None,
    short_cooldown_hours: float = 0.0,
):
    """Scan recently CLOSED owned trades and lock TP-closed instruments.

    Operates directly on ``cooldown_state`` (same shape as load_cooldown output:
    {key: (Direction, until_ts)}). When remove_cooldown=True it also strips
    entries so the caller's state stays in sync.

    [SHORT-EXIT-COOLDOWN 2026-12-25] When ``short_cooldown_state`` is given and
    ``short_cooldown_hours`` > 0, a SHORT, always-on re-entry lock is written for
    any recently closed OWNED trade whose broker-side close was a protective
    order (TP / SL). This is INDEPENDENT of ``remove_cooldown`` (the caller
    passes the same REMOVE_COOLDOWN-immune dict it uses for the forced
    TIME_EXPIRY lock), so a short cooling window is armed for every TAKE_PROFIT
    / STOP_LOSS exit even while the legacy TP-cooldown stays disabled.
    """
    if cooldown_hours <= 0 and not remove_cooldown and short_cooldown_hours <= 0:
        return
    for oanda_inst in list(instruments):
        try:
            resp = api.request(
                TradesList(
                    oanda_account_id,
                    params={"state": "CLOSED", "instrument": oanda_inst, "count": 5},
                )
            )
        except Exception as e:
            logger.warning(
                f"⚠️ TP-cooldown TradesList failed for {oanda_inst}: {e!s}"
            )
            continue
        closed = resp.get("trades", [])
        if not closed:
            continue
        t = closed[0]
        ce = t.get("clientExtensions", {}) or {}
        if ce.get("id") != owner_client_ext_id and ce.get("tag") != owner_client_ext_tag:
            continue
        closing_ids = [str(x) for x in (t.get("closingTransactionIDs") or [])]
        if not closing_ids:
            continue
        ctype = ""
        reasons = set()
        try:
            for cid in closing_ids:
                try:
                    td_resp = api.request(
                        TransactionDetails(oanda_account_id, cid)
                    )
                    tx = td_resp.get("transaction", {})
                    reasons.add(tx.get("reason", ""))
                except Exception as inner_e:
                    logger.debug(
                        f"TransactionDetails({cid}) failed: {inner_e!s}"
                    )
            if "TAKE_PROFIT_ORDER" in reasons:
                ctype = "TP"
            elif "STOP_LOSS_ORDER" in reasons:
                ctype = "SL"
            elif reasons:
                ctype = "OTHER"
        except Exception as e:
            logger.warning(
                f"⚠️ TP-cooldown transaction lookup failed for {oanda_inst}: {e!s}"
            )

        if ctype == "TP" and not remove_cooldown:
            # ── 只认「近期」的 TP 平仓：仅当平仓时刻仍落在 cooldown_hours 窗口内
            #    才写冷却；更早/周末/历史残留的 TP 记录一律忽略（不进冷却）。
            #    冷却到期时间从「平仓时刻」起算，而不是从本次扫描时刻起算。 ──
            _now_ts = datetime.now(timezone.utc).timestamp()
            _close_ts = None
            _close_time_str = t.get("closeTime") or t.get("close_time")
            if _close_time_str:
                try:
                    _close_ts = datetime.fromisoformat(
                        _close_time_str.replace("Z", "+00:00")
                    ).timestamp()
                except Exception:
                    _close_ts = None
            if _close_ts is None:
                logger.warning(
                    f"⚠️ {oanda_inst}: TP close detected but closeTime is "
                    f"missing/unparsable ({_close_time_str!r}) — cooldown SKIPPED"
                )
            elif _now_ts - _close_ts > cooldown_hours * 3600:
                logger.info(
                    f"⏭️ {oanda_inst}: stale TP close "
                    f"({(_now_ts - _close_ts) / 3600:.1f}h ago > "
                    f"{cooldown_hours:.1f}h) — cooldown SKIPPED"
                )
            else:
                expire_ts = _close_ts + cooldown_hours * 3600
                cooldown_state[oanda_inst] = (Direction.NONE, expire_ts)
                logger.info(
                    f"❄️  TP close detected on {oanda_inst} — cooldown applied "
                    f"({cooldown_hours}h, closes-in {(expire_ts - _now_ts) / 3600:.1f}h)"
                )

        # ── [SHORT-EXIT-COOLDOWN 2026-12-25] always-on, REMOVE_COOLDOWN-immune ──
        # A broker-side protective exit (TP / SL) just fired on this OWNED trade.
        # Arm a SHORT re-entry lock so the same pair cannot be re-opened (often in
        # the opposite direction = whipsaw) for the next short_cooldown_hours.
        # Anchored at the close time and skipped when stale, so only "recent"
        # closes arm it. Bot-initiated closes (TIME_EXPIRY / DIRECTION_FLIP /
        # REBALANCE) are handled by close_wrap instead and arrive here as OTHER —
        # intentionally NOT locked, so a signal-driven reverse stays atomic.
        if (
            short_cooldown_state is not None
            and short_cooldown_hours > 0
            and ctype in ("TP", "SL")
        ):
            _now_ts = datetime.now(timezone.utc).timestamp()
            _close_ts = None
            _close_time_str = t.get("closeTime") or t.get("close_time")
            if _close_time_str:
                try:
                    _close_ts = datetime.fromisoformat(
                        _close_time_str.replace("Z", "+00:00")
                    ).timestamp()
                except Exception:
                    _close_ts = None
            if _close_ts is None:
                logger.warning(
                    f"⚠️ {oanda_inst}: {ctype} close detected but closeTime "
                    f"missing/unparsable ({_close_time_str!r}) — short cooldown SKIPPED"
                )
            elif _now_ts - _close_ts > short_cooldown_hours * 3600:
                logger.info(
                    f"⏭️ {oanda_inst}: stale {ctype} close "
                    f"({(_now_ts - _close_ts) / 3600:.1f}h ago > "
                    f"{short_cooldown_hours:.1f}h) — short cooldown SKIPPED"
                )
            else:
                expire_ts = _close_ts + short_cooldown_hours * 3600
                short_cooldown_state[oanda_inst] = (Direction.NONE, expire_ts)
                logger.info(
                    f"❄️  SHORT-EXIT COOLDOWN: {oanda_inst} {ctype} close — "
                    f"re-entry blocked {short_cooldown_hours:.1f}h "
                    f"(until {datetime.fromtimestamp(expire_ts, tz=timezone.utc).strftime('%H:%M UTC')})"
                )
        if remove_cooldown:
            cooldown_state.pop(oanda_inst, None)


# ============================================================================
# EXIT AUDIT — P0 · read-only, shadow
# ============================================================================
# The bot's own jsonl (logs/profile_*.jsonl) only records SELF-initiated exits
# (TIME_EXPIRY / DIRECTION_FLIP). Broker-side exits (STOP_LOSS_ORDER /
# TAKE_PROFIT_ORDER) never reached any log, so "how many SLs fired, how much
# they lost, at what price" was unanswerable from the logs. This reconstructs
# every owned close straight from OANDA (broker = source of truth) and appends
# a per-close audit trail. Reuses the same clientExtensions attribution as
# has_open_trade_with_tags() / the cooldown code.
#
# SHADOW ONLY — never raises, never feeds a decision.
def audit_owned_closed_trades(
    api,
    oanda_account_id: str,
    owner_client_ext_id: str | None,
    owner_client_ext_tag: str | None,
    logs_dir,
    results_dir=None,
    profile_name: str = "",
    count: int = 200,
) -> dict:
    """Audit broker-side closes for this bot/profile; append to a jsonl trail.

    Pulls recent CLOSED trades, keeps only those owned here (clientExtensions
    id/tag), classifies each close as ``TP / SL / ACTIVE`` from the closing
    transaction reason (falling back to the SL/TP order state persisted on the
    trade), then appends new rows to ``<logs_dir>/exit_audit_YYYYMMDD.jsonl``,
    deduped by ``(account, trade_id)`` across the whole trail. When
    ``results_dir`` is given, the day's ``YYYY-MM-DD_trade_log.csv`` is rebuilt
    from that trail, filtered to this profile's own rows (the trail is shared by
    every profile) (CSV 用带短横的 UTC 日期，对齐历史 daily_results* 命名；
    jsonl 保持紧凑)。

    Returns a small summary dict. Any failure is swallowed into it (logged as
    a warning) so this can never disturb the trading loop.
    """
    summary = {
        "scanned": 0, "owned": 0, "new": 0,
        "tp": 0, "sl": 0, "active": 0, "day_file": "",
    }
    try:
        logs_dir = Path(logs_dir)
        logs_dir.mkdir(parents=True, exist_ok=True)

        def _owned(trade) -> bool:
            ce = trade.get("clientExtensions") or {}
            cid, ctag = ce.get("id", ""), ce.get("tag", "")
            if owner_client_ext_id and cid == owner_client_ext_id:
                return True
            if owner_client_ext_tag and (
                ctag == owner_client_ext_tag or owner_client_ext_tag in ctag
            ):
                return True
            return False

        def _classify(reasons: set, trade: dict, closing_ids: list) -> str:
            """TP / SL / ACTIVE — transaction reason first, order state as fallback."""
            if "TAKE_PROFIT_ORDER" in reasons:
                return "TP"
            if "STOP_LOSS_ORDER" in reasons:
                return "SL"
            # OANDA keeps the trade's own SL/TP orders; the FILLED one that
            # shares a closing transaction with us is the one that triggered.
            for key, label in (("stopLossOrder", "SL"), ("takeProfitOrder", "TP")):
                order = trade.get(key) or {}
                if str(order.get("state", "")).upper() != "FILLED":
                    continue
                fill = str(order.get("fillingTransactionID", ""))
                if fill and (not closing_ids or fill in closing_ids):
                    return label
            return "ACTIVE"

        def _f(value):
            try:
                return float(value) if value not in (None, "") else None
            except (TypeError, ValueError):
                return None

        resp = _oanda_request(
            api,
            TradesList(oanda_account_id, params={"state": "CLOSED", "count": count}),
            label="TradesList/exit-audit",
        )
        trades = resp.get("trades", []) or []
        summary["scanned"] = len(trades)
        owned = [t for t in trades if _owned(t)]
        summary["owned"] = len(owned)
        if not owned:
            return summary

        # ── closing-transaction reasons in one batch (same pattern as
        #    check_and_record_tp_cooldown) ──
        tx_map: dict = {}
        try:
            acct = _oanda_request(
                api, AccountDetails(oanda_account_id), label="AccountDetails/exit-audit"
            )
            last_tid = int(acct["account"]["lastTransactionID"])
            min_tid = max(0, last_tid - 1000)
            tx_resp = _oanda_request(
                api,
                TransactionsSinceID(
                    oanda_account_id, params={"id": str(min_tid), "count": 1000}
                ),
                label="TransactionsSinceID/exit-audit",
            )
            tx_map = {str(tx.get("id")): tx for tx in tx_resp.get("transactions", [])}
        except Exception as e:
            logger.warning(
                f"⚠️ EXIT-AUDIT tx map unavailable ({e!s}) — "
                f"classifying from SL/TP order state only"
            )

        # ── dedup: (account, trade_id) already written anywhere in the trail ──
        # Scan EVERY exit_audit_*.jsonl, not just the last few days. TradesList
        # keeps the most recent `count` closes, so a trade lingers in that list
        # long after it dropped out of a short window — a narrow window then
        # re-appends it under a later day's file, which is how one close ended
        # up duplicated ~5× across day files. Identity of a close is
        # (account, trade_id): trade_id alone is unique only within an account.
        now = datetime.now(timezone.utc)
        seen: set = set()
        for trail in sorted(logs_dir.glob("exit_audit_*.jsonl")):
            try:
                with open(trail, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except Exception:
                            continue
                        seen.add(
                            (str(rec.get("account", "")), str(rec.get("trade_id", "")))
                        )
            except Exception:
                continue
        seen.discard(("", ""))

        new_records = []
        for t in owned:
            tid = str(t.get("id") or "")
            inst = t.get("instrument", "")
            if not tid or not inst or (str(oanda_account_id), tid) in seen:
                continue
            closing_ids = [str(x) for x in (t.get("closingTransactionIDs") or [])]
            reasons = {tx_map[c].get("reason") for c in closing_ids if c in tx_map}
            reason = _classify(reasons, t, closing_ids)

            entry = _f(t.get("price"))
            exit_px = _f(t.get("averageClosePrice"))
            init_units = _f(t.get("initialUnits"))
            direction = "short" if (init_units or 0) < 0 else "long"
            pips = None
            if entry is not None and exit_px is not None:
                delta = (exit_px - entry) if direction == "long" else (entry - exit_px)
                pips = round(delta / pip_size(inst), 1)
            new_records.append({
                "trade_id": tid,
                "instrument": inst,
                "direction": direction,
                "units": int(abs(init_units)) if init_units is not None else None,
                "entry_price": entry,
                "exit_price": exit_px,
                "sl_price": _f((t.get("stopLossOrder") or {}).get("price")),
                "tp_price": _f((t.get("takeProfitOrder") or {}).get("price")),
                "pips": pips,
                "realized_pl": _f(t.get("realizedPL")),
                "exit_reason": reason,
                "open_time": t.get("openTime", ""),
                "close_time": t.get("closeTime", ""),
                "closing_tx_ids": ";".join(closing_ids),
                "account": oanda_account_id,
                "profile": profile_name,
            })

        if not new_records:
            return summary

        day = now.strftime("%Y%m%d")           # jsonl trail：紧凑（机器面）
        csv_day = now.strftime("%Y-%m-%d")     # 台账 CSV：带短横（人读面，对齐历史 daily_results 命名）
        day_path = logs_dir / f"exit_audit_{day}.jsonl"
        with open(day_path, "a", encoding="utf-8") as f:
            for rec in new_records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        summary["new"] = len(new_records)
        summary["day_file"] = str(day_path)
        for rec in new_records:
            key = rec["exit_reason"].lower()
            if key in summary:
                summary[key] += 1

        # ── daily ledger CSV, rebuilt from the trail (idempotent) ──
        # logs/ is shared by every profile, so this CSV must be filtered down to
        # THIS profile's rows — otherwise each profile dir ends up holding all
        # four profiles' closes (the cross-pollution bug).
        if results_dir is not None:
            try:
                results_dir = Path(results_dir)
                results_dir.mkdir(parents=True, exist_ok=True)
                cols = [
                    "trade_id", "instrument", "direction", "units",
                    "entry_price", "exit_price", "sl_price", "tp_price",
                    "pips", "realized_pl", "exit_reason",
                    "open_time", "close_time", "account", "profile",
                ]
                day_records = []
                csv_seen: set = set()
                with open(day_path, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rec = json.loads(line)
                        except Exception:
                            continue
                        if profile_name and str(rec.get("profile", "")) != profile_name:
                            continue
                        key = (str(rec.get("account", "")), str(rec.get("trade_id", "")))
                        if key in csv_seen:
                            continue
                        csv_seen.add(key)
                        day_records.append(rec)
                csv_path = results_dir / f"{csv_day}_trade_log.csv"
                with open(csv_path, "w", newline="", encoding="utf-8") as f:
                    writer = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
                    writer.writeheader()
                    writer.writerows(day_records)
            except Exception as e:
                logger.warning(f"⚠️ EXIT-AUDIT csv write failed: {e!s}")

        logger.info(
            f"🧾 EXIT-AUDIT: +{summary['new']} close(s) logged "
            f"[TP={summary['tp']} SL={summary['sl']} ACTIVE={summary['active']}] "
            f"→ {day_path.name}"
        )
        return summary
    except Exception as e:
        logger.warning(f"⚠️ EXIT-AUDIT skipped ({type(e).__name__}: {e!s})")
        summary["error"] = str(e)
        return summary