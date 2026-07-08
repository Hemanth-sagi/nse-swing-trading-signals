"""
Fetches historical daily OHLCV data for a watchlist of NSE symbols via
Kite Connect (official exchange data). Requires today's KITE_ACCESS_TOKEN --
run `python kite_auth.py` each morning before running main.py/daily_pipeline.py.
"""
from datetime import datetime, timedelta
import pandas as pd
from kiteconnect import KiteConnect

import config


def get_kite_client() -> KiteConnect:
    """
    Builds a fresh KiteConnect client using the current access token.

    Re-reads the on-disk token (token_store.py) EVERY call, rather than
    trusting config.KITE_ACCESS_TOKEN, which is only set once when config.py
    is first imported. That distinction doesn't matter for one-shot scripts
    (main.py/daily_pipeline.py) since they get a fresh process and a fresh
    config import every run anyway -- but it matters a lot for a
    long-running process like dashboard_server.py, which imports config.py
    once at startup and would otherwise keep using whatever token existed
    at that moment for its entire run, even after kite_auth.py writes a
    fresh one later the same day. Re-checking disk here means the
    persistent dashboard picks up a same-day token refresh without needing
    to be restarted.
    """
    api_key = config.KITE_API_KEY
    access_token = config.KITE_ACCESS_TOKEN

    try:
        import token_store
        fresh_token = token_store.load_token()
        if fresh_token:
            access_token = fresh_token
    except Exception:
        pass  # fall back to whatever config.py already loaded

    if not api_key or not access_token:
        raise RuntimeError(
            "KITE_API_KEY / KITE_ACCESS_TOKEN not set. Run kite_auth.py first "
            "(access tokens expire daily, ~8:30 PM IST)."
        )
    kite = KiteConnect(api_key=api_key)
    kite.set_access_token(access_token)
    return kite


def _build_instrument_map(kite: KiteConnect) -> dict:
    """Maps NSE trading symbol -> instrument_token. Cached per run."""
    instruments = kite.instruments("NSE")
    return {row["tradingsymbol"]: row["instrument_token"] for row in instruments}


def fetch_history(symbol: str, kite: KiteConnect, instrument_map: dict,
                   lookback_days: int = None) -> pd.DataFrame:
    """
    Returns a DataFrame with columns: date, open, high, low, close, volume
    for the given NSE trading symbol.
    """
    lookback_days = lookback_days or config.STRATEGY_PARAMS["lookback_days"]
    token = instrument_map.get(symbol)
    if token is None:
        raise ValueError(f"Symbol '{symbol}' not found on NSE instrument list.")

    to_date = datetime.now()
    from_date = to_date - timedelta(days=lookback_days)

    candles = kite.historical_data(
        instrument_token=token,
        from_date=from_date,
        to_date=to_date,
        interval="day",
    )
    df = pd.DataFrame(candles)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["date"]).dt.tz_localize(None)
    return df[["date", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


def fetch_watchlist_history(watchlist=None, lookback_days: int = None) -> tuple:
    """
    Returns ({symbol: DataFrame}, instrument_map) for every symbol in the
    watchlist. Skips (and reports) any symbol that fails to fetch, rather
    than crashing the whole run. instrument_map is returned too so callers
    (e.g. telegram_notifier) can build direct Kite chart links without a
    second API round-trip.

    lookback_days: defaults to config.STRATEGY_PARAMS['lookback_days'] (the
    short window used for live signal generation). Backtesting callers
    should pass config.STRATEGY_PARAMS['backtest_lookback_days'] instead --
    Kite's day-interval API supports up to 2000 days per request.
    """
    watchlist = watchlist or config.WATCHLIST
    kite = get_kite_client()
    instrument_map = _build_instrument_map(kite)

    results = {}
    for symbol in watchlist:
        try:
            df = fetch_history(symbol, kite, instrument_map, lookback_days=lookback_days)
            if not df.empty:
                results[symbol] = df
            else:
                print(f"[warn] no data returned for {symbol}")
        except Exception as e:
            print(f"[warn] failed to fetch {symbol}: {e}")
    return results, instrument_map


def kite_chart_url(symbol: str, instrument_map: dict) -> str:
    """Direct link to this stock's chart on Kite web (Buy/Sell buttons right there)."""
    token = instrument_map.get(symbol)
    if token is None:
        return None
    return f"https://kite.zerodha.com/chart/ext/tvc/NSE/{symbol}/{token}"
