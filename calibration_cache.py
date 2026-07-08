"""
Caches the historical win-rate-by-confidence (renamed user-facing as
"Signal Strength" -- see telegram_notifier.py) calibration, so a live daily
run can attach real historical context to each signal without re-running a
full backtest every single time.

Why a cache at all: `strategy_meanreversion.py`'s scoring is a fixed
weighted sum of independent boolean conditions -- it can only ever take a
few discrete values (0.65, 0.70, 1.0), and the review correctly pointed out
this is a rule-count, not a probability. Recomputing what those specific
levels HISTORICALLY translated to in win rate, and showing that alongside
the score, is the cheapest way to make the number mean something empirical
rather than purely definitional. Running the full backtest that produces
that calibration is expensive (~50 symbols x up to 2000 days of history via
Kite Connect) -- not something to redo on every daily pipeline run, hence
the cache with a multi-day refresh interval (config.CALIBRATION_CACHE_PARAMS).
"""
import json
import os
from datetime import datetime, timedelta

import config

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calibration_cache.json")


def _load_cache() -> dict:
    if not os.path.exists(CACHE_FILE):
        return {}
    try:
        with open(CACHE_FILE) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_cache(cache: dict) -> None:
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)


def _is_fresh(fetched_at_iso: str) -> bool:
    fetched_at = datetime.fromisoformat(fetched_at_iso)
    max_age = timedelta(days=config.CALIBRATION_CACHE_PARAMS.get("max_age_days", 7))
    return datetime.utcnow() - fetched_at < max_age


def refresh(signal_fn, label: str = "mean-reversion") -> dict:
    """
    Runs a full backtest + calibration_report over the configured backtest
    lookback window, and caches {strength_value_str: {trades, win_rate_pct,
    avg_net_return_pct}}. Deliberately imports backtester/data_fetcher/
    indicators lazily so importing this module doesn't require a live Kite
    session (only calling refresh() does).
    """
    import backtester
    import data_fetcher
    import indicators

    raw_data, _ = data_fetcher.fetch_watchlist_history(
        lookback_days=config.STRATEGY_PARAMS["backtest_lookback_days"]
    )
    enriched = {sym: indicators.add_indicators(df) for sym, df in raw_data.items()}
    trades = backtester.run_backtest(enriched, signal_fn=signal_fn)
    calibration = backtester.calibration_report(trades)

    # calibration_report buckets into ranges (e.g. "0.6-0.7"), but this
    # strategy's scores are discrete exact values -- key by the exact
    # rounded confidence values actually observed in the trade list instead,
    # which is more precise for a live lookup than the bucket it falls in.
    by_exact_value = {}
    for t in trades:
        by_exact_value.setdefault(t["confidence"], []).append(t)

    calibration_by_value = {}
    for value, trade_list in by_exact_value.items():
        wins = [t for t in trade_list if t["win"]]
        calibration_by_value[str(value)] = {
            "trades": len(trade_list),
            "win_rate_pct": round(len(wins) / len(trade_list) * 100, 1),
            "avg_net_return_pct": round(sum(t["net_return_pct"] for t in trade_list) / len(trade_list), 2),
        }

    cache = _load_cache()
    cache[label] = {
        "fetched_at": datetime.utcnow().isoformat(),
        "by_strength_value": calibration_by_value,
        "bucketed": calibration.to_dict(orient="records") if not calibration.empty else [],
    }
    _save_cache(cache)
    return cache[label]


def get_context(signal_fn=None, label: str = "mean-reversion", auto_refresh: bool = True) -> dict:
    """
    Returns the cached calibration for `label`, refreshing first if stale
    (or absent) and auto_refresh is True. If no signal_fn is given and the
    cache needs a refresh, returns {} rather than guessing which strategy
    to backtest.
    """
    cache = _load_cache()
    entry = cache.get(label)

    if entry and _is_fresh(entry["fetched_at"]):
        return entry
    if not auto_refresh or signal_fn is None:
        return entry or {}

    try:
        return refresh(signal_fn, label=label)
    except Exception as e:
        print(f"[warn] calibration cache refresh failed: {e}")
        return entry or {}


def win_rate_for_strength(strength_value: float, context: dict = None, signal_fn=None, label: str = "mean-reversion") -> dict:
    """Convenience lookup: historical win rate/avg return for one exact
    strength value, or {} if no data exists for it yet."""
    context = context if context is not None else get_context(signal_fn=signal_fn, label=label)
    return context.get("by_strength_value", {}).get(str(strength_value), {})
