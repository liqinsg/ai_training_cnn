# utils/trading_core.py
"""
Core trading utilities: OANDA client, order execution, price formatting, Gemini helpers
"""

from datetime import datetime
from zoneinfo import ZoneInfo
import json
import importlib
from oandapyV20 import API
from google import genai
from google.genai import types
import oandapyV20.endpoints.instruments as instruments
import oandapyV20.endpoints.pricing as pricing
from config import (
    GEMINI_API_KEY,
    GEMINI_NEWS_MODEL,
    USE_GEMINI_AI,
)

# --------------------------
# Initialize Clients
# --------------------------
# OANDA access goes through config_oanda (the single gateway): it resolves the
# correct Demo/Live token + client + account instead of the legacy hardcoded
# `config.OANDA_ENV = "practice"`. Falls back to the config values if the
# profile carries no client.

from config_oanda import (
    OANDA_ACCOUNT_ID as _DEFAULT_ACCOUNT_ID,
    OANDA_API_TOKEN,
    OANDA_ENV,
    get_oanda_profile,
    request_with_retry,
)

_oanda_profile = get_oanda_profile()
oanda_client = _oanda_profile["oanda_client"] or API(
    access_token=OANDA_API_TOKEN, environment=OANDA_ENV
)
OANDA_ACCOUNT_ID = (
    _oanda_profile["account_ids"][0]
    if _oanda_profile["account_ids"]
    else _DEFAULT_ACCOUNT_ID
)

gemini_client = genai.Client(api_key=GEMINI_API_KEY) if USE_GEMINI_AI else None


# --------------------------
# Basic Helpers
# --------------------------
def format_price_for_instrument(price, instrument: str) -> str:
    try:
        numeric_price = float(price)
    except (TypeError, ValueError):
        return str(price)
    return (
        f"{numeric_price:.3f}"
        if instrument.endswith("_JPY")
        else f"{numeric_price:.5f}"
    )


def get_open_position(instrument: str, api=None, account_id: str | None = None):
    """Open position for ``instrument``.

    ``api`` / ``account_id`` default to this module's OANDA_ENV-derived client
    and first account; callers that manage a *specific* account (e.g. the bot
    on ``-p N`` / ``--live``) must pass them explicitly, otherwise the read
    targets the wrong account.
    """
    positions_module = importlib.import_module("oandapyV20.endpoints.positions")
    _client = api or oanda_client
    _acct = account_id or OANDA_ACCOUNT_ID
    req = positions_module.OpenPositions(accountID=_acct)
    request_with_retry(_client, req, label=f"OpenPositions/{instrument}")
    return next(
        (
            p
            for p in req.response.get("positions", [])
            if p.get("instrument") == instrument
        ),
        None,
    )


def get_positions() -> list[dict[str, str]]:
    positions_module = importlib.import_module("oandapyV20.endpoints.positions")
    req = positions_module.OpenPositions(accountID=OANDA_ACCOUNT_ID)
    request_with_retry(oanda_client, req, label="OpenPositions")

    positions = []
    for position in req.response.get("positions", []):
        instrument = position.get("instrument")
        if not instrument:
            continue

        for side, direction in (("long", "LONG"), ("short", "SHORT")):
            side_position = position.get(side, {})
            if float(side_position.get("units", 0) or 0) == 0:
                continue

            active_position = {"instrument": instrument, "direction": direction}
            trade_ids = side_position.get("tradeIDs", [])
            if trade_ids:
                active_position["trade_id"] = str(trade_ids[0])
            positions.append(active_position)

    return positions


def attach_sl_tp_to_open_trade(signal, instrument: str | None = None) -> bool:
    instrument = instrument or signal.pair_to_trade
    position = get_open_position(instrument)
    if not position:
        print(f"[EXEC] No open position for {instrument}")
        return False
    trade_ids = []
    for side in (position.get("long", {}), position.get("short", {})):
        trade_ids.extend(side.get("tradeIDs", []))
    if not trade_ids:
        return False
    trade_id = trade_ids[0]
    trades_mod = importlib.import_module("oandapyV20.endpoints.trades")
    payload = {
        "stopLoss": {
            "price": format_price_for_instrument(signal.stop_loss, instrument),
            "timeInForce": "GTC",
        },
        "takeProfit": {
            "price": format_price_for_instrument(signal.take_profit, instrument),
            "timeInForce": "GTC",
        },
    }
    try:
        oanda_client.request(
            trades_mod.TradeCRCDO(OANDA_ACCOUNT_ID, trade_id, data=payload)
        )
        print(f"[EXEC] SL/TP attached to {instrument}")
        return True
    except Exception as e:
        print(f"[EXEC ERROR] {e}")
        return False


