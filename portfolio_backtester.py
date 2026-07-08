"""
Portfolio-level backtest using vectorbt: simulates the strategy across the
WHOLE watchlist with ONE shared pool of capital, proper position sizing,
and exposure limits -- unlike backtester.py, which tests each symbol in
isolation with its own imaginary capital.

Use this to answer "if I actually ran this across my whole watchlist with
my real capital, competing for the same rupees, what would the combined
equity curve and drawdown look like?" Use backtester.py's calibration
report to check whether the confidence score is meaningful in the first
place -- the two tools answer different questions.

Position sizing: each entry risks RISK_PARAMS['risk_per_trade_pct']% of
capital (based on the ATR-derived stop distance), capped at
RISK_PARAMS['max_position_pct_of_capital']% per position.

Costs are approximated as a single blended per-order fee fraction derived
from config.COST_PARAMS, applied by vectorbt to both entry and exit
orders, plus a slippage fraction. This is a simplification of the more
granular per-trade cost model in backtester.py -- fine for comparing
strategy variants, not a substitute for a real brokerage statement.
"""
import numpy as np
import pandas as pd
import vectorbt as vbt

import config
import strategy


def _blended_fee_fraction() -> float:
    c = config.COST_PARAMS
    exch = c["exchange_txn_pct"] / 100
    brokerage = c["brokerage_pct"] / 100
    stt = c["stt_sell_pct"] / 100      # sell-side only, spread across both legs as an approximation
    stamp = c["stamp_duty_buy_pct"] / 100  # buy-side only, same approximation
    gst = (brokerage + exch) * 2 * c["gst_pct"] / 100
    round_trip = exch * 2 + brokerage * 2 + stt + stamp + gst
    return round_trip / 2  # applied per leg (vectorbt charges fees per order)


def build_signal_matrices(data: dict, signal_fn=None) -> dict:
    """
    data: {symbol: indicator-enriched DataFrame}.
    Returns aligned OHLC + entries + per-row stop/target/size matrices,
    generated with the SAME walk-forward, no-lookahead logic as
    backtester.py (indicators are backward-looking, so slicing history up
    to day i and asking for a signal is safe).

    signal_fn: defaults to strategy.generate_signal. Pass a different
    function with the same (symbol, df) -> signal-dict interface (e.g.
    strategy_meanreversion.generate_signal) to backtest an alternative
    hypothesis. Stop/target come from the signal dict itself (not
    config.RISK_PARAMS directly), so this works correctly regardless of
    which strategy's own stop/target multiples were used to compute them.
    """
    signal_fn = signal_fn or strategy.generate_signal
    frames = {}
    for symbol, df in data.items():
        clean = df.dropna(subset=["sma_long", "rsi", "atr", "volume_avg"]).set_index("date")
        if not clean.empty:
            frames[symbol] = clean

    if not frames:
        raise ValueError("No symbols had enough history after indicator warm-up.")

    common_index = None
    for df in frames.values():
        common_index = df.index if common_index is None else common_index.intersection(df.index)
    common_index = common_index.sort_values()
    symbols = list(frames.keys())

    close = pd.DataFrame(index=common_index, columns=symbols, dtype=float)
    open_ = close.copy()
    high = close.copy()
    low = close.copy()
    entries = pd.DataFrame(False, index=common_index, columns=symbols)
    sl_stop = pd.DataFrame(0.05, index=common_index, columns=symbols)   # placeholder default
    tp_stop = pd.DataFrame(0.10, index=common_index, columns=symbols)   # placeholder default
    size_value = pd.DataFrame(0.0, index=common_index, columns=symbols)

    capital = config.RISK_PARAMS["capital"]
    risk_amount = capital * config.RISK_PARAMS["risk_per_trade_pct"] / 100
    max_position = capital * config.RISK_PARAMS["max_position_pct_of_capital"] / 100

    for symbol in symbols:
        df = frames[symbol].loc[common_index].reset_index()
        n = len(df)
        close[symbol] = df["close"].values
        open_[symbol] = df["open"].values
        high[symbol] = df["high"].values
        low[symbol] = df["low"].values

        for i in range(n - 1):
            sub_df = df.iloc[: i + 1]
            sig = signal_fn(symbol, sub_df)
            if sig is None or sig["signal"] != "BUY":
                continue

            entry_idx = i + 1
            entry_date = common_index[entry_idx]
            close_price = float(sub_df.iloc[-1]["close"])
            stop_loss = sig.get("stop_loss")
            target = sig.get("target")
            if close_price <= 0 or not stop_loss or not target:
                continue

            sl_pct = (close_price - stop_loss) / close_price
            tp_pct = (target - close_price) / close_price
            if sl_pct <= 0:
                continue

            position_value = min(risk_amount / sl_pct, max_position)

            entries.loc[entry_date, symbol] = True
            sl_stop.loc[entry_date, symbol] = sl_pct
            tp_stop.loc[entry_date, symbol] = tp_pct
            size_value.loc[entry_date, symbol] = position_value

    return {
        "close": close, "open": open_, "high": high, "low": low,
        "entries": entries, "sl_stop": sl_stop, "tp_stop": tp_stop,
        "size_value": size_value,
    }


def run_portfolio_backtest(data: dict, signal_fn=None):
    """Returns a vectorbt Portfolio object simulating the whole watchlist
    with shared capital."""
    m = build_signal_matrices(data, signal_fn)
    fee = _blended_fee_fraction()
    slippage = config.COST_PARAMS["slippage_pct"] / 100

    pf = vbt.Portfolio.from_signals(
        close=m["close"], open=m["open"], high=m["high"], low=m["low"],
        entries=m["entries"], exits=None,
        sl_stop=m["sl_stop"], tp_stop=m["tp_stop"],
        size=m["size_value"], size_type="value",
        init_cash=config.RISK_PARAMS["capital"],
        fees=fee, slippage=slippage,
        freq="D", group_by=True, cash_sharing=True,
    )
    return pf


