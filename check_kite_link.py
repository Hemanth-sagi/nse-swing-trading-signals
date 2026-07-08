"""
One-off sanity check: builds a Kite chart deep link for one symbol and sends
it to your Telegram, so you can tap it and confirm it opens the right stock.

Run: python check_kite_link.py [SYMBOL]
Defaults to RELIANCE if no symbol given.
"""
import sys

import data_fetcher
import telegram_notifier


def main():
    symbol = sys.argv[1].upper() if len(sys.argv) > 1 else "RELIANCE"

    print(f"Fetching Kite instrument map to find {symbol}'s token...")
    kite = data_fetcher.get_kite_client()
    instrument_map = data_fetcher._build_instrument_map(kite)

    url = data_fetcher.kite_chart_url(symbol, instrument_map)
    if url is None:
        raise SystemExit(f"'{symbol}' not found on NSE instrument list -- check the symbol spelling.")

    print(f"Link: {url}")
    msg = f"🔗 Test link -- tap to open *{symbol}* in Kite:\n[Open {symbol} in Kite]({url})"
    ok = telegram_notifier.send_message(msg)
    print("Sent to Telegram -- check your phone and tap it." if ok else "Failed to send -- see error above.")


if __name__ == "__main__":
    main()
