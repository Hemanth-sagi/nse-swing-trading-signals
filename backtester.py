"""
Walk-forward backtest of the strategy in strategy.py.

Important honesty notes, please actually read these:

1. This is a SIMPLIFIED, single-position-at-a-time backtest. It does not
   model running multiple concurrent positions across your watchlist with
   shared capital. Treat its equity curve as directional, not exact.
2. It uses no future information: at each historical day, the signal is
   generated only from data up to and including that day (indicators are
   rolling/backward-looking, so this holds without extra bookkeeping).
3. It includes approximate transaction costs (config.COST_PARAMS). A
   strategy that "backtests well" before costs and craters after costs is
   the single most common way retail systems fool their builders.
4. The whole point of `calibration_report()` is to check whether a 0.8
   confidence signal actually won more often than a 0.6 confidence signal,
   historically. If it didn't, the confidence score is decorative and the
   weights in strategy.py need rethinking -- don't skip this step.
5. Past performance on historical NSE data does not guarantee future
   results. Markets change regimes. Re-run this periodically, not once.
"""
import pandas as pd
import config
import strategy


def _trade_costs(entry_price: float, exit_price: float) -> float:
    """Approximate round-trip cost in currency terms, for 1 share."""
    c = config.COST_PARAMS
    buy_value = entry_price
    sell_value = exit_price

    exch_buy = buy_value * c["exchange_txn_pct"] / 100
    exch_sell = sell_value * c["exchange_txn_pct"] / 100
    brokerage_buy = buy_value * c["brokerage_pct"] / 100
    brokerage_sell = sell_value * c["brokerage_pct"] / 100
    stt = sell_value * c["stt_sell_pct"] / 100
    stamp = buy_value * c["stamp_duty_buy_pct"] / 100
    gst = (brokerage_buy + brokerage_sell + exch_buy + exch_sell) * c["gst_pct"] / 100
    slippage = (buy_value + sell_value) * c["slippage_pct"] / 100

    return exch_buy + exch_sell + brokerage_buy + brokerage_sell + stt + stamp + gst + slippage


def backtest_symbol(symbol: str, df: pd.DataFrame, max_holding_days: int = 20, signal_fn=None) -> list:
    """
    Walks through df day by day. Whenever the strategy would have fired a
    BUY the day before, simulates entry at next day's open and exits at
    stop-loss, target, or max_holding_days -- whichever comes first.
    Returns a list of trade-result dicts.

    signal_fn: defaults to strategy.generate_signal. Pass a different
    function with the same (symbol, df) -> signal-dict interface (e.g.
    strategy_meanreversion.generate_signal) to backtest an alternative
    hypothesis without duplicating this whole simulation.
    """
    signal_fn = signal_fn or strategy.generate_signal
    df = df.dropna(subset=["sma_long", "rsi", "atr", "adx", "volume_avg"]).reset_index(drop=True)
    trades = []
    n = len(df)

    for i in range(n - 1):
        sub_df = df.iloc[: i + 1]
        sig = signal_fn(symbol, sub_df)
        if sig is None or sig["signal"] != "BUY":
            continue

        entry_idx = i + 1
        entry_price = float(df.iloc[entry_idx]["open"])
        stop_loss = sig["stop_loss"]
        target = sig["target"]

        exit_price, exit_idx, outcome = None, None, None
        end = min(entry_idx + max_holding_days, n)
        for j in range(entry_idx, end):
            low, high = float(df.iloc[j]["low"]), float(df.iloc[j]["high"])
            if low <= stop_loss:
                exit_price, exit_idx, outcome = stop_loss, j, "stop"
                break
            if high >= target:
                exit_price, exit_idx, outcome = target, j, "target"
                break
        if exit_price is None:
            exit_idx = end - 1
            exit_price = float(df.iloc[exit_idx]["close"])
            outcome = "time_exit"

        costs = _trade_costs(entry_price, exit_price)
        gross_return_pct = (exit_price - entry_price) / entry_price * 100
        net_return_pct = ((exit_price - entry_price) - costs) / entry_price * 100

        trades.append({
            "symbol": symbol,
            "entry_date": str(df.iloc[entry_idx]["date"]),
            "exit_date": str(df.iloc[exit_idx]["date"]),
            "entry_price": round(entry_price, 2),
            "exit_price": round(exit_price, 2),
            "confidence": sig["confidence"],
            "outcome": outcome,
            "gross_return_pct": round(gross_return_pct, 2),
            "net_return_pct": round(net_return_pct, 2),
            "win": net_return_pct > 0,
            "days_held": exit_idx - entry_idx + 1,
        })

    return trades