def verify_sl_tp_on_trade(trade_id: str, instrument: str) -> None:
    trades_mod = importlib.import_module("oandapyV20.endpoints.trades")
    try:
        resp = request_with_retry(
            oanda_client,
            trades_mod.TradeDetails(OANDA_ACCOUNT_ID, trade_id),
            label=f"TradeDetails/{trade_id}",
        )
        sl = resp["trade"].get("stopLossOrder", {})
        tp = resp["trade"].get("takeProfitOrder", {})
        (
            print(f"[VERIFY] SL={sl.get('price')}, TP={tp.get('price')}")
            if sl or tp
            else print("[VERIFY] No SL/TP found")
        )
    except Exception as e:
        print(f"[VERIFY ERROR] {e}")


def get_recent_range(
    instrument: str, granularity: str = "H1", lookback: int = 20
) -> tuple[float, float, float] | None:
    inst_mod = importlib.import_module("oandapyV20.endpoints.instruments")
    try:
        resp = request_with_retry(
            oanda_client,
            inst_mod.InstrumentsCandles(
                instrument, params={"count": lookback + 1, "granularity": granularity}
            ),
            label=f"InstrumentsCandles/{instrument}/{granularity}",
        )
        candles = [c for c in resp["candles"] if c["complete"]]
        if len(candles) < lookback:
            return None
        highs = [float(c["mid"]["h"]) for c in candles[:-1]]
        lows = [float(c["mid"]["l"]) for c in candles[:-1]]
        return max(highs), min(lows), float(candles[-1]["mid"]["c"])

    except Exception as e:
        print(f"[RANGE ERROR] {e}")
        return None


def execute_market_trade(signal, units_override=None):
    if not signal or signal.action == "HOLD":
        print("[EXEC] No action")
        return False
    if get_open_position(signal.pair_to_trade):
        print("[EXEC] Already have position")
        return False

    pricing_mod = importlib.import_module("oandapyV20.endpoints.pricing")
    try:
        resp = request_with_retry(
            oanda_client,
            pricing_mod.PricingInfo(
                OANDA_ACCOUNT_ID, {"instruments": signal.pair_to_trade}
            ),
            label=f"PricingInfo/{signal.pair_to_trade}",
        )
        ask = float(resp["prices"][0]["asks"][0]["price"])
        bid = float(resp["prices"][0]["bids"][0]["price"])
        if (
            signal.action == "BUY" and (signal.stop_loss >= ask or signal.take_profit <= ask)
        ) or (
            signal.action == "SELL" and (signal.stop_loss <= bid or signal.take_profit >= bid)
        ):
            print("[EXEC] Invalid SL/TP")
            return False
    except Exception as e:
        # FIX: a failed price check must abort the trade, not silently
        # skip validation and continue to order submission.
        print(f"[PRICE CHECK] {e}")
        return False

    units = (
        (units_override or 10000)
        if signal.action == "BUY"
        else -(units_override or 10000)
    )
    orders_mod = importlib.import_module("oandapyV20.endpoints.orders")
    payload = {
        "order": {
            "units": str(units),
            "instrument": signal.pair_to_trade,
            "timeInForce": "FOK",
            "type": "MARKET",
            "stopLossOnFill": {
                "price": format_price_for_instrument(
                    signal.stop_loss, signal.pair_to_trade
                )
            },
            "takeProfitOnFill": {
                "price": format_price_for_instrument(
                    signal.take_profit, signal.pair_to_trade
                )
            },
            "clientExtensions": {
                "comment": signal.reasoning[:128],
                "tag": "ai-strategy",
            },
        }
    }
    try:
        resp = oanda_client.request(orders_mod.OrderCreate(OANDA_ACCOUNT_ID, payload))
        if "orderFillTransaction" in resp:
            fill = resp["orderFillTransaction"]
            print(
                f"[EXEC] Filled {signal.action} {signal.pair_to_trade} @ {fill.get('price')} (order id {fill.get('id')})"
            )
            attach_sl_tp_to_open_trade(signal)
            return True
        else:
            print(f"[EXEC] Order sent but no fill transaction in response: {resp}")
            return False
    except Exception as e:
        print(f"[EXEC ERROR] {e}")
        return False


# --------------------------
# Gemini Enhancements
# --------------------------


