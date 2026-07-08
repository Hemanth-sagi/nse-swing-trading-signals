"""
Automated Kite Connect login using your TOTP secret, so the daily pipeline
needs zero manual steps.

HOW TO GET YOUR TOTP SECRET:
When you first set up 2FA on Zerodha, the QR-code screen has a "can't scan
this?" / manual-entry option that shows a plain-text secret key -- that's
what pyotp needs. Save it at setup time; it's your only chance without
resetting 2FA again. If you already have 2FA on and never saved the
secret, you'll need to disable and re-enable it on Kite to get a fresh one.

SECURITY: this script uses your Zerodha user_id, password, and TOTP secret.
Store them as environment variables only, never hardcoded or committed.
Anything that can read these can log into your trading account -- keep
this machine as secure as you'd keep the account itself.

FRAGILITY: this drives Zerodha's login page through endpoints they didn't
publish for this purpose (Kite Connect's official API assumes a human
clicks through the login page once). It works as of mid-2026 but can break
without warning if Zerodha changes that flow. When it breaks, fall back to
running kite_auth.py manually and check whether the endpoints below have
moved.
"""
import time
from typing import Optional
from urllib.parse import urlparse, parse_qs

import pyotp
import requests
from kiteconnect import KiteConnect

import config

LOGIN_URL = "https://kite.zerodha.com/api/login"
TWOFA_URL = "https://kite.zerodha.com/api/twofa"
CONNECT_LOGIN_URL = "https://kite.zerodha.com/connect/login"


def _extract_request_token(url: str) -> Optional[str]:
    qs = parse_qs(urlparse(url).query)
    if "request_token" in qs:
        return qs["request_token"][0]
    return None


def auto_login(max_redirect_hops: int = 5) -> str:
    """
    Logs into Kite with user_id/password/TOTP and returns a request_token.
    Deliberately does NOT retry silently on failure -- silent retries
    against a login endpoint risk tripping account lockout/rate limits.
    """
    user_id = config.ZERODHA_USER_ID
    password = config.ZERODHA_PASSWORD
    totp_secret = config.ZERODHA_TOTP_SECRET
    api_key = config.KITE_API_KEY

    missing = [name for name, val in [
        ("ZERODHA_USER_ID", user_id), ("ZERODHA_PASSWORD", password),
        ("ZERODHA_TOTP_SECRET", totp_secret), ("KITE_API_KEY", api_key),
    ] if not val]
    if missing:
        raise RuntimeError(f"Missing environment variable(s): {', '.join(missing)}")

    session = requests.Session()

    # Step 1: primary login
    resp = session.post(LOGIN_URL, data={"user_id": user_id, "password": password}, timeout=15)
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("status") != "success":
        raise RuntimeError(f"Login step failed: {payload}")
    request_id = payload["data"]["request_id"]

    # Step 2: 2FA via TOTP
    totp_code = pyotp.TOTP(totp_secret).now()
    resp = session.post(TWOFA_URL, data={
        "user_id": user_id,
        "request_id": request_id,
        "twofa_value": totp_code,
        "twofa_type": "totp",
    }, timeout=15)
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("status") != "success":
        raise RuntimeError(
            f"2FA step failed: {payload}. If you've reset 2FA since saving "
            "ZERODHA_TOTP_SECRET, the secret is stale -- update it."
        )

    # Step 3: follow the Kite Connect login redirect chain to grab request_token
    url = f"{CONNECT_LOGIN_URL}?api_key={api_key}&v=3"
    for _ in range(max_redirect_hops):
        resp = session.get(url, allow_redirects=False, timeout=15)
        location = resp.headers.get("Location")
        if not location:
            break
        token = _extract_request_token(location)
        if token:
            return token
        url = location

    raise RuntimeError(
        "Could not find request_token in the redirect chain. Zerodha may "
        "have changed their login flow -- use kite_auth.py manually and "
        "check whether this script needs updating."
    )


def get_fresh_access_token() -> str:
    request_token = auto_login()
    kite = KiteConnect(api_key=config.KITE_API_KEY)
    data = kite.generate_session(request_token, api_secret=config.KITE_API_SECRET)
    return data["access_token"]


if __name__ == "__main__":
    print(get_fresh_access_token())
