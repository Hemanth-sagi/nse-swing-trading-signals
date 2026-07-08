"""
Builds a local, append-only ledger of every executed trade fill, since Kite
Connect only exposes TODAY's trades via kite.trades() -- there's no simple
API to pull historical fills from previous days. Run dashboard.py regularly
(ideally daily) so no day's fills get missed; a day you skip is a day of
trade history this system can never recover, because Kite itself doesn't
retain it for us to re-fetch later.

Used to compute REALIZED P&L (completed buy+sell round trips) via FIFO
matching. Kite's holdings() API already gives you UNREALIZED P&L for stocks
you're still holding -- this module is specifically for gains/losses you've
already locked in by selling.
"""
import json
import os
from datetime import datetime

LEDGER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trades_ledger.json")


def _load() -> list:
    if not os.path.exists(LEDGER_FILE):
        return []
    try:
        with open(LEDGER_FILE) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def _save(ledger: list) -> None:
    with open(LEDGER_FILE, "w") as f:
        json.dump(ledger, f, indent=2, default=str)


def append_new_trades(kite) -> int:
    """
    Fetches today's fills from Kite and appends any not already logged
    (deduplicated by trade_id). Returns how many new trades were added.
    """
    ledger = _load()
    known_ids = {t["trade_id"] for t in ledger}

    try:
        todays_trades = kite.trades()
    except Exception as e:
        print(f"[warn] could not fetch today's trades: {e}")
        return 0

    added = 0
    for t in todays_trades:
        trade_id = str(t.get("trade_id"))
        if trade_id in known_ids:
            continue
        ledger.append({
            "trade_id": trade_id,
            "order_id": t.get("order_id"),
            "symbol": t.get("tradingsymbol"),
            "transaction_type": t.get("transaction_type"),
            "quantity": t.get("quantity"),
            "price": t.get("average_price"),
            "trade_date": str(t.get("fill_timestamp") or t.get("order_timestamp") or datetime.now()),
            "logged_at": datetime.now().isoformat(),
        })
        added += 1

    if added:
        _save(ledger)
    return added


def load_ledger() -> list:
    return _load()


def compute_realized_pnl(ledger: list = None) -> dict:
    """
    FIFO-matches BUY/SELL fills per symbol. Returns:
      {"closed_trades": [...], "total_realized_pnl": float, "open_lots": {symbol: qty}}

    Note: this is an approximation from logged fills only -- it does not
    account for corporate actions (splits/bonuses/demergers) and is only as
    complete as how consistently dashboard.py has been run since you started
    (if you already held shares bought before this system existed, those
    won't be in the ledger and will show as "sell exceeds logged history").
    """
    ledger = ledger if ledger is not None else _load()
    by_symbol = {}
    for t in sorted(ledger, key=lambda x: x["trade_date"]):
        by_symbol.setdefault(t["symbol"], []).append(t)

    closed_trades = []
    total_realized = 0.0
    open_lots = {}

    for symbol, trades in by_symbol.items():
        queue = []  # open buy lots for this symbol: [[qty, price], ...], FIFO
        for t in trades:
            qty = float(t["quantity"])
            price = float(t["price"])
            if t["transaction_type"] == "BUY":
                queue.append([qty, price])
            elif t["transaction_type"] == "SELL":
                remaining = qty
                while remaining > 0 and queue:
                    lot_qty, lot_price = queue[0]
                    matched = min(lot_qty, remaining)
                    pnl = (price - lot_price) * matched
                    total_realized += pnl
                    closed_trades.append({
                        "symbol": symbol,
                        "quantity": matched,
                        "buy_price": lot_price,
                        "sell_price": price,
                        "pnl": round(pnl, 2),
                    })
                    lot_qty -= matched
                    remaining -= matched
                    if lot_qty <= 0:
                        queue.pop(0)
                    else:
                        queue[0][0] = lot_qty
                if remaining > 0:
                    print(
                        f"[warn] {symbol}: sell quantity exceeds logged buy history by "
                        f"{remaining} -- ledger may be incomplete (e.g. you held shares "
                        "before this system started logging)."
                    )
        if queue:
            open_lots[symbol] = sum(q for q, _ in queue)

    return {
        "closed_trades": closed_trades,
        "total_realized_pnl": round(total_realized, 2),
        "open_lots": open_lots,
    }
