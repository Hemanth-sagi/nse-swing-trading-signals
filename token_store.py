"""
Persists the day's Kite access token to a local file so that a separately
invoked process (e.g. a cron job) can read it without the environment
variable still being set from an earlier interactive shell.

Treat this file like a password -- for the rest of the day it was issued,
it grants full API access to your Zerodha trading account. It's written
with owner-only read/write permissions; don't relax that, and don't sync
this folder to cloud storage or commit it to git (add it to .gitignore).
"""
import os
import stat

TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".kite_access_token")


def save_token(token: str) -> None:
    with open(TOKEN_FILE, "w") as f:
        f.write(token.strip())
    try:
        os.chmod(TOKEN_FILE, stat.S_IRUSR | stat.S_IWUSR)  # 600
    except OSError:
        pass  # best-effort on platforms where chmod semantics differ (e.g. Windows)


def load_token() -> str:
    if not os.path.exists(TOKEN_FILE):
        return ""
    with open(TOKEN_FILE) as f:
        return f.read().strip()
