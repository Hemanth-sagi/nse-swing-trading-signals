"""
Persistent local dashboard. Run this once and leave it running, then open
http://localhost:5001 anytime in your browser to see current holdings,
unrealized P&L, and realized P&L -- no need to run a script and read
terminal output every time.

Run: python dashboard_server.py
Needs today's Kite access token already set (kite_auth.py). If the token is
stale/missing, the page will say so rather than crashing.

To have this start automatically at login and keep running in the
background (so http://localhost:5001 is always available without you
manually starting anything), see the launchd setup in the README / ask
the assistant that built this for the plist file.
"""
from flask import Flask

import config
import data_fetcher
import trade_ledger

app = Flask(__name__)

PAGE_STYLE = """
<style>
body { font-family: -apple-system, sans-serif; max-width: 900px; margin: 40px auto; padding: 0 20px; color:#1a1a1a; }
h1 { font-size: 20px; }
table { border-collapse: collapse; width: 100%; margin: 16px 0; }
th, td { text-align: right; padding: 6px 10px; border-bottom: 1px solid #eee; font-size: 14px; }
th:first-child, td:first-child { text-align: left; }
tr.total td { font-weight: 600; border-top: 2px solid #333; }
.pnl-pos { color: #0a7d32; }
.pnl-neg { color: #c62828; }
.note { color: #666; font-size: 13px; margin-top: 24px; }
.error { background: #fdecea; color: #c62828; padding: 12px 16px; border-radius: 6px; }
</style>
"""


def _pnl_class(v):
    return "pnl-pos" if v >= 0 else "pnl-neg"


def render_dashboard() -> str:
    if not config.KITE_API_KEY or not config.KITE_ACCESS_TOKEN:
        return (
            f"<html><head>{PAGE_STYLE}</head><body><h1>Investment dashboard</h1>"
            "<div class='error'>No Kite access token set. Run "
            "<code>python kite_auth.py</code> this morning first, then reload this page.</div>"
            "</body></html>"
        )

    try:
        kite = data_fetcher.get_kite_client()
        trade_ledger.append_new_trades(kite)
        holdings = kite.holdings()
    except Exception as e:
        return (
            f"<html><head>{PAGE_STYLE}</head><body><h1>Investment dashboard</h1>"
            f"<div class='error'>Could not reach Kite: {e}<br>Your access token may have "
            "expired -- run <code>python kite_auth.py</code> again, then reload.</div>"
            "</body></html>"
        )

    holdings_rows = ""
    total_invested = total_current = 0.0
    for h in holdings:
        qty, avg, last = h["quantity"], h["average_price"], h["last_price"]
        invested, current = qty * avg, qty * last
        pnl = current - invested
        pnl_pct = (pnl / invested * 100) if invested else 0.0
        total_invested += invested
        total_current += current
        holdings_rows += (
            f"<tr><td>{h['tradingsymbol']}</td><td>{qty}</td><td>{avg:.2f}</td><td>{last:.2f}</td>"
            f"<td>{invested:.2f}</td><td>{current:.2f}</td>"
            f"<td class='{_pnl_class(pnl)}'>{pnl:+.2f}</td><td class='{_pnl_class(pnl)}'>{pnl_pct:+.1f}%</td></tr>"
        )
    total_unrealized = total_current - total_invested
    total_pct = (total_unrealized / total_invested * 100) if total_invested else 0.0

    ledger = trade_ledger.load_ledger()
    pnl_report = trade_ledger.compute_realized_pnl(ledger)
    closed_rows = ""
    for c in pnl_report["closed_trades"]:
        closed_rows += (
            f"<tr><td>{c['symbol']}</td><td>{c['quantity']}</td><td>{c['buy_price']:.2f}</td>"
            f"<td>{c['sell_price']:.2f}</td><td class='{_pnl_class(c['pnl'])}'>{c['pnl']:+.2f}</td></tr>"
        )
    if not closed_rows:
        closed_rows = "<tr><td colspan='5' style='text-align:center;color:#999'>No closed trades yet</td></tr>"

    overall = total_unrealized + pnl_report["total_realized_pnl"]

    return f"""
    <html>
    <head><meta http-equiv="refresh" content="60">{PAGE_STYLE}</head>
    <body>
        <h1>Investment dashboard</h1>
        <h3>Current holdings (unrealized P&amp;L, live)</h3>
        <table>
            <tr><th>Symbol</th><th>Qty</th><th>Avg</th><th>Last</th><th>Invested</th><th>Current</th><th>P&amp;L</th><th>P&amp;L %</th></tr>
            {holdings_rows or "<tr><td colspan='8' style='text-align:center;color:#999'>No current holdings</td></tr>"}
            <tr class="total"><td>Total</td><td></td><td></td><td></td><td>{total_invested:.2f}</td><td>{total_current:.2f}</td>
                <td class="{_pnl_class(total_unrealized)}">{total_unrealized:+.2f}</td><td class="{_pnl_class(total_unrealized)}">{total_pct:+.1f}%</td></tr>
        </table>

        <h3>Realized P&amp;L (closed round trips)</h3>
        <table>
            <tr><th>Symbol</th><th>Qty</th><th>Buy</th><th>Sell</th><th>P&amp;L</th></tr>
            {closed_rows}
            <tr class="total"><td colspan="4">Total realized</td><td class="{_pnl_class(pnl_report['total_realized_pnl'])}">{pnl_report['total_realized_pnl']:+.2f}</td></tr>
        </table>

        <h2>Overall P&amp;L: <span class="{_pnl_class(overall)}">{overall:+.2f}</span></h2>

        <p class="note">Auto-refreshes every 60s. Realized P&amp;L only reflects trades logged
        since this system started tracking them (Kite's API doesn't expose historical fills
        beyond today).</p>
    </body>
    </html>
    """


@app.route("/")
def index():
    return render_dashboard()


if __name__ == "__main__":
    print("Dashboard running at http://localhost:5001 -- leave this running and open that URL anytime.")
    app.run(host="127.0.0.1", port=5001, debug=False)
