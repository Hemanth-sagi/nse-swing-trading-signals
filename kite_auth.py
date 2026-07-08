"""
Zerodha Kite Connect access tokens expire daily (~8:30 PM IST). This script
walks you through the login flow each morning to generate a fresh token.

Run: python kite_auth.py
It will print a login URL. Open it, log in, and you'll be redirected to your
app's redirect URL with a `request_token` in the query string. Paste that
back in when prompted. The script then saves the day's access token to disk
(token_store.py) so main.py / daily_pipeline.py can pick it up automatically
for the rest of the day -- including from a cron job -- with no further
manual step or env var export needed.

This step CANNOT be fully unattended without either a local server to catch
the redirect automatically, or auto_kite_auth.py (TOTP-based auto-login,
requires storing your Zerodha password + TOTP secret -- see its docstring).
For a personal notify-only system, doing this manually each morning takes
about 20 seconds and is the simplest reliable option.
"""
from kiteconnect import KiteConnect
import config
import token_store


def main():
    if not config.KITE_API_KEY or not config.KITE_API_SECRET:
        raise SystemExit(
            "Set KITE_API_KEY and KITE_API_SECRET environment variables first."
        )

    kite = KiteConnect(api_key=config.KITE_API_KEY)
    print("Login URL:\n", kite.login_url())
    print(
        "\nOpen the URL above, log in, and copy the 'request_token' value "
        "from the redirect URL's query string."
    )
    request_token = input("Paste request_token here: ").strip()

    data = kite.generate_session(request_token, api_secret=config.KITE_API_SECRET)
    access_token = data["access_token"]

    token_store.save_token(access_token)

    print("\nAccess token for today saved to disk (.kite_access_token).")
    print(
        "main.py / daily_pipeline.py will pick it up automatically for the "
        "rest of today -- no need to export it manually. If you'd rather "
        "keep it in .env instead, that also works:\n"
        f'  KITE_ACCESS_TOKEN={access_token}'
    )


if __name__ == "__main__":
    main()