def run_backtest(data: dict, max_holding_days: int = 20, signal_fn=None) -> list:
    """data: {symbol: indicator-enriched DataFrame}. Returns combined trade list."""
    all_trades = []
    for symbol, df in data.items():
        all_trades.extend(backtest_symbol(symbol, df, max_holding_days, signal_fn))
    return all_trades


def train_test_split_backtest(data: dict, train_frac: float = 0.7, max_holding_days: int = 20, signal_fn=None) -> dict:
    """
    Splits each symbol's history chronologically into a TRAIN portion (the
    first train_frac of days) and a TEST portion (the rest), and backtests
    each separately.

    This is the honest way to check whether a strategy/parameter change is a
    real improvement or just curve-fit noise: tune your intuitions using
    TRAIN results, then check whether the same behavior (win rate,
    calibration shape, positive expectancy) holds on TEST -- data the tuning
    process never looked at. If a change only looks good on TRAIN and falls
    apart on TEST, it was noise, not a real edge. If it holds up on both,
    that's a much stronger (though still not certain) signal.
    """
    train_trades, test_trades = [], []
    for symbol, df in data.items():
        df = df.reset_index(drop=True)
        split_idx = int(len(df) * train_frac)
        train_df = df.iloc[:split_idx].reset_index(drop=True)
        test_df = df.iloc[split_idx:].reset_index(drop=True)
        train_trades.extend(backtest_symbol(symbol, train_df, max_holding_days, signal_fn))
        test_trades.extend(backtest_symbol(symbol, test_df, max_holding_days, signal_fn))
    return {"train": train_trades, "test": test_trades}


def summary_stats(trades: list, starting_capital: float = None) -> dict:
    if not trades:
        return {"trades": 0}
    df = pd.DataFrame(trades)
    capital = starting_capital or config.RISK_PARAMS["capital"]

    # Simplified sequential equity curve (single position at a time, by entry date)
    df_sorted = df.sort_values("entry_date")
    equity = capital
    curve = [equity]
    for r in df_sorted["net_return_pct"]:
        equity *= (1 + r / 100)
        curve.append(equity)
    peak, max_dd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        max_dd = max(max_dd, (peak - v) / peak * 100)

    return {
        "trades": len(df),
        "win_rate_pct": round(df["win"].mean() * 100, 1),
        "avg_net_return_pct": round(df["net_return_pct"].mean(), 2),
        "avg_days_held": round(df["days_held"].mean(), 1),
        "final_equity_approx": round(curve[-1], 0),
        "max_drawdown_pct_approx": round(max_dd, 1),
    }


def calibration_report(trades: list) -> pd.DataFrame:
    """
    THE key sanity check: does higher confidence actually mean a higher
    historical win rate? If not, don't trust the confidence number yet.
    """
    if not trades:
        return pd.DataFrame()
    df = pd.DataFrame(trades)
    bins = [0.6, 0.7, 0.8, 0.9, 1.01]
    labels = ["0.6-0.7", "0.7-0.8", "0.8-0.9", "0.9-1.0"]
    df["confidence_bucket"] = pd.cut(df["confidence"], bins=bins, labels=labels, right=False)
    report = (
        df.groupby("confidence_bucket", observed=True)
        .agg(trades=("net_return_pct", "count"),
             win_rate_pct=("win", lambda x: round(x.mean() * 100, 1)),
             avg_net_return_pct=("net_return_pct", lambda x: round(x.mean(), 2)))
        .reset_index()
    )
    return report