def run_portfolio_backtest_oos(data: dict, train_frac: float = 0.7, signal_fn=None) -> dict:
    """
    Out-of-sample check for the PORTFOLIO-level backtest (shared capital,
    proper sizing) -- parallel to backtester.train_test_split_backtest, but
    for the more realistic shared-capital simulation.

    Builds the signal matrices ONCE across the full aligned history (so
    entries/stops/targets are identical to a full-period run), then slices
    the aligned matrices chronologically into TRAIN (first train_frac) and
    TEST (remainder) and runs each as an INDEPENDENT simulation with its own
    fresh init_cash -- same convention as backtester.py's OOS split, so the
    two tools stay comparable.

    A strategy that looks great over the full period but falls apart on
    TEST (Sharpe/return/profit factor much worse, or flips negative) is
    showing the same curve-fit warning sign this check exists to catch.
    """
    m = build_signal_matrices(data, signal_fn)
    fee = _blended_fee_fraction()
    slippage = config.COST_PARAMS["slippage_pct"] / 100

    n = len(m["close"].index)
    split_at = int(n * train_frac)
    periods = {"train": slice(0, split_at), "test": slice(split_at, n)}

    results = {}
    for period_name, sl in periods.items():
        idx = m["close"].index[sl]
        if len(idx) < 2:
            results[period_name] = None
            continue
        pf = vbt.Portfolio.from_signals(
            close=m["close"].loc[idx], open=m["open"].loc[idx],
            high=m["high"].loc[idx], low=m["low"].loc[idx],
            entries=m["entries"].loc[idx], exits=None,
            sl_stop=m["sl_stop"].loc[idx], tp_stop=m["tp_stop"].loc[idx],
            size=m["size_value"].loc[idx], size_type="value",
            init_cash=config.RISK_PARAMS["capital"],
            fees=fee, slippage=slippage,
            freq="D", group_by=True, cash_sharing=True,
        )
        results[period_name] = pf
    return results


def run_portfolio_backtest_folds(data: dict, n_folds: int = 4, signal_fn=None) -> list:
    """
    Stronger validation than a single 70/30 TRAIN/TEST split: a single split
    has one arbitrary boundary, and the result can look good or bad based on
    the luck of exactly where that boundary falls. This splits the full
    aligned history into n_folds contiguous, roughly equal-length
    chronological windows and runs an INDEPENDENT portfolio simulation on
    each (fresh init_cash per fold, no carryover between folds).

    Look for consistency: does Sharpe/return/profit factor stay in a similar
    ballpark across most folds, or does it swing wildly between strongly
    positive and strongly negative depending on which period you look at?
    The latter means the strategy's results are dominated by which market
    regime happened to be active, not a durable edge.

    Returns a list of (fold_label, pf_or_None) tuples in chronological order.
    """
    m = build_signal_matrices(data, signal_fn)
    fee = _blended_fee_fraction()
    slippage = config.COST_PARAMS["slippage_pct"] / 100

    n = len(m["close"].index)
    edges = [int(n * i / n_folds) for i in range(n_folds + 1)]

    results = []
    for fold_i in range(n_folds):
        start, end = edges[fold_i], edges[fold_i + 1]
        idx = m["close"].index[start:end]
        if len(idx) < 2:
            results.append((f"fold {fold_i + 1}/{n_folds} (not enough history)", None))
            continue
        label = f"fold {fold_i + 1}/{n_folds} ({idx[0].date()} to {idx[-1].date()})"
        pf = vbt.Portfolio.from_signals(
            close=m["close"].loc[idx], open=m["open"].loc[idx],
            high=m["high"].loc[idx], low=m["low"].loc[idx],
            entries=m["entries"].loc[idx], exits=None,
            sl_stop=m["sl_stop"].loc[idx], tp_stop=m["tp_stop"].loc[idx],
            size=m["size_value"].loc[idx], size_type="value",
            init_cash=config.RISK_PARAMS["capital"],
            fees=fee, slippage=slippage,
            freq="D", group_by=True, cash_sharing=True,
        )
        results.append((label, pf))
    return results


def print_folds_summary(results: list) -> None:
    """Compact side-by-side table of the key stats per fold -- read this
    before drilling into any single fold's full stats()/trade log."""
    rows = []
    for label, pf in results:
        if pf is None:
            rows.append({"fold": label, "trades": 0})
            continue
        stats = pf.stats()
        rows.append({
            "fold": label,
            "return_pct": round(float(stats.get("Total Return [%]", float("nan"))), 2),
            "sharpe": round(float(stats.get("Sharpe Ratio", float("nan"))), 3),
            "profit_factor": round(float(stats.get("Profit Factor", float("nan"))), 3),
            "win_rate_pct": round(float(stats.get("Win Rate [%]", float("nan"))), 1),
            "max_dd_pct": round(float(stats.get("Max Drawdown [%]", float("nan"))), 2),
            "trades": int(stats.get("Total Trades", 0)),
        })
    print(pd.DataFrame(rows).to_string(index=False))


def print_report(pf) -> None:
    print(pf.stats())
    print("\n=== Trades ===")
    trades = pf.trades.records_readable
    if len(trades):
        cols = [c for c in ["Column", "Entry Timestamp", "Exit Timestamp",
                             "Avg Entry Price", "Avg Exit Price", "PnL", "Return"]
                if c in trades.columns]
        print(trades[cols].to_string(index=False))
    else:
        print("No trades were generated over this period.")
