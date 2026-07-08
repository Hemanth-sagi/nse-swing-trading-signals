"""
The single script your cron job / Task Scheduler should call. Handles:

  1. Log any of today's executed trades into the local ledger (trade_ledger.py)
     -- this runs automatically here so dashboard.py's realized P&L stays
     complete without you having to remember to run it separately every day
  2. Filter the watchlist by fundamentals (fundamentals.py), if enabled
  3. Fetch price history via Kite Connect, fetch the Nifty 50 index for the
     market-regime filter, and compute signals using the mean-reversion
     strategy (strategy_meanreversion.py) -- this is the strategy that was
     validated via out-of-sample and walk-forward backtesting; trend-following
     (strategy.py) is NOT used for live signals as of this version
  4. Filter surviving BUY signals through a sector-concentration cap
     (portfolio_construction.py) against currently open paper positions
  5. Update the paper-trading forward test (paper_trading.py): evaluate
     open paper positions for stop-loss/target/time/trailing-stop exits
     using fresh price data, then open new paper positions for today's
     surviving BUY signals -- this is the ONLY validation layer in this
     project scored against data the strategy design never saw, because
     it hadn't happened yet
  6. Send you a Telegram notification, including each signal's Signal
     Strength score (BUY signals only fire at 65%, 70%, or 100% -- the
     scoring is a fixed weighted sum, not a continuous probability),
     its historically observed win rate at that exact score
     (calibration_cache.py), relative-strength context vs the Nifty 50
     and sector peers (relative_strength.py, informational), any
     paper-trade exits from today, any signals held back by the sector
     cap or (if enabled) the correlation gate (portfolio_risk.py), and
     the open-position portfolio's average beta vs the Nifty 50

Also computes (all off by default, see config.py):
  - relative_strength.py: RS vs Nifty/sector, informational annotation only
  - portfolio_risk.py: correlation gate (default OFF) + beta report (always on)
  - volatility_targeting.py: position-size scalar from index ATR% (default OFF)

Requires today's Kite access token already be set -- run `python
kite_auth.py` yourself each morning before this runs (tokens expire ~8:30 PM
IST daily and this pipeline does NOT auto-refresh them; that's a deliberate
choice to avoid storing your Zerodha password/TOTP secret on this machine --
see auto_kite_auth.py if you change your mind later).

If ANY stage fails, it tries to tell you so on Telegram rather than just
going quiet -- a system that fails silently is more dangerous than one
that's noisy about its own failures, because silence looks identical to
"nothing to report today."
"""
import os
import sys
import datetime
import traceback

import pandas as pd

import config
import token_store
import trade_ledger
import fundamentals
import data_fetcher
import indicators
import regime
import strategy_meanreversion
import relative_strength
import portfolio_risk
import volatility_targeting
import portfolio_construction
import paper_trading
import calibration_cache
import telegram_notifier

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run.log")
LOG_MAX_BYTES = 5 * 1024 * 1024  # 5 MB


def rotate_log_if_needed(log_path: str = LOG_FILE, max_bytes: int = LOG_MAX_BYTES) -> None:
    """
    Pure-Python log rotation, called once at the very start of main().
    Deliberately NOT done via a shell one-liner in crontab -- an earlier
    version of this used a `stat -f%z` check directly in the crontab
    command, and crontab treats an unescaped '%' as a newline inside the
    command field, silently splitting the command and feeding the rest as
    stdin instead of running it. Doing this in Python instead means
    there's no shell-escaping to get wrong; crontab just needs to call this
    script plainly.

    Keeps at most one rotated generation (run.log.1) alongside the live
    run.log -- caps total log disk usage at roughly 2x max_bytes instead of
    growing unboundedly forever.

    NOTE on an interaction worth knowing about: if you're running this via
    `cron ... >> run.log 2>&1`, the shell opens run.log in append mode
    BEFORE this script even starts, so this process's own stdout is bound
    to that file's underlying data by file descriptor, not by name.
    Renaming run.log to run.log.1 here does not hand this run a fresh file
    to write into -- it keeps appending to the same underlying data, now
    reachable under the new name. In practice, the run that TRIGGERS a
    rotation has its own output land in the archived run.log.1 alongside
    the old content it just displaced, and the NEXT run is the first to
    start writing into a genuinely empty run.log. Cosmetic quirk, not a
    functional problem -- total size still stays bounded either way.
    """
    try:
        if os.path.exists(log_path) and os.path.getsize(log_path) > max_bytes:
            os.replace(log_path, log_path + ".1")
    except OSError as e:
        print(f"[warn] log rotation check failed (non-fatal, continuing): {e}")


