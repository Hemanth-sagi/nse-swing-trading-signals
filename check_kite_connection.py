"""
One-off sanity check: confirms KITE_API_KEY / KITE_ACCESS_TOKEN are valid and
that the account can read profile, margins, and holdings. Doesn't place any
orders or modify anything -- read-only.

Run: python check_kite_connection.py
"""
from kiteconnect import KiteConnect
import config


def main():
    if not config.KITE_API_KEY or not config.KITE_ACCESS_TOKEN:
        raise SystemExit(
            "KITE_API_KEY / KITE_ACCESS_TOKEN not set in .env -- run kite_auth.py first."
        )

    kite = KiteConnect(api_key=config.KITE_API_KEY)
    kite.set_access_token(config.KITE_ACCESS_TOKEN)

    print("Checking connection...\n")

    try:
        profile = kite.profile()
        print(f"Logged in as: {profile.get('user_name')} ({profile.get('user_id')})")
    except Exception as e:
        print(f"[FAIL] profile() -- {e}")
        return

    try:
        margins = kite.margins()
        equity = margins.get("equity", {})
        available = equity.get("available", {}).get("cash")
        print(f"Available cash (equity segment): {available}")
    except Exception as e:
        print(f"[FAIL] margins() -- {e}")

    try:
        holdings = kite.holdings()
        print(f"Holdings: {len(holdings)} stock(s) currently held")
        for h in holdings[:5]:
            print(f"  {h['tradingsymbol']}: qty={h['quantity']} avg_price={h['average_price']} last_price={h['last_price']}")
        if len(holdings) > 5:
            print(f"  ... and {len(holdings) - 5} more")
    except Exception as e:
        print(f"[FAIL] holdings() -- {e}")

    try:
        orders = kite.orders()
        print(f"\nOrders today: {len(orders)}")
    except Exception as e:
        print(f"[FAIL] orders() -- {e}")

    print("\nIf all sections above printed without [FAIL], your Kite connection is fully working.")


if __name__ == "__main__":
    main()
