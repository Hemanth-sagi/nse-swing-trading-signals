"""
Manual/debug entry point. Needs a fresh Kite access token -- run
`python kite_auth.py` first each morning (tokens expire ~8:30 PM IST daily).

  python main.py                      -> fetch data, generate today's signals, send Telegram notification
  python main.py --backtest           -> per-symbol backtest + confidence calibration report (full history, in-sample)
  python main.py --portfolio-backtest -> shared-capital, whole-watchlist backtest via vectorbt
  python main.py --backtest-oos       -> out-of-sample: tune/read on TRAIN, verify on TEST it never saw
  python main.py --backtest-oos-mr    -> same out-of-sample check, but for the experimental
                                          mean-reversion strategy (strategy_meanreversion.py)
                                          instead of the trend-following one
  python main.py --portfolio-backtest-mr -> shared-capital portfolio backtest for the
                                          mean-reversion strategy instead of trend-following
  python main.py --portfolio-backtest-oos    -> out-of-sample check for the shared-capital
                                          portfolio backtest (trend-following): TRAIN on first
                                          70% of history, TEST on the last 30%, independently
  python main.py --portfolio-backtest-oos-mr -> same out-of-sample portfolio check, but for
                                          the mean-reversion strategy
  python main.py --portfolio-backtest-folds-mr -> walk-forward validation: splits the full
                                          history into several sequential folds (default 4)
                                          and runs an independent portfolio simulation on
                                          each, for the mean-reversion strategy. Stronger
                                          check than a single 70/30 split -- shows whether
                                          results hold up across multiple market windows,
                                          not just one arbitrary train/test boundary.
  python main.py --portfolio-backtest-folds    -> same walk-forward check for trend-following
  python main.py --paper-report                -> forward-test track record: monthly returns,
                                          rolling Sharpe/drawdown/CAGR, trade duration and
                                          expectancy distributions, all from the paper-trading
                                          ledger (paper_trading.py) -- i.e. genuine forward
                                          results, not backtest output
  python main.py --stats-mr                    -> bootstrap confidence interval + t-test
                                          significance check on mean-reversion's backtested
                                          trade returns (stats_validation.py)
  python main.py --stats                       -> same statistical validation for trend-following
  python main.py --montecarlo-mr               -> Monte Carlo simulation: resamples mean-reversion's
                                          backtested trade sequence 1000x to show a distribution
                                          of plausible equity outcomes, not just the one path
                                          history happened to produce (stats_validation.py)
  python main.py --sensitivity-mr              -> parameter-sensitivity check: re-runs the backtest
                                          across a small grid of stop/target ATR multiples near
                                          the current defaults, to see if results are a stable
                                          plateau or a fragile knife-edge
  python main.py --backtest-oos-mr-rs          -> out-of-sample comparison: mean-reversion WITH vs
                                          WITHOUT an experimental relative-strength gate
                                          (relative_strength.py) -- NOT wired into live signals,
                                          this is how you'd decide whether it's worth promoting

Every run also fetches the Nifty 50 index's own history and computes a
bull/not-bull market regime (see regime.py) -- strategy_meanreversion.py
uses this to gate its BUY signals, since its edge was shown to be
regime-dependent (strong in a trending market, negative once the broader
market itself went flat/choppy). The same index history is reused for
relative_strength.py (RS vs Nifty, informational on live signals),
volatility_targeting.py (position-size scalar, off by default), and
portfolio_risk.py (correlation gate, off by default, plus an always-on
informational portfolio-beta report).
"""
import sys
import pandas as pd
import config
import data_fetcher
import indicators
import regime
import strategy
import strategy_meanreversion
import relative_strength
import portfolio_risk
import volatility_targeting
import backtester
import portfolio_backtester
import portfolio_construction
import paper_trading
import calibration_cache
import analytics
import stats_validation
import telegram_notifier