def check_token_freshness() -> tuple:
    """
    Returns (ok: bool, reason: str|None). Catches the single most common
    daily failure mode -- forgetting to run kite_auth.py that morning --
    with a specific, actionable message instead of a buried 401 traceback.
    """
    if not config.KITE_API_KEY:
        return False, "KITE_API_KEY not set. Check your .env file."
    if not config.KITE_ACCESS_TOKEN:
        return False, "No Kite access token found. Run `python kite_auth.py` this morning first."

    # Kite tokens expire daily (~8:30 PM IST). If the on-disk token was saved
    # on a different calendar day than today, it's guaranteed expired.
    if os.path.exists(token_store.TOKEN_FILE):
        saved_date = datetime.datetime.fromtimestamp(os.path.getmtime(token_store.TOKEN_FILE)).date()
        today = datetime.datetime.now().date()
        if saved_date != today:
            return False, (
                f"Kite access token on disk is from {saved_date}, not today ({today}). "
                "It has expired -- run `python kite_auth.py` again this morning."
            )

    return True, None


def main() -> None:
    rotate_log_if_needed()

    ok, reason = check_token_freshness()
    if not ok:
        msg = f"⚠️ Daily scan skipped: {reason}"
        print(msg)
        telegram_notifier.send_message(msg)
        sys.exit(1)

    try:
        kite = data_fetcher.get_kite_client()
        added = trade_ledger.append_new_trades(kite)
        if added:
            print(f"Logged {added} new trade(s) to the ledger.")

        watchlist = list(config.WATCHLIST)

        if config.FUNDAMENTAL_FILTERS.get("enabled"):
            print("Applying fundamentals filter...")
            passed, rejected = fundamentals.filter_watchlist(watchlist)
            print(f"  {len(passed)}/{len(watchlist)} passed.")
            for sym, reasons in rejected.items():
                print(f"  [excluded] {sym}: {', '.join(reasons)}")
            watchlist = passed

        if not watchlist:
            telegram_notifier.send_message(
                "\U0001F4CA Daily Swing Scan\nNo symbols passed the fundamentals filter today."
            )
            return

        print(f"Fetching historical data for {len(watchlist)} symbols...")
        raw_data, instrument_map = data_fetcher.fetch_watchlist_history(watchlist)
        if not raw_data:
            telegram_notifier.send_message(
                "\u26a0\ufe0f Daily scan: data fetch returned nothing. Check your Kite credentials/token."
            )
            return

        enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}

        print("Fetching Nifty 50 index history for market-regime filter...")
        index_df = regime.fetch_index_history(lookback_days=config.STRATEGY_PARAMS["lookback_days"])
        regime_series = regime.build_regime_series(index_df) if not index_df.empty else pd.Series(dtype=bool)
        strategy_meanreversion.set_regime_series(regime_series)
        if not regime_series.empty:
            latest = "BULL" if regime_series.iloc[-1] else "NOT BULL"
            print(f"Current market regime (as of {regime_series.index[-1].date()}): {latest}")

        relative_strength.set_index_history(index_df)

        if config.VOLATILITY_TARGETING_PARAMS.get("enabled", False):
            vol = volatility_targeting.index_volatility_scalar(index_df)
            strategy_meanreversion.set_volatility_scalar(vol["scalar"])
            print(f"Volatility-targeting scalar today: {vol['scalar']} ({vol.get('reason', '')})")
        else:
            strategy_meanreversion.set_volatility_scalar(1.0)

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
        telegram_notifier.send_message(message)
        print("Done.")

    except Exception as e:
        print(traceback.format_exc())
        telegram_notifier.send_message(f"\u26a0\ufe0f Daily scan crashed: {e}\nCheck logs on the machine.")
        sys.exit(1)


if __name__ == "__main__":
    main()
