"""
Paper trading / forward-testing engine -- the review's #1 priority.

Every backtest number elsewhere in this project (in-sample, out-of-sample,
walk-forward) is fit to history the strategy design already had access to
when it was built or tuned. This module is different: it opens a
hypothetical ("paper") position the day a live BUY signal actually fires,
and only ever grades it against price data that did not exist yet at that
moment. That is the one kind of evidence no backtest, however carefully
split, can fabricate.

This does NOT place real orders -- consistent with the rest of this
project, it is notify-only. It answers "if I had actually followed every
signal this system gave me, what would have happened?" using real,
subsequently-observed prices.

Also implements the "automated exit engine" the review asked for, in the
only form that fits a notify-only system: automatic daily EVALUATION of
open positions against stop-loss / target / time-based exit / a basic
trailing stop, surfaced as an alert -- not an automatically placed order.
"""
import json
import os
import uuid
from datetime import datetime

import config
import data_fetcher

LEDGER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "paper_trades.json")


def _load() -> list:
    if not os.path.exists(LEDGER_FILE):
        return []
    try:
        with open(LEDGER_FILE) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def _save(positions: list) -> None:
    with open(LEDGER_FILE, "w") as f:
        json.dump(positions, f, indent=2, default=str)


def load_positions() -> list:
    return _load()


def open_positions_only(positions: list = None) -> list:
    positions = positions if positions is not None else _load()
    return [p for p in positions if p["status"] == "open"]


def _initial_risk(position: dict) -> float:
    return position["entry_price"] - position["initial_stop"]


def open_new_positions(signals: list, positions: list = None) -> tuple:
    """
    Opens a new paper position for every BUY signal whose symbol doesn't
    already have an open paper position (one position per symbol at a time
    -- this mirrors the position-sizer's own one-entry-per-symbol
    assumption elsewhere in this project). Returns (positions, opened).
    """
    positions = positions if positions is not None else _load()
    open_symbols = {p["symbol"] for p in open_positions_only(positions)}

    opened = []
    for sig in signals:
        if sig.get("signal") != "BUY":
            continue
        if sig["symbol"] in open_symbols:
            continue
        if not sig.get("stop_loss") or not sig.get("target"):
            continue

        qty = 0
        if sig.get("sizing"):
            qty = sig["sizing"].get("qty", 0)

        position = {
            "id": str(uuid.uuid4())[:8],
            "symbol": sig["symbol"],
            "status": "open",
            "entry_date": sig["date"],
            "entry_price": sig["close"],
            "initial_stop": sig["stop_loss"],
            "current_stop": sig["stop_loss"],
            "target": sig["target"],
            "qty": qty,
            "confidence": sig.get("confidence"),
            "trailing_activated": False,
            "days_held": 0,
            "exit_date": None,
            "exit_price": None,
            "exit_reason": None,
            "pnl": None,
            "return_pct": None,
        }
        positions.append(position)
        open_symbols.add(sig["symbol"])
        opened.append(position)

    return positions, opened


def evaluate_exits(positions: list = None) -> tuple:
    """
    Re-fetches fresh price history for every symbol with an open paper
    position, and for each: applies the trailing-stop ratchet (if the
    unrealized move has cleared the activation threshold), then checks
    stop-loss / target / max-holding-days, in that order, using the SAME
    convention as backtester.py (stop takes priority if both would have
    been hit the same day, since a gap-down through both is more
    realistically a stop-out). Returns (positions, exit_events).

    This is the "automated exit engine": it evaluates automatically every
    time it's called (intended to be once per day from daily_pipeline.py)
    -- it does not place an order, since this project is notify-only, but
    it does close the paper position and report the exit so the forward
    track record stays accurate without manual bookkeeping.
    """
    positions = positions if positions is not None else _load()
    open_syms = [p["symbol"] for p in open_positions_only(positions)]
    exit_events = []

    if not open_syms:
        return positions, exit_events

    raw_data, _ = data_fetcher.fetch_watchlist_history(watchlist=open_syms, lookback_days=10)

    p = config.PAPER_TRADING_PARAMS
    for position in positions:
        if position["status"] != "open":
            continue
        df = raw_data.get(position["symbol"])
        if df is None or df.empty:
            continue

        today = df.iloc[-1]
        position["days_held"] += 1

        initial_risk = _initial_risk(position)
        if initial_risk > 0:
            unrealized_r = (float(today["high"]) - position["entry_price"]) / initial_risk
            if not position["trailing_activated"] and unrealized_r >= p["trailing_activation_r"]:
                new_stop = position["entry_price"] + p["trailing_lock_r"] * initial_risk
                if new_stop > position["current_stop"]:
                    position["current_stop"] = round(new_stop, 2)
                    position["trailing_activated"] = True

        low, high, close = float(today["low"]), float(today["high"]), float(today["close"])
        exit_price, exit_reason = None, None

        if low <= position["current_stop"]:
            exit_price = position["current_stop"]
            exit_reason = "trailing_stop" if position["trailing_activated"] else "stop_loss"
        elif high >= position["target"]:
            exit_price = position["target"]
            exit_reason = "target"
        elif position["days_held"] >= p["max_holding_days"]:
            exit_price = close
            exit_reason = "time_exit"

        if exit_price is not None:
            pnl = (exit_price - position["entry_price"]) * max(position["qty"], 1)
            return_pct = (exit_price - position["entry_price"]) / position["entry_price"] * 100
            position.update({
                "status": "closed",
                "exit_date": str(today["date"].date()) if hasattr(today["date"], "date") else str(today["date"]),
                "exit_price": round(exit_price, 2),
                "exit_reason": exit_reason,
                "pnl": round(pnl, 2),
                "return_pct": round(return_pct, 2),
            })
            exit_events.append(dict(position))

    return positions, exit_events


def update(signals: list) -> dict:
    """
    Single entry point for daily_pipeline.py: evaluates exits on existing
    open positions first (using today's fresh data), then opens new
    positions for today's BUY signals. Persists to disk. Returns a summary
    dict with exit_events and opened for the caller to fold into the
    Telegram notification.
    """
    if not config.PAPER_TRADING_PARAMS.get("enabled", True):
        return {"exit_events": [], "opened": []}

    positions = _load()
    positions, exit_events = evaluate_exits(positions)
    positions, opened = open_new_positions(signals, positions)
    _save(positions)
    return {"exit_events": exit_events, "opened": opened}


def monthly_report(positions: list = None) -> dict:
    """
    Aggregates CLOSED paper trades by exit month. Returns
    {"by_month": {"YYYY-MM": {...}}, "overall": {...}}. This is the forward
    track record itself -- the number that actually answers "is this
    working", as opposed to any backtest.
    """
    positions = positions if positions is not None else _load()
    closed = [p for p in positions if p["status"] == "closed"]

    by_month = {}
    for p in closed:
        month = str(p["exit_date"])[:7]
        by_month.setdefault(month, []).append(p)

    def _stats(trades: list) -> dict:
        if not trades:
            return {"trades": 0}
        wins = [t for t in trades if t["pnl"] > 0]
        return {
            "trades": len(trades),
            "win_rate_pct": round(len(wins) / len(trades) * 100, 1),
            "avg_return_pct": round(sum(t["return_pct"] for t in trades) / len(trades), 2),
            "total_pnl": round(sum(t["pnl"] for t in trades), 2),
        }

    result = {"by_month": {m: _stats(t) for m, t in sorted(by_month.items())}, "overall": _stats(closed)}
    result["open_positions"] = len(open_positions_only(positions))
    return result