def _prepare_regime(lookback_days: int = None):
    """
    Fetches the Nifty 50 index's own history ONCE per run and hands it to
    every module that needs it: strategy_meanreversion.py (bull/not-bull
    regime gate), relative_strength.py (RS-vs-Nifty annotation and the
    experimental RS backtest gate), volatility_targeting.py (index ATR%
    proxy for market-wide volatility). Returns the raw index DataFrame so
    callers can also pass it to portfolio_risk.py's beta report.
    """
    print("Fetching Nifty 50 index history for market-regime filter...")
    index_df = regime.fetch_index_history(lookback_days=lookback_days)
    series = regime.build_regime_series(index_df) if not index_df.empty else pd.Series(dtype=bool)
    strategy_meanreversion.set_regime_series(series)
    if not series.empty:
        latest = "BULL" if series.iloc[-1] else "NOT BULL"
        print(f"Current market regime (as of {series.index[-1].date()}): {latest}")

    relative_strength.set_index_history(index_df)

    if config.VOLATILITY_TARGETING_PARAMS.get("enabled", False):
        vol = volatility_targeting.index_volatility_scalar(index_df)
        strategy_meanreversion.set_volatility_scalar(vol["scalar"])
        print(f"Volatility-targeting scalar this run: {vol['scalar']} ({vol.get('reason', '')})")
    else:
        strategy_meanreversion.set_volatility_scalar(1.0)

    return index_df


def run_daily_signals():
    print("Fetching historical data for watchlist...")
    raw_data, instrument_map = data_fetcher.fetch_watchlist_history()
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    print(f"Fetched {len(raw_data)}/{len(config.WATCHLIST)} symbols. Computing indicators...")
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    index_df = _prepare_regime(lookback_days=config.STRATEGY_PARAMS["lookback_days"])

    print("Generating signals (mean-reversion, regime-filtered)...")
    signals = strategy_meanreversion.generate_all_signals(enriched)

    if config.RELATIVE_STRENGTH_PARAMS.get("enabled", True):
        relative_strength.annotate_signals(
            signals, enriched, lookback=config.RELATIVE_STRENGTH_PARAMS.get("lookback_days", 20)
        )

    for s in signals:
        print(s)

    print("Checking sector-concentration limits against open paper positions...")
    open_positions = paper_trading.open_positions_only()
    signals, blocked_by_sector = portfolio_construction.filter_by_sector_limit(signals, open_positions)
    for sig, reason in blocked_by_sector:
        print(f"  [blocked] {sig['symbol']}: {reason}")

    blocked_by_correlation = []
    if config.PORTFOLIO_RISK_PARAMS.get("enabled", False):
        print("Checking correlation limits against open paper positions...")
        signals, blocked_by_correlation = portfolio_risk.filter_by_correlation_limit(signals, open_positions, enriched)
        for sig, reason in blocked_by_correlation:
            print(f"  [blocked] {sig['symbol']}: {reason}")

    beta_report = portfolio_risk.portfolio_beta_report(open_positions, enriched, index_df)
    if beta_report["portfolio_beta_avg"] is not None:
        print(f"Open-position portfolio beta vs Nifty 50 (avg): {beta_report['portfolio_beta_avg']}")

    print("Updating paper-trading forward test (evaluating exits, opening new positions)...")
    paper_result = paper_trading.update(signals)
    for e in paper_result["exit_events"]:
        print(f"  [paper exit] {e['symbol']}: {e['exit_reason']} @ {e['exit_price']} (P&L {e['pnl']})")
    for o in paper_result["opened"]:
        print(f"  [paper open] {o['symbol']} @ {o['entry_price']}")

    strength_context = calibration_cache.get_context(
        signal_fn=strategy_meanreversion.generate_signal, label="mean-reversion", auto_refresh=True
    )

    message = telegram_notifier.format_signals_message(
        signals, instrument_map,
        blocked_by_sector=blocked_by_sector,
        blocked_by_correlation=blocked_by_correlation,
        exit_events=paper_result["exit_events"],
        strength_context=strength_context,
        beta_report=beta_report,
    )
    sent = telegram_notifier.send_message(message)
    print("Telegram notification sent." if sent else "Telegram not sent (see warnings above).")


def run_backtest():
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    print(f"Fetched {len(raw_data)}/{len(config.WATCHLIST)} symbols. Computing indicators...")
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}

    print("Running backtest across full history (this validates the strategy, not a live run)...")
    trades = backtester.run_backtest(enriched)

    print("\n=== Summary ===")
    for k, v in backtester.summary_stats(trades).items():
        print(f"  {k}: {v}")

    print("\n=== Confidence calibration (does higher confidence == higher win rate?) ===")
    calibration = backtester.calibration_report(trades)
    print(calibration.to_string(index=False) if not calibration.empty else "  No trades generated.")

    print(
        "\nIf win rate does not increase with confidence bucket, revisit the "
        "condition weights in strategy.py before trusting live signals."
    )


