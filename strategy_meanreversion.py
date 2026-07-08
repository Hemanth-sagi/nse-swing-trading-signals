"""
EXPERIMENTAL counter-trend / mean-reversion variant, built to test a
genuinely different hypothesis after the trend-following rules in
strategy.py failed to show a real edge (flat confidence calibration,
negative expectancy, even after adding an ADX regime filter). Research on
simple technical trading systems found contrarian/counter-trend approaches
outperformed trend-following ones in a broader historical study -- this
module tests that hypothesis. It is NOT a proven system. Backtest and
calibrate it exactly as skeptically as strategy.py before trusting it.

Logic: buy a short-term oversold dip (RSI) while the stock is still in a
LONGER-TERM uptrend (price > 50-day SMA) -- "buy the dip", not "catch the
falling knife" in an outright downtrend. Exit via a wider stop than the
trend strategy uses (tight stops are known to gut mean-reversion edges --
see backtester.py notes) or a smaller bounce-sized target, whichever the
backtester's simulation hits first.

Same (symbol, df) -> signal-dict interface as strategy.generate_signal, so
it's a drop-in replacement for backtester.py: pass
signal_fn=strategy_meanreversion.generate_signal to compare head-to-head.

REGIME FILTER: the out-of-sample check showed this strategy's edge is
regime-dependent -- Sharpe 1.22 (TRAIN) collapsed to -0.89 (TEST) in the
same window the Nifty 50 benchmark itself went from +96% to +7%. BUY
signals are now gated by regime.py: the Nifty 50 index itself must be
above its own long-term SMA, or no BUY fires regardless of confidence.
Call set_regime_series() once per run (see main.py) before generating
signals or backtesting.
"""
import pandas as pd
import config
import position_sizer
import regime

# Set once per run (see main.py's _prepare_regime()) via set_regime_series()
# -- a date-indexed bull/not-bull Series for the Nifty 50 index itself.
# None until set, which regime.is_bull() treats as "no regime data
# available" and fails open (doesn't block signals).
_REGIME_SERIES = None


def set_regime_series(series: pd.Series) -> None:
    global _REGIME_SERIES
    _REGIME_SERIES = series


# Set once per run (see main.py's _prepare_volatility_targeting()) via
# set_volatility_scalar() -- a single float applied to every signal's
# position sizing this run. Stays 1.0 (no change) unless
# config.VOLATILITY_TARGETING_PARAMS['enabled'] is True. See
# volatility_targeting.py.
_VOLATILITY_SCALAR = 1.0


def set_volatility_scalar(scalar: float) -> None:
    global _VOLATILITY_SCALAR
    _VOLATILITY_SCALAR = scalar if scalar else 1.0


WEIGHTS = {
    "uptrend": 0.35,   # price still above the longer-term average -- buying a dip, not a downtrend
    "oversold": 0.35,  # RSI deep enough to call this a real dip, not just normal noise
    "turning": 0.30,   # MACD histogram rising -- early sign the dip is stabilizing
}

MR_PARAMS = {
    "rsi_deep_oversold": 30,
    "stop_atr_multiple": 2.5,    # wider than strategy.py's 1.5x -- tight stops are known to
                                  # gut mean-reversion edges specifically (see backtester.py)
    "target_atr_multiple": 2.5,  # matched to stop (1:1 reward:risk) -- backtest showed a real,
                                  # out-of-sample-stable win rate (52.9%/59.3%) that clears the
                                  # 50% breakeven this ratio needs, but not the 62.5% breakeven
                                  # the previous 1.5x target required. Re-verify after any change.
    "min_confidence_to_notify": 0.65,
}


def _conditions(row: pd.Series) -> dict:
    macd_hist = row.get("macd_hist", 0)
    macd_hist_prev = row.get("macd_hist_prev", macd_hist)
    return {
        "uptrend": bool(row["close"] > row["sma_long"]),
        "oversold": bool(row["rsi"] < MR_PARAMS["rsi_deep_oversold"]),
        "turning": bool(macd_hist > macd_hist_prev),
    }


def _confidence(conditions: dict) -> float:
    return round(sum(WEIGHTS[k] for k, met in conditions.items() if met), 3)


def generate_signal(symbol: str, df: pd.DataFrame) -> dict:
    """
    Looks at the most recent row of an indicator-enriched DataFrame and
    returns a signal dict, or None if there isn't enough history yet.
    Only proposes BUY entries -- no separate contrarian SELL/EXIT rule in
    this experimental module; exits are handled by the backtester's
    stop/target/time-exit simulation (or, live, by watching your own
    holding and the trend strategy's SELL/EXIT signals).
    """
    df = df.dropna(subset=["sma_long", "rsi", "atr", "macd_hist"])
    if len(df) < 2:
        return None

    row = df.iloc[-1].copy()
    prev_row = df.iloc[-2]
    row["macd_hist_prev"] = prev_row.get("macd_hist", row.get("macd_hist", 0))

    conditions = _conditions(row)
    conf = _confidence(conditions)

    atr = row["atr"]
    close = row["close"]

    regime_ok = True
    if config.REGIME_PARAMS.get("enabled", True):
        regime_ok = regime.is_bull(_REGIME_SERIES, row["date"])
    conditions["market_regime_bull"] = regime_ok

    sizing = None
    if conf >= MR_PARAMS["min_confidence_to_notify"] and regime_ok:
        signal = "BUY"
        reasons = [k for k, v in conditions.items() if v]
        stop_loss = round(close - MR_PARAMS["stop_atr_multiple"] * atr, 2)
        target = round(close + MR_PARAMS["target_atr_multiple"] * atr, 2)
        sizing = position_sizer.suggested_quantity(close, stop_loss, volatility_scalar=_VOLATILITY_SCALAR)
    else:
        signal, reasons, stop_loss, target = "NO_SIGNAL", [], None, None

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
        "sizing": sizing,
    }


def generate_all_signals(data: dict) -> list:
    """data: {symbol: indicator-enriched DataFrame} -> list of signal dicts."""
    signals = []
    for symbol, df in data.items():
        sig = generate_signal(symbol, df)
        if sig is not None:
            signals.append(sig)
    return signals
