"""
Console dashboard: current holdings with live unrealized P&L (from Kite),
plus realized P&L from completed buy+sell round trips (from the local
trade ledger -- see trade_ledger.py for why that's needed).

Run: python dashboard.py
Needs today's Kite access token set -- run kite_auth.py first if you
haven't already today.

For best realized-P&L accuracy, run this regularly (ideally daily) so no
day's fills go unlogged -- Kite's API only exposes TODAY's trades, not a
full history, so this dashboard builds that history itself over time.
"""
import data_fetcher
import trade_ledger


def print_holdings(kite) -> tuple:
    holdings = kite.holdings()
    if not holdings:
        print("No current holdings.")
        return 0.0, 0.0

    print(f"\n{'Symbol':<12}{'Qty':>6}{'Avg Price':>12}{'Last Price':>12}{'Invested':>12}{'Current':>12}{'P&L':>12}{'P&L %':>8}")
    print("-" * 96)
    total_invested, total_current = 0.0, 0.0
    for h in holdings:
        qty = h["quantity"]
        avg = h["average_price"]
        last = h["last_price"]
        invested = qty * avg
        current = qty * last
        pnl = current - invested
        pnl_pct = (pnl / invested * 100) if invested else 0.0
        total_invested += invested
        total_current += current
        print(f"{h['tradingsymbol']:<12}{qty:>6}{avg:>12.2f}{last:>12.2f}{invested:>12.2f}{current:>12.2f}{pnl:>12.2f}{pnl_pct:>7.1f}%")

    print("-" * 96)
    total_pnl = total_current - total_invested
    total_pct = (total_pnl / total_invested * 100) if total_invested else 0.0
    print(f"{'TOTAL':<12}{'':>6}{'':>12}{'':>12}{total_invested:>12.2f}{total_current:>12.2f}{total_pnl:>12.2f}{total_pct:>7.1f}%")
    return total_invested, total_pnl


def print_realized(pnl_report: dict) -> None:
    closed = pnl_report["closed_trades"]
    print("\nRealized P&L (closed round trips, from logged trade history):")
    if not closed:
        print("  None yet -- fills in once you've bought AND sold something since you started logging.")
    else:
        for c in closed:
            sign = "+" if c["pnl"] >= 0 else ""
            print(f"  {c['symbol']:<12} qty={c['quantity']:<6} buy@{c['buy_price']:.2f} sell@{c['sell_price']:.2f}  P&L: {sign}{c['pnl']}")
    print(f"  Total realized P&L: {pnl_report['total_realized_pnl']}")


def main() -> None:
    kite = data_fetcher.get_kite_client()

    print("Logging today's trades to local ledger...")
    added = trade_ledger.append_new_trades(kite)
    print(f"  {added} new trade(s) logged.")

    print("\n=== Current Holdings (unrealized P&L, live from Kite) ===")
    total_invested, total_unrealized = print_holdings(kite)

    ledger = trade_ledger.load_ledger()
    pnl_report = trade_ledger.compute_realized_pnl(ledger)
    print_realized(pnl_report)

    overall = total_unrealized + pnl_report["total_realized_pnl"]
    print(f"\n=== Overall P&L (unrealized + realized): {round(overall, 2)} ===")
    print(
        "\nNote: realized P&L is only as complete as your logged trade history "
        "(trades_ledger.json in this folder). Run this dashboard regularly -- "
        "ideally daily -- so no day's fills are missed; Kite's API only exposes "
        "TODAY's trades, not historical ones."
    )


if __name__ == "__main__":
    main()