def run_backtest_oos(signal_fn=None, label: str = "trend-following (strategy.py)"):
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    print(f"Fetched {len(raw_data)}/{len(config.WATCHLIST)} symbols. Computing indicators...")
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    print(f"\nRunning OUT-OF-SAMPLE backtest ({label}): first 70% of history = TRAIN, last 30% = TEST...")
    split = backtester.train_test_split_backtest(enriched, train_frac=0.7, signal_fn=signal_fn)

    for period_name, trades in [("TRAIN", split["train"]), ("TEST", split["test"])]:
        print(f"\n=== {period_name} ({label}) ===")
        print("--- Summary ---")
        for k, v in backtester.summary_stats(trades).items():
            print(f"  {k}: {v}")
        print("--- Confidence calibration ---")
        calibration = backtester.calibration_report(trades)
        print(calibration.to_string(index=False) if not calibration.empty else "  No trades generated.")

    print(
        "\nWhat to look for: does TEST roughly agree with TRAIN (similar win rate, "
        "calibration still climbing with confidence, expectancy still positive/negative "
        "in the same direction)? If TRAIN looks good but TEST doesn't, that's curve-fit "
        "noise, not a real edge -- the strategy hasn't earned your trust yet."
    )


def run_portfolio_backtest(signal_fn=None, label: str = "trend-following (strategy.py)"):
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    print(f"Fetched {len(raw_data)}/{len(config.WATCHLIST)} symbols. Computing indicators...")
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    print(f"Running shared-capital portfolio backtest ({label}, vectorbt)...")
    pf = portfolio_backtester.run_portfolio_backtest(enriched, signal_fn)
    portfolio_backtester.print_report(pf)


def run_portfolio_backtest_oos(signal_fn=None, label: str = "trend-following (strategy.py)"):
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    print(f"Fetched {len(raw_data)}/{len(config.WATCHLIST)} symbols. Computing indicators...")
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    print(f"\nRunning OUT-OF-SAMPLE PORTFOLIO backtest ({label}, vectorbt): "
          f"first 70% of history = TRAIN, last 30% = TEST, each with its own fresh capital...")
    split = portfolio_backtester.run_portfolio_backtest_oos(enriched, train_frac=0.7, signal_fn=signal_fn)

    for period_name in ("train", "test"):
        pf = split.get(period_name)
        print(f"\n=== {period_name.upper()} ({label}) ===")
        if pf is None:
            print("  Not enough history in this slice to run a simulation.")
            continue
        portfolio_backtester.print_report(pf)

    print(
        "\nWhat to look for: does TEST roughly hold up vs TRAIN on Sharpe, Profit Factor, "
        "and total return (same sign, same ballpark)? If TRAIN looks strong but TEST is "
        "much worse or negative, that's the same curve-fit warning sign as the per-symbol "
        "OOS check -- don't commit real capital until TEST looks reasonable too."
    )


def run_portfolio_backtest_folds(signal_fn=None, label: str = "trend-following (strategy.py)", n_folds: int = 4):
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    print(f"Fetched {len(raw_data)}/{len(config.WATCHLIST)} symbols. Computing indicators...")
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    print(f"\nRunning WALK-FORWARD portfolio backtest ({label}, vectorbt): "
          f"splitting history into {n_folds} sequential folds, each with its own fresh capital...")
    results = portfolio_backtester.run_portfolio_backtest_folds(enriched, n_folds=n_folds, signal_fn=signal_fn)

    print("\n=== Fold summary (read this first) ===")
    portfolio_backtester.print_folds_summary(results)

    for label_i, pf in results:
        print(f"\n=== {label_i} ({label}) ===")
        if pf is None:
            print("  Not enough history in this fold to run a simulation.")
            continue
        portfolio_backtester.print_report(pf)

    print(
        "\nWhat to look for: does Sharpe/return/profit factor stay in a similar ballpark "
        "across MOST folds, positive or at least not catastrophic? A strategy that's great "
        "in 1-2 folds and a clear loser in others is regime-dependent, not a durable edge -- "
        "that's a stronger warning sign than any single TRAIN/TEST split can show, since a "
        "single split only has one boundary and can hide this kind of inconsistency."
    )


