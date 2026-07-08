"""
Volatility targeting: scale position size by how volatile the BROADER
MARKET currently is, not just the individual stock's own ATR (which only
sets the stop distance -- a genuinely different question from how much
overall risk to carry across the whole watchlist right now).

We don't have India VIX (or any real volatility index) reliably available
for free -- see README's known limitations for why that was explicitly not
attempted. This uses a proxy instead: the Nifty 50's own ATR as a % of its
price, compared to its own trailing historical median. When the index's
volatility is running well above its typical level (a market-wide stress
signal), position size scales down; when it's unusually calm, size scales
up, capped so this never more than 1.5x's your normal risk-per-trade.

Off by default in config (VOLATILITY_TARGETING_PARAMS['enabled']) -- this
changes position-sizing math directly, which should be watched via paper
trading for a while before it affects anything resembling real capital
sizing. Like the correlation gate in portfolio_risk.py, this has NOT been
separately re-validated with a fresh walk-forward backtest; it's a
heuristic layered on top of the already-validated strategy.
"""
import config
import indicators


def index_volatility_scalar(index_df, atr_period: int = None, lookback_days_for_baseline: int = None) -> dict:
    """
    Returns {"scalar": float, ...diagnostics}. scalar defaults to 1.0 (no
    change to sizing) whenever there isn't enough index history to compute
    a meaningful baseline, or the feature is off in config -- fails safe to
    "don't change anything" rather than guessing.
    """
    params = config.VOLATILITY_TARGETING_PARAMS
    if not params.get("enabled", False):
        return {"scalar": 1.0, "reason": "volatility targeting disabled in config"}

    lookback_days_for_baseline = lookback_days_for_baseline or params.get("baseline_lookback_days", 200)

    if index_df is None or index_df.empty or len(index_df) < lookback_days_for_baseline:
        return {"scalar": 1.0, "reason": "not enough index history for a baseline"}

    df = indicators.add_indicators(index_df.copy())
    df = df.dropna(subset=["atr"])
    if df.empty:
        return {"scalar": 1.0, "reason": "ATR unavailable on index history"}

    df["atr_pct"] = df["atr"] / df["close"] * 100
    current_atr_pct = float(df["atr_pct"].iloc[-1])
    baseline_atr_pct = float(df["atr_pct"].tail(lookback_days_for_baseline).median())

    if baseline_atr_pct <= 0 or current_atr_pct <= 0:
        return {"scalar": 1.0, "reason": "invalid ATR% reading"}

    raw_scalar = baseline_atr_pct / current_atr_pct
    min_scalar = params.get("min_scalar", 0.5)
    max_scalar = params.get("max_scalar", 1.5)
    scalar = max(min_scalar, min(max_scalar, raw_scalar))

    return {
        "scalar": round(scalar, 2),
        "current_index_atr_pct": round(current_atr_pct, 2),
        "baseline_index_atr_pct": round(baseline_atr_pct, 2),
        "raw_scalar_before_cap": round(raw_scalar, 2),
    }
