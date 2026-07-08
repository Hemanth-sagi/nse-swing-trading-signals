"""
Market regime detection: is the broad market (Nifty 50 index) in a genuine
long-term uptrend, or not?

Why this exists: the out-of-sample check on strategy_meanreversion.py showed
a strong TRAIN result (Sharpe 1.22, +60% return) completely flip on TEST
(Sharpe -0.89, -16% return). That flip happened in the same window where the
Nifty 50 benchmark's own return fell from +96% (TRAIN) to +7% (TEST) -- the
broader market itself shifted from a multi-year bull run into a flat/choppy
period. Mean-reversion's "buy the dip, the (longer-term) uptrend will
resume" logic implicitly assumes that longer-term uptrend is real. When the
broader market stops trending, the same rule buys dips that don't bounce.

This module fetches the Nifty 50 index's own price history and classifies
each day as "bull" (index closes above its own long-term SMA) or not, so a
strategy can gate entries on the regime instead of assuming one uptrend fits
every period. The SMA is backward-looking only (day i only sees days <= i),
so this is safe to use walk-forward in a backtest with no lookahead.
"""
import pandas as pd

import config
import data_fetcher


def fetch_index_history(lookback_days: int = None) -> pd.DataFrame:
    """
    Fetches the Nifty 50 index's own raw OHLCV history via Kite Connect.
    Returns an empty DataFrame (rather than raising) if the fetch fails for
    any reason, so callers can fail open/gracefully. Split out from
    fetch_regime_series() so other modules that also need the index's raw
    prices (relative_strength.py, portfolio_risk.py, volatility_targeting.py)
    can reuse the SAME fetch in a single run instead of each hitting Kite
    separately -- see main.py's _prepare_regime().
    """
    symbol = config.REGIME_PARAMS["index_symbol"]
    try:
        kite = data_fetcher.get_kite_client()
        instrument_map = data_fetcher._build_instrument_map(kite)
        df = data_fetcher.fetch_history(symbol, kite, instrument_map, lookback_days=lookback_days)
    except Exception as e:
        print(f"[warn] failed to fetch index ({symbol}): {e}")
        return pd.DataFrame()

    if df.empty:
        print(f"[warn] no data returned for index ({symbol})")
    return df


def fetch_regime_series(lookback_days: int = None) -> pd.Series:
    """
    Fetches the Nifty 50 index's own history and returns a bull/not-bull
    Series indexed by date. Fails open (returns an empty Series, which
    is_bull() treats as "don't block signals") rather than crashing a
    backtest or live run if the index can't be fetched for any reason.
    """
    df = fetch_index_history(lookback_days=lookback_days)
    if df.empty:
        return pd.Series(dtype=bool)
    return build_regime_series(df)


def build_regime_series(index_df: pd.DataFrame) -> pd.Series:
    """
    index_df: DataFrame with 'date' and 'close' columns (index's own OHLCV).
    Returns a pd.Series indexed by normalized date, True where the index
    closed above its own long-term SMA (bull regime), False otherwise.
    Rows before the SMA has enough history to compute are dropped.
    """
    period = config.REGIME_PARAMS["sma_period"]
    df = index_df.copy()
    df["sma_regime"] = df["close"].rolling(period, min_periods=period).mean()
    df["is_bull"] = df["close"] > df["sma_regime"]
    df = df.dropna(subset=["sma_regime"])
    return pd.Series(df["is_bull"].values, index=pd.to_datetime(df["date"]).dt.normalize())


def is_bull(regime_series: pd.Series, date) -> bool:
    """
    Looks up the regime as of `date` (never looks forward -- uses the most
    recent available prior/same-day value). If regime data is unavailable
    entirely, fails OPEN (returns True, i.e. doesn't block signals) so a
    fetch failure degrades gracefully rather than silently muting every
    signal. If regime data exists but doesn't yet cover `date` (too early),
    fails CLOSED (returns False) -- be conservative before we actually know
    the regime, rather than assume bullish.
    """
    if regime_series is None or regime_series.empty:
        return True
    d = pd.Timestamp(date).normalize()
    prior = regime_series.loc[:d]
    if prior.empty:
        return False
    return bool(prior.iloc[-1])