def run_paper_report():
    """
    The review's #1 priority: the forward-tested (not backtested) track
    record. Reads paper_trading.py's ledger directly -- run `python main.py`
    or `python daily_pipeline.py` regularly first to actually accumulate
    paper trades; this just reports on whatever's been logged so far.
    """
    positions = paper_trading.load_positions()
    closed = [p for p in positions if p["status"] == "closed"]

    if not closed:
        print(
            "No closed paper trades yet. Paper positions open the day a live BUY signal "
            "fires and close on stop/target/time-exit -- run the daily pipeline for a "
            "while first to accumulate a forward-tested track record."
        )
        open_now = paper_trading.open_positions_only(positions)
        if open_now:
            print(f"\n{len(open_now)} paper position(s) currently open:")
            for p in open_now:
                print(f"  {p['symbol']}: entered {p['entry_date']} @ {p['entry_price']}, "
                      f"stop {p['current_stop']}, target {p['target']}, "
                      f"{p['days_held']} day(s) held")
        return

    report = paper_trading.monthly_report(positions)
    print("=== Monthly forward-test performance (paper trading) ===")
    for month, stats in report["by_month"].items():
        print(f"  {month}: {stats}")
    print(f"\nOverall: {report['overall']}")
    print(f"Currently open: {report['open_positions']} position(s)")

    full = analytics.full_report(positions)
    print("\n=== Rolling / distribution analytics ===")
    print(f"  Implied CAGR (sequential equity curve): {full['cagr_pct']}%")
    print(f"  Latest rolling Sharpe (trade-based, not annualized): {full['rolling_sharpe_latest']}")
    print(f"  Current drawdown from peak: {full['current_drawdown_pct']}%")
    print(f"  Trade duration distribution: {full['trade_duration_distribution']}")
    print(f"  Expectancy distribution: {full['expectancy_distribution']}")

    print(
        "\nReminder: this is the only number in this project scored against data the "
        "strategy design never saw. Anthropic/Claude did not place these trades -- "
        "they are hypothetical, logged the day each signal fired, and require no "
        "manual bookkeeping (see paper_trading.py)."
    )


def run_stats_validation(signal_fn=None, label: str = "trend-following (strategy.py)"):
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    print(f"Fetched {len(raw_data)}/{len(config.WATCHLIST)} symbols. Computing indicators...")
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    print(f"Running full-history backtest ({label}) to collect trade returns for statistical testing...")
    trades = backtester.run_backtest(enriched, signal_fn=signal_fn)
    returns = [t["net_return_pct"] for t in trades]
    print(f"{len(returns)} trades collected.\n")

    report = stats_validation.full_report(returns)
    print(f"=== T-test (mean trade return vs zero) -- {label} ===")
    for k, v in report["t_test"].items():
        print(f"  {k}: {v}")

    print(f"\n=== Bootstrap confidence interval (mean return & win rate) -- {label} ===")
    for k, v in report["bootstrap"].items():
        print(f"  {k}: {v}")

    print(
        "\nCaveat (read stats_validation.py's docstring for the full version): trades "
        "from the same backtest are not strictly independent samples -- overlapping "
        "holding periods and shared market exposure violate the i.i.d. assumption these "
        "tests rely on. Treat the p-value/CI as a rough signal-vs-noise check, not a "
        "rigorous proof."
    )


def run_montecarlo_mr():
    """
    Monte Carlo simulation (stats_validation.monte_carlo_paths) over
    mean-reversion's full-history backtested trades -- shows a distribution
    of plausible equity outcomes from resampling this exact trade sequence,
    not just the one path history happened to produce.
    """
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    print("Running full-history backtest (mean-reversion) to collect trade returns...")
    trades = backtester.run_backtest(enriched, signal_fn=strategy_meanreversion.generate_signal)
    returns = [t["net_return_pct"] for t in trades]
    print(f"{len(returns)} trades collected.\n")

    result = stats_validation.monte_carlo_paths(returns, starting_capital=config.RISK_PARAMS["capital"])
    print("=== Monte Carlo simulation (1000 resamples of the historical trade sequence) ===")
    for k, v in result.items():
        print(f"  {k}: {v}")

    print(
        "\nRead this as: 'if these same trades had happened in a different order/mix, "
        "here's the plausible range of outcomes' -- NOT a forecast of future market "
        "behavior. A wide gap between the p5 and p95 final-equity outcomes means the "
        "single historical backtest number is fragile to sequencing luck."
    )