def get_latest_news_sentiment() -> str:
    if not USE_GEMINI_AI or not gemini_client:
        return "Gemini disabled"
    try:
        res = gemini_client.models.generate_content(
            model=GEMINI_NEWS_MODEL,
            contents="Summarize today's major FX/macro news: JPY, USD, EUR, GBP drivers + next 24h risk events.",
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.1
            ),
        )
        return res.text.strip()
    except Exception as e:
        print(f"[SENTIMENT ERROR] {e}")
        return "No sentiment available"


def validate_signal_with_fundamentals(signal: dict, sentiment: str) -> tuple[bool, str]:
    if not USE_GEMINI_AI:
        return True, "Gemini disabled"
    prompt = f"""
    TECHNICAL: {signal['action']} {signal['pair']} | SL={signal['stop_loss']} TP={signal['take_profit']}
    MACRO: {sentiment}
    Return JSON: {{"approve": true/false, "reason": "..."}}
    """
    try:
        # res = gemini_client.models.generate_content(
        #     model=GEMINI_NEWS_MODEL, contents=prompt, temperature=0.0
        # )
        res = gemini_client.models.generate_content(
            model=GEMINI_NEWS_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0),
        )

        data = json.loads(res.text.strip("`json \n"))
        return data.get("approve", True), data.get("reason", "")
    # except Exception as e:
    #     print(f"[VALIDATION ERROR] {e}")
    #     return True, "Validation skipped"
    except Exception as e:
        print(f"[VALIDATION ERROR] {e}")
        return False, f"Validation failed: {e}"


def get_news_risk_bias(pair: str) -> dict:
    if not USE_GEMINI_AI:
        return {"impact": 0, "bias": "NEUTRAL"}
    prompt = f'Search high-impact events for {pair} next 24h. Return JSON: {{"impact":0-3, "bias":"BUY/SELL/NEUTRAL"}}'
    try:
        res = gemini_client.models.generate_content(
            model=GEMINI_NEWS_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())]
            ),
        )
        return json.loads(res.text.strip("`json \n"))
    except Exception:
        return {"impact": 0, "bias": "NEUTRAL"}


def get_ensemble_consensus(prompt: str):
    # ✅ Import HERE only — breaks circular dependency
    from models_ensemble import (
        get_gemini_decision,
        get_qwen_decision,
        get_deepseek_decision,
        use_qwen,
        use_deepseek,
    )

    signals = []
    try:
        signals.append(("gemini", get_gemini_decision(prompt)))
    except Exception as e:
        print(f"[ENSEMBLE] Gemini: {e}")
    if use_qwen:
        try:
            signals.append(("qwen", get_qwen_decision(prompt)))
        except Exception as e:
            print(f"[ENSEMBLE] Qwen: {e}")
    if use_deepseek:
        try:
            signals.append(("deepseek", get_deepseek_decision(prompt)))
        except Exception as e:
            print(f"[ENSEMBLE] DeepSeek: {e}")
    if not signals:
        return None, signals
    if len({s.pair_to_trade for _, s in signals}) != 1:
        return None, signals
    actions = [s.action for _, s in signals]
    best = max(set(actions), key=actions.count)
    return next(s for _, s in signals if s.action == best), signals


def run_trading_cycle():
    from custom_strategy import analyze_custom_strategy, get_last_signal

    print("\n=== START TRADING CYCLE ===")
    try:
        report = analyze_custom_strategy()
        signal = get_last_signal()
        if not signal:
            print("[STRATEGY] No signal — HOLD")
            return
        sentiment = get_latest_news_sentiment()
        news = get_news_risk_bias(signal["pair"])
        if news["impact"] >= 2:
            print("[NEWS RISK] High impact — HOLD")
            return
        ok, reason = validate_signal_with_fundamentals(signal, sentiment)
        if not ok:
            print(f"[GEMINI REJECT] {reason}")
            return
        final_signal, _ = get_ensemble_consensus(f"{report}\n{sentiment}")
        if final_signal:
            execute_market_trade(final_signal)
    except Exception as e:
        print(f"[CYCLE ERROR] {e}")


