"""
Technical indicator calculations, appended as columns to an OHLCV DataFrame.

Implemented directly with pandas/numpy rather than pandas_ta. pandas_ta
hasn't had a real release in years and its PyPI metadata is unreliable
across Python versions -- these formulas are standard and simple enough
that a direct implementation is more robust than fighting that dependency.
"""
import numpy as np
import pandas as pd

import config


def _sma(series: pd.Series, length: int) -> pd.Series:
    return series.rolling(window=length).mean()


def _ema(series: pd.Series, length: int) -> pd.Series:
    return series.ewm(span=length, adjust=False).mean()


def _rsi(series: pd.Series, length: int) -> pd.Series:
    """Wilder's RSI."""
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.where(avg_loss != 0, 100)  # no losses at all -> RSI 100
    return rsi


def _macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    ema_fast = _ema(series, fast)
    ema_slow = _ema(series, slow)
    macd_line = ema_fast - ema_slow
    signal_line = _ema(macd_line, signal)
    hist = macd_line - signal_line
    return macd_line, signal_line, hist


def _atr(high: pd.Series, low: pd.Series, close: pd.Series, length: int) -> pd.Series:
    """Wilder's ATR."""
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()


def _adx(high: pd.Series, low: pd.Series, close: pd.Series, length: int) -> pd.Series:
    """
    Wilder's ADX -- measures TREND STRENGTH (not direction). Used as a regime
    filter: below ~20 the market is range-bound/choppy and trend-following
    signals (like ours) are prone to whipsaw losses; above ~25 there's
    enough of a real trend for a moving-average/momentum system to have a
    fighting chance. See strategy.py for how this gates BUY signals.
    """
    prev_close = close.shift(1)
    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=high.index)

    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)

    atr = tr.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / length, min_periods=length, adjust=False).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.ewm(alpha=1 / length, min_periods=length, adjust=False).mean() / atr.replace(0, np.nan)

    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()
    return adx


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    Takes a DataFrame with columns [date, open, high, low, close, volume]
    and returns it with indicator columns added. Does not mutate the input.
    """
    p = config.STRATEGY_PARAMS
    df = df.copy()

    df["sma_short"] = _sma(df["close"], p["short_ma"])
    df["sma_long"] = _sma(df["close"], p["long_ma"])
    df["rsi"] = _rsi(df["close"], p["rsi_period"])

    macd_line, signal_line, hist = _macd(df["close"])
    df["macd"] = macd_line
    df["macd_signal"] = signal_line
    df["macd_hist"] = hist

    df["atr"] = _atr(df["high"], df["low"], df["close"], p["atr_period"])
    df["adx"] = _adx(df["high"], df["low"], df["close"], p.get("adx_period", 14))
    df["volume_avg"] = df["volume"].rolling(p["volume_avg_period"]).mean()

    return df