def run_sensitivity_mr():
    """
    Coarse parameter-sensitivity check (review's Phase 2/3 request): re-runs
    the mean-reversion backtest across a small grid of stop/target ATR
    multiples near the currently configured values, to see whether results
    are a stable plateau or a knife-edge that only looks good at exactly
    the hardcoded numbers -- a classic overfitting warning sign.
    """
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    grid = [
        {"stop_atr_multiple": 2.0, "target_atr_multiple": 2.0},
        {"stop_atr_multiple": 2.5, "target_atr_multiple": 2.5},  # current default
        {"stop_atr_multiple": 3.0, "target_atr_multiple": 3.0},
        {"stop_atr_multiple": 2.0, "target_atr_multiple": 3.0},
        {"stop_atr_multiple": 2.5, "target_atr_multiple": 3.5},
    ]

    original = dict(strategy_meanreversion.MR_PARAMS)
    print("Running mean-reversion backtest across a small parameter grid...\n")
    print(f"{'stop x':>8} {'target x':>10} {'trades':>8} {'win %':>8} {'avg net %':>10}")
    try:
        for params in grid:
            strategy_meanreversion.MR_PARAMS.update(params)
            trades = backtester.run_backtest(enriched, signal_fn=strategy_meanreversion.generate_signal)
            returns = [t["net_return_pct"] for t in trades]
            win_rate = round(sum(1 for r in returns if r > 0) / len(returns) * 100, 1) if returns else None
            avg_ret = round(sum(returns) / len(returns), 2) if returns else None
            marker = " <- current default" if params == {"stop_atr_multiple": 2.5, "target_atr_multiple": 2.5} else ""
            print(f"{params['stop_atr_multiple']:>8} {params['target_atr_multiple']:>10} "
                  f"{len(trades):>8} {str(win_rate):>8} {str(avg_ret):>10}{marker}")
    finally:
        strategy_meanreversion.MR_PARAMS.update(original)  # always restore, even if a run raises

    print(
        "\nWhat to look for: if win rate / avg return swing wildly between adjacent rows "
        "(e.g. 2.0/2.0 is great but 2.5/2.5 or 3.0/3.0 are much worse), the current "
        "settings may be a lucky knife-edge rather than a robust edge. A stable plateau "
        "across nearby values is a healthier sign."
    )


def run_backtest_oos_rs():
    """
    Out-of-sample comparison: mean-reversion WITH an added relative-strength
    gate (must not be lagging the Nifty 50 over the same lookback window)
    vs. without. This is how you decide whether relative_strength.gate_ok()
    is worth promoting to a live gate -- the same bar the regime filter had
    to clear before it went live. NOT wired into live signals regardless of
    what this shows, until you decide to change that yourself.
    """
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    rs_gated_fn = relative_strength.make_rs_gated_signal_fn(strategy_meanreversion.generate_signal)

    for label, fn in [
        ("mean-reversion, WITHOUT relative-strength gate (current live behavior)", strategy_meanreversion.generate_signal),
        ("mean-reversion, WITH relative-strength gate (EXPERIMENTAL, not live)", rs_gated_fn),
    ]:
        print(f"\nRunning OUT-OF-SAMPLE backtest -- {label}...")
        split = backtester.train_test_split_backtest(enriched, train_frac=0.7, signal_fn=fn)
        for period_name, trades in [("TRAIN", split["train"]), ("TEST", split["test"])]:
            print(f"  === {period_name} ===")
            for k, v in backtester.summary_stats(trades).items():
                print(f"    {k}: {v}")

    print(
        "\nWhat to look for: does the RS-gated version's TEST result improve on (or at "
        "least not meaningfully hurt) the ungated version's TEST result? If it clearly "
        "helps, that's the evidence needed to consider wiring relative_strength.gate_ok() "
        "into live signals; if it doesn't, leave it as informational-only."
    )


