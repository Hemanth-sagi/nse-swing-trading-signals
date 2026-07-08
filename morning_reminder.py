"""
Simple Telegram nudge, meant to run on its own cron schedule (separate from
daily_pipeline.py) each weekday morning -- reminds you to do the one manual
step nothing in this project automates: logging into Kite and refreshing
today's access token.

This does NOT run kite_auth.py for you, does NOT open a browser, and does
NOT capture the request_token automatically -- by design (see kite_auth.py
and auto_kite_auth.py's docstrings for why full automation of the login
step means storing your Zerodha password/TOTP secret on this machine,
a tradeoff this project deliberately leaves up to you rather than deciding
for you). This script only sends a plain reminder message.

Run: python morning_reminder.py
Intended to be scheduled separately from daily_pipeline.py, earlier in the
morning (e.g. 9:00 AM IST, around market pre-open) so you have the whole
day to act on it before the 3:45 PM scan needs a fresh token.
"""
import telegram_notifier

MESSAGE = (
    "☀️ Good morning -- run `python kite_auth.py` now to refresh "
    "today's Kite access token.\n\n"
    "Steps: run the script, open the login URL it prints, log in, copy the "
    "`request_token` from the redirect URL's address bar, paste it back "
    "into the terminal.\n\n"
    "This needs to be done before today's 3:45 PM scan (daily_pipeline.py) "
    "runs, or it'll just tell you the token's stale instead of scanning."
)


def main() -> None:
    sent = telegram_notifier.send_message(MESSAGE)
    print("Reminder sent." if sent else "Reminder not sent (see warnings above).")


if __name__ == "__main__":
    main()