def get_candles(
    instrument: str,
    granularity: str = "D",
    count: int = 50,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list:
    """Fetch historical candles from OANDA API, matches unified format"""
    params = {"granularity": granularity, "count": count}
    if start:
        params["from"] = start.isoformat()
    if end:
        params["to"] = end.isoformat()

    try:
        req = instruments.InstrumentsCandles(instrument=instrument, params=params)
        resp = request_with_retry(
            oanda_client, req, label=f"InstrumentsCandles/{instrument}/{granularity}"
        )
        return resp.get("candles", [])
    except Exception as e:
        print(f"[OANDA] Error fetching candles: {str(e)}")
        return []


def get_latest_price(instrument: str) -> float | None:
    """Get latest mid price from OANDA"""
    try:
        req = pricing.PricingInfo(
            accountID=OANDA_ACCOUNT_ID, params={"instruments": instrument}
        )
        resp = request_with_retry(
            oanda_client, req, label=f"PricingInfo/{instrument}"
        )
        prices = resp.get("prices", [])
        if not prices:
            return None
        bid = float(prices[0]["bids"][0]["price"])
        ask = float(prices[0]["asks"][0]["price"])
        return round((bid + ask) / 2, 5)
    except Exception as e:
        print(f"[OANDA] Error fetching price: {str(e)}")
        return None


def close_position(instrument: str) -> bool:
    positions_mod = importlib.import_module("oandapyV20.endpoints.positions")

    try:
        pos_req = positions_mod.OpenPositions(accountID=OANDA_ACCOUNT_ID)
        request_with_retry(oanda_client, pos_req, label=f"OpenPositions/{instrument}")

        position = next(
            (
                p
                for p in pos_req.response.get("positions", [])
                if p.get("instrument") == instrument
            ),
            None,
        )

        if not position:
            print(f"[CLOSE] No open position for {instrument}")
            return False

        long_units = int(float(position.get("long", {}).get("units", 0)))

        short_units = int(float(position.get("short", {}).get("units", 0)))

        payload = {}

        if long_units > 0:
            payload["longUnits"] = str(long_units)

        if short_units < 0:
            payload["shortUnits"] = str(abs(short_units))

        req = positions_mod.PositionClose(
            accountID=OANDA_ACCOUNT_ID,
            instrument=instrument,
            data=payload,
        )

        oanda_client.request(req)

        print(f"[CLOSE] Closed {instrument}")
        return True

    except Exception as e:
        print(f"[CLOSE ERROR] {e}")
        return False


# --------------------------
# Partial Position Reduce (scale-out)
# --------------------------
# Batch take-profit ("scale-out") keeps ONE open trade and trims it in parts
# with MARKET / REDUCE_ONLY orders. REDUCE_ONLY never opens or flips a
# position and leaves the surviving units' SL/TP untouched, so it is the safe
# primitive for banking profit incrementally instead of a single full TP.
# This is a scale-OUT primitive only: it reduces size, never the R:R itself.


def reduce_position(
    instrument: str,
    units: int | None = None,
    fraction: float | None = None,
    min_lot: int = 1,
    api=None,
    account_id: str | None = None,
) -> dict | None:
    """Trim an open position by a partial amount; return the fill transaction.

    Exactly one of ``units`` (absolute unit count to close, > 0) or
    ``fraction`` (0 < f < 1 of the current position) must be supplied.
    Sends a single MARKET / REDUCE_ONLY order, so the surviving units keep
    their existing SL/TP. ``min_lot`` is a residual floor: the trim never takes
    the position below it, so a scale-out always keeps a surviving position.
    ``api`` / ``account_id`` select the broker client + account to act on;
    they default to this module's OANDA_ENV-derived client/first account, so
    callers on a specific account MUST pass them explicitly (a module default
    would trim the wrong account).
    Returns the ``orderFillTransaction`` dict on a fill, or ``None`` when there
    is nothing to reduce / the order is rejected.
    """
    if (units is None) == (fraction is None):
        print("[REDUCE] Provide exactly one of units= or fraction=")
        return None

    _client = api or oanda_client
    _acct = account_id or OANDA_ACCOUNT_ID

    position = get_open_position(instrument, api=_client, account_id=_acct)
    if not position:
        print(f"[REDUCE] No open position for {instrument}")
        return None

    long_units = int(float(position.get("long", {}).get("units", 0) or 0))
    short_units = int(float(position.get("short", {}).get("units", 0) or 0))

    if long_units > 0:
        held = long_units
        sign = -1  # closing a long sells
    elif short_units < 0:
        held = abs(short_units)
        sign = +1  # closing a short buys
    else:
        print(f"[REDUCE] Position {instrument} is already flat")
        return None

    if fraction is not None:
        if not (0.0 < fraction < 1.0):
            print(f"[REDUCE] fraction must be in (0,1), got {fraction}")
            return None
        reduce_units = max(1, int(held * fraction))
    else:
        reduce_units = int(units)

    if reduce_units <= 0:
        print(f"[REDUCE] Nothing to reduce (reduce_units={reduce_units})")
        return None
    # Residual floor: never trim the position below ``min_lot`` (keep a survivor).
    room = held - max(0, min_lot)
    if room <= 0:
        print(f"[REDUCE] {instrument} at floor (held={held} ≤ min_lot={min_lot})")
        return None
    if reduce_units > room:
        # REDUCE_ONLY would be cancelled by OANDA; clamp rather than fail.
        print(f"[REDUCE] Clamping {reduce_units} to {room} (keep ≥ {min_lot}u) for {instrument}")
        reduce_units = room

    orders_mod = importlib.import_module("oandapyV20.endpoints.orders")
    payload = {
        "order": {
            "type": "MARKET",
            "instrument": instrument,
            "units": str(sign * reduce_units),
            "positionFill": "REDUCE_ONLY",
        }
    }
    try:
        resp = _client.request(orders_mod.OrderCreate(_acct, payload))
    except Exception as e:
        print(f"[REDUCE ERROR] {e}")
        return None

    if "orderFillTransaction" in resp:
        fill = resp["orderFillTransaction"]
        print(
            f"[REDUCE] Trimmed {instrument} by {reduce_units} units "
            f"(held {held} → {held - reduce_units}) @ {fill.get('price')}"
        )
        return fill
    if "orderCancelTransaction" in resp:
        cancel = resp["orderCancelTransaction"]
        print(f"[REDUCE] Order cancelled {instrument}: {cancel.get('reason')}")
        return None
    print(f"[REDUCE] Unexpected response keys: {list(resp.keys())}")
    return None


# --------------------------
# Entry-Anchored Scale-Out Targets
# --------------------------
# The ladder is anchored to the ENTRY price and scaled by the frozen initial
# TP distance (tp0): rung k sits at entry ± k·tp0·pip for k = 0.5,1,2, so every
# rung is on the profit side by construction. Owner ruling: three rungs at
# ×0.5/×1/×2 (each 1/3) — the broker TP rides the FARTHEST rung (×2).
# The prior MC-quantile bands were absolute prices measured from a 00:00 UTC
# snapshot — a different frame from SL/TP — and drifted with the day, so they
# are no longer used (legacy kept below for traceability).

SCALE_OUT_LADDER_K = (0.5, 1, 2)
SCALE_OUT_FRACTIONS = (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)


def scale_out_targets(
    entry: float, tp0_pips: float, side: str, pip: float
) -> list[tuple[float, float]]:
    """Entry-anchored scale-out ladder → [(target_price, fraction_to_close), ...].

    Targets are frozen at ``entry`` as multiples of the initial TP distance
    (``tp0_pips``): rung k = ``entry ± k·tp0_pips·pip`` for k = 0.5,1,2, each
    closing 1/3. BUY ladders up, SELL ladders down. Returns an empty ladder
    when ``tp0_pips`` / ``pip`` are not positive, so callers must tolerate an
    empty result.
    """
    if tp0_pips is None or pip is None or tp0_pips <= 0 or pip <= 0:
        return []
    sign = 1.0 if str(side).upper() in ("BUY", "LONG") else -1.0
    return [
        (entry + sign * k * tp0_pips * pip, frac)
        for k, frac in zip(SCALE_OUT_LADDER_K, SCALE_OUT_FRACTIONS)
    ]


# --------------------------
# Legacy MC-quantile helpers (superseded by the entry-anchored ladder above;
# retained for traceability of the prior approach — not used in pricing).
# --------------------------
SCALE_OUT_HALF_Q = 0.80
SCALE_OUT_REST_Q = 0.95
SCALE_OUT_HALF_FRAC = 0.5


def _interp_quantile(quantiles: dict, q: float) -> float | None:
    """Price at quantile ``q`` from a possibly-sparse quantile dict."""
    if not isinstance(quantiles, dict) or not quantiles:
        return None
    points = []
    for k, v in quantiles.items():
        try:
            points.append((float(k), float(v)))
        except (TypeError, ValueError):
            continue
    if not points:
        return None
    points.sort()
    if q <= points[0][0]:
        return points[0][1]
    if q >= points[-1][0]:
        return points[-1][1]
    for (q0, p0), (q1, p1) in zip(points, points[1:]):
        if q0 <= q <= q1:
            if q1 == q0:
                return p0
            return p0 + (p1 - p0) * (q - q0) / (q1 - q0)
    return None


def forex_market_closed():
    now = datetime.now(ZoneInfo("Europe/London"))
    wd = now.weekday()

    return (
        wd == 5 or (wd == 6 and now.hour < 21) or (wd == 4 and now.hour >= 21)  # Saturday and Sunday before open  # Friday after close
    )