def run_portfolio_backtest_oos_rs():
    """
    Same comparison as run_backtest_oos_rs(), but using the realistic
    shared-capital vectorbt engine (portfolio_backtester.py) instead of
    backtester.py's simplified per-symbol engine. backtester.py's own
    equity-curve/drawdown numbers become unreliable at high trade counts
    (it naively compounds one imaginary all-in position sequentially
    through every trade across the whole watchlist) -- this flag avoids
    that artifact entirely and matches the SAME engine that validated
    mean-reversion+regime going live in the first place, so its Sharpe /
    total return / profit factor numbers are directly comparable to your
    earlier --portfolio-backtest-oos-mr / --portfolio-backtest-folds-mr
    results.
    """
    print(f"Fetching {config.STRATEGY_PARAMS['backtest_lookback_days']} days of historical data for watchlist...")
    raw_data, _instrument_map = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    if not raw_data:
        print("No data fetched -- check your Kite credentials/token (run kite_auth.py) and try again.")
        sys.exit(1)

    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    _prepare_regime(lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"])

    rs_gated_fn = relative_strength.make_rs_gated_signal_fn(strategy_meanreversion.generate_signal)

    for label, fn in [
        ("mean-reversion, WITHOUT relative-strength gate (current live behavior)", strategy_meanreversion.generate_signal),
        ("mean-reversion, WITH relative-strength gate (EXPERIMENTAL, not live)", rs_gated_fn),
    ]:
        print(f"\nRunning OUT-OF-SAMPLE PORTFOLIO backtest (vectorbt, shared capital) -- {label}...")
        split = portfolio_backtester.run_portfolio_backtest_oos(enriched, train_frac=0.7, signal_fn=fn)
        for period_name in ("train", "test"):
            pf = split.get(period_name)
            print(f"  === {period_name.upper()} ===")
            if pf is None:
                print("    Not enough history in this slice to run a simulation.")
                continue
            portfolio_backtester.print_report(pf)

    print(
        "\nWhat to look for: same question as the simplified comparison, but on numbers "
        "that actually reflect shared capital, realistic position sizing, and exposure -- "
        "does the RS-gated version's TEST Sharpe / total return / profit factor improve on "
        "(or at least not meaningfully hurt) the ungated version's TEST result? That's the "
        "bar RS gating needs to clear before it's worth promoting to live signals -- the "
        "same bar the regime filter itself had to clear."
    )


if __name__ == "__main__":
    if "--paper-report" in sys.argv:
        run_paper_report()
    elif "--stats-mr" in sys.argv:
        run_stats_validation(strategy_meanreversion.generate_signal, label="mean-reversion (strategy_meanreversion.py, EXPERIMENTAL)")
    elif "--stats" in sys.argv:
        run_stats_validation(strategy.generate_signal, label="trend-following (strategy.py)")
    elif "--montecarlo-mr" in sys.argv:
        run_montecarlo_mr()
    elif "--sensitivity-mr" in sys.argv:
        run_sensitivity_mr()
    elif "--portfolio-backtest-oos-mr-rs" in sys.argv:
        run_portfolio_backtest_oos_rs()
    elif "--backtest-oos-mr-rs" in sys.argv:
        run_backtest_oos_rs()
    elif "--backtest-oos-mr" in sys.argv:
        run_backtest_oos(strategy_meanreversion.generate_signal, label="mean-reversion (strategy_meanreversion.py, EXPERIMENTAL)")
    elif "--backtest-oos" in sys.argv:
        run_backtest_oos(strategy.generate_signal, label="trend-following (strategy.py)")
    elif "--backtest" in sys.argv:
        run_backtest()
    elif "--portfolio-backtest-oos-mr" in sys.argv:
        run_portfolio_backtest_oos(strategy_meanreversion.generate_signal, label="mean-reversion (strategy_meanreversion.py, EXPERIMENTAL)")
    elif "--portfolio-backtest-oos" in sys.argv:
        run_portfolio_backtest_oos(strategy.generate_signal, label="trend-following (strategy.py)")
    elif "--portfolio-backtest-folds-mr" in sys.argv:
        run_portfolio_backtest_folds(strategy_meanreversion.generate_signal, label="mean-reversion (strategy_meanreversion.py, EXPERIMENTAL)")
    elif "--portfolio-backtest-folds" in sys.argv:
        run_portfolio_backtest_folds(strategy.generate_signal, label="trend-following (strategy.py)")
    elif "--portfolio-backtest-mr" in sys.argv:
        run_portfolio_backtest(strategy_meanreversion.generate_signal, label="mean-reversion, EXPERIMENTAL")
    elif "--portfolio-backtest" in sys.argv:
        run_portfolio_backtest()
    else:
        run_daily_signals()
