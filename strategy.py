"""
Rule-based swing-trading signal generator.

Deliberately NOT a black-box ML model. Every signal comes with the specific
conditions that fired, so you can see exactly why it triggered -- and so it
can be backtested and calibrated honestly rather than trusted blindly.

Confidence is a WEIGHTED VOTE across independent conditions, not a
probability of profit. Treat it as "how many of my rules agree", and always
look at the calibration report from backtester.py to see what that
historically translated to in win rate.
"""
import pandas as pd
import config
import position_sizer

WEIGHTS = {
    "trend": 0.30,
    "momentum": 0.25,
    "macd": 0.25,
    "volume": 0.20,
}


def _bullish_conditions(row: pd.Series) -> dict:
    p = config.STRATEGY_PARAMS
    return {
        "trend": bool(row["sma_short"] > row["sma_long"]),
        "momentum": bool(p["rsi_oversold"] < row["rsi"] < p["rsi_overbought"] and row["rsi"] > 45),
        "macd": bool(row.get("macd", 0) > row.get("macd_signal", 0)),
        "volume": bool(row["volume"] > row["volume_avg"] * p["volume_surge_multiple"]),
    }


def _bearish_conditions(row: pd.Series) -> dict:
    p = config.STRATEGY_PARAMS
    return {
        "trend": bool(row["sma_short"] < row["sma_long"]),
        "momentum": bool(row["rsi"] < 45 or row["rsi"] > p["rsi_overbought"]),
        "macd": bool(row.get("macd", 0) < row.get("macd_signal", 0)),
        "volume": bool(row["volume"] > row["volume_avg"] * p["volume_surge_multiple"]),
    }


def _confidence(conditions: dict) -> float:
    return round(sum(WEIGHTS[k] for k, met in conditions.items() if met), 3)


def generate_signal(symbol: str, df: pd.DataFrame) -> dict:
    """
    Looks at the most recent row of an indicator-enriched DataFrame and
    returns a signal dict. Returns None if there isn't enough history yet
    (indicators need warm-up bars).
    """
    p = config.STRATEGY_PARAMS
    df = df.dropna(subset=["sma_long", "rsi", "atr", "adx", "volume_avg"])
    if df.empty:
        return None

    row = df.iloc[-1]
    bull = _bullish_conditions(row)
    bear = _bearish_conditions(row)
    bull_conf = _confidence(bull)
    bear_conf = _confidence(bear)

    atr = row["atr"]
    close = row["close"]

    # Regime filter: below the ADX threshold the market is range-bound/choppy,
    # where trend-following condition types (MA/RSI/MACD) are prone to whipsaw
    # losses (see backtest results this was added in response to). Only gates
    # new BUY entries -- SELL/EXIT should still fire regardless of regime,
    # since getting out of a losing position doesn't need a trending market.
    trending = row["adx"] >= p.get("adx_trend_threshold", 20)

    sizing = None
    if trending and bull_conf >= p["min_confidence_to_notify"] and bull_conf > bear_conf:
        signal, conf, reasons = "BUY", bull_conf, [k for k, v in bull.items() if v]
        stop_loss = round(close - config.RISK_PARAMS["stop_loss_atr_multiple"] * atr, 2)
        target = round(close + config.RISK_PARAMS["target_atr_multiple"] * atr, 2)
        sizing = position_sizer.suggested_quantity(close, stop_loss)
    elif bear_conf >= p["min_confidence_to_notify"] and bear_conf > bull_conf:
        signal, conf, reasons = "SELL/EXIT", bear_conf, [k for k, v in bear.items() if v]
        stop_loss, target = None, None
    else:
        signal, conf, reasons = "NO_SIGNAL", max(bull_conf, bear_conf), []
        stop_loss, target = None, None

    return {
        "symbol": symbol,
        "date": row["date"].strftime("%Y-%m-%d") if hasattr(row["date"], "strftime") else str(row["date"]),
        "close": round(float(close), 2),
        "signal": signal,
        "confidence": conf,
        "reasons": reasons,
        "stop_loss": stop_loss,
        "target": target,
        "atr": round(float(atr), 2),
        "sizing": sizing,  # None for SELL/EXIT and NO_SIGNAL; dict with qty/reason for BUY
    }


def generate_all_signals(data: dict) -> list:
    """data: {symbol: indicator-enriched DataFrame} -> list of signal dicts."""
    signals = []
    for symbol, df in data.items():
        sig = generate_signal(symbol, df)
        if sig is not None:
            signals.append(sig)
    return signals
