"""
One-off sanity check: sends a test message to confirm TELEGRAM_BOT_TOKEN /
TELEGRAM_CHAT_ID are set up correctly.

Run: python check_telegram.py
"""
import config
import telegram_notifier


def main():
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        raise SystemExit(
            "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set in .env -- "
            "see README section 3 for how to get them."
        )

    print("Sending test message...")
    ok = telegram_notifier.send_message(
        "✅ Test message from your swing-trading notifier -- if you can read "
        "this on Telegram, the bot is wired up correctly."
    )
    print("Sent successfully." if ok else "Failed -- see error above.")


if __name__ == "__main__":
    main()
