"""
Relative strength: how has this stock performed against the broader market
(Nifty 50) and its own sector peers over a recent lookback window, instead
of just looking at the stock in isolation?

WHY THIS EXISTS: this was the concrete next step identified when discussing
how a professional trader actually reads a chart -- they don't just ask "is
this stock oversold," they ask whether it's oversold because the WHOLE
MARKET is correcting equally, or because this specific stock is genuinely
lagging (or leading) its peers. Computed entirely from data already being
fetched (Nifty 50 index history via regime.py, sector peers via
portfolio_construction.py's static sector map) -- no new external data
source required, unlike VIX or true market breadth (see README known
limitations for why those were NOT attempted).

TWO SEPARATE USES, deliberately kept separate:

1. INFORMATIONAL annotation on every live signal (annotate_signals) --
   shown in the Telegram message and console output. Purely descriptive.
   Does NOT change which signals fire, their confidence score, sizing, or
   anything else about the live pipeline.

2. An EXPERIMENTAL additional gate (gate_ok / make_rs_gated_signal_fn),
   tested via backtest comparison ONLY (main.py's --backtest-oos-mr-rs and
   --portfolio-backtest-oos-mr-rs flags) -- requiring a BUY candidate to
   not be lagging the Nifty 50 over the same window. This is NOT wired
   into live signal generation. It only becomes a live gate if you look at
   the OOS comparison and decide it actually helps -- the same bar the
   regime filter had to clear before it went live.

LIMITATION, stated plainly: sector relative strength (vs. other watchlist
names in the same static sector) is informational-only here. Backtesting
it properly would require reconstructing the full watchlist's aligned
return matrix at every single historical day (not just one symbol's own
history), which is a bigger project than this first cut attempts -- see
README's known limitations. Only the Nifty-vs-stock comparison is
backtestable with the module-level date-indexed lookup pattern below
(same no-lookahead approach as regime.py: every lookup filters to dates
<= the day in question).
"""
import pandas as pd

import portfolio_construction

_INDEX_HISTORY = pd.DataFrame()


def set_index_history(df: pd.DataFrame) -> None:
    """Call once per run (see main.py's _prepare_regime) with the Nifty 50's
    raw OHLCV history -- the same fetch already done for regime.py, reused
    here rather than fetched twice."""
    global _INDEX_HISTORY
    _INDEX_HISTORY = df.copy() if df is not None and not df.empty else pd.DataFrame()


def _return_over(df: pd.DataFrame, lookback: int) -> float:
    """% return of df['close'] from `lookback` trading days ago to the most
    recent row. None if there isn't enough history yet."""
    if df is None or len(df) < lookback + 1:
        return None
    closes = df["close"].values
    start, end = float(closes[-(lookback + 1)]), float(closes[-1])
    if start <= 0:
        return None
    return round((end - start) / start * 100, 2)


def index_return_as_of(date, lookback: int = 20) -> float:
    """
    Nifty 50's own % return over `lookback` trading days, using only index
    data up to and including `date` -- safe to call inside a historical
    backtest loop with no lookahead, same pattern as regime.is_bull().
    """
    if _INDEX_HISTORY.empty:
        return None
    d = pd.Timestamp(date).normalize()
    idx_dates = pd.to_datetime(_INDEX_HISTORY["date"]).dt.normalize()
    sub = _INDEX_HISTORY[idx_dates <= d]
    return _return_over(sub, lookback)


def stock_return_as_of(df: pd.DataFrame, lookback: int = 20) -> float:
    """Stock's own % return over the most recent `lookback` rows in df."""
    return _return_over(df, lookback)


def sector_peers_return(symbol: str, enriched_data: dict, lookback: int = 20) -> float:
    """
    Average % return of OTHER watchlist symbols in the same static sector
    (portfolio_construction.SECTOR_MAP) over the same lookback, each as of
    their own latest available row. LIVE-SIGNAL USE ONLY -- not used inside
    the backtest loop (see module docstring's limitation note).
    """
    sector = portfolio_construction.sector_for(symbol)
    if sector == "Unclassified":
        return None
    peer_returns = []
    for other_symbol, other_df in enriched_data.items():
        if other_symbol == symbol:
            continue
        if portfolio_construction.sector_for(other_symbol) != sector:
            continue
        r = _return_over(other_df, lookback)
        if r is not None:
            peer_returns.append(r)
    if not peer_returns:
        return None
    return round(sum(peer_returns) / len(peer_returns), 2)


def compute(symbol: str, df: pd.DataFrame, enriched_data: dict, lookback: int = 20) -> dict:
    """Full relative-strength context for one symbol -- used by
    annotate_signals(). Every field can be None if there isn't enough
    history yet; callers should handle that (see telegram_notifier.py)."""
    stock_ret = stock_return_as_of(df, lookback)
    nifty_ret = index_return_as_of(df.iloc[-1]["date"], lookback) if df is not None and not df.empty else None
    sector = portfolio_construction.sector_for(symbol)
    sector_ret = sector_peers_return(symbol, enriched_data, lookback)

    rs_vs_nifty = round(stock_ret - nifty_ret, 2) if stock_ret is not None and nifty_ret is not None else None
    rs_vs_sector = round(stock_ret - sector_ret, 2) if stock_ret is not None and sector_ret is not None else None

    return {
        "lookback_days": lookback,
        "stock_return_pct": stock_ret,
        "nifty_return_pct": nifty_ret,
        "rs_vs_nifty_pct": rs_vs_nifty,
        "outperforming_nifty": (rs_vs_nifty > 0) if rs_vs_nifty is not None else None,
        "sector": sector,
        "sector_peer_return_pct": sector_ret,
        "rs_vs_sector_pct": rs_vs_sector,
        "outperforming_sector": (rs_vs_sector > 0) if rs_vs_sector is not None else None,
    }


def annotate_signals(signals: list, enriched_data: dict, lookback: int = 20) -> list:
    """
    Adds a 'relative_strength' dict to every signal, mutating and returning
    the same list. Purely informational -- does not touch confidence,
    signal type, stop/target, or sizing.
    """
    for sig in signals:
        df = enriched_data.get(sig["symbol"])
        if df is None or df.empty:
            sig["relative_strength"] = None
            continue
        sig["relative_strength"] = compute(sig["symbol"], df, enriched_data, lookback=lookback)
    return signals


def gate_ok(symbol: str, df: pd.DataFrame, lookback: int = 20) -> bool:
    """
    EXPERIMENTAL -- used only by the backtest comparison flags
    (--backtest-oos-mr-rs / --portfolio-backtest-oos-mr-rs), never by live
    signal generation. True if the stock's return over the lookback window
    is >= the Nifty 50's own return over the same window (i.e. not lagging
    the broader market it's supposedly about to bounce within). Fails OPEN
    (returns True, doesn't block) on missing data, consistent with how
    regime.is_bull() and portfolio_construction.check_sector_limit() treat
    missing/unclassified data.
    """
    if df is None or df.empty:
        return True
    stock_ret = stock_return_as_of(df, lookback)
    nifty_ret = index_return_as_of(df.iloc[-1]["date"], lookback)
    if stock_ret is None or nifty_ret is None:
        return True
    return stock_ret >= nifty_ret


def make_rs_gated_signal_fn(base_signal_fn, lookback: int = 20):
    """
    Wraps a (symbol, df) -> signal-dict function (e.g.
    strategy_meanreversion.generate_signal) so a BUY only survives if it
    also passes gate_ok(). For the backtest comparison ONLY -- see module
    docstring. Downgrades a blocked BUY to NO_SIGNAL rather than raising or
    dropping it, keeping the same dict shape backtester.py expects.
    """
    def wrapped(symbol, df):
        sig = base_signal_fn(symbol, df)
        if sig is None or sig.get("signal") != "BUY":
            return sig
        if gate_ok(symbol, df, lookback=lookback):
            return sig
        sig = dict(sig)
        sig["signal"] = "NO_SIGNAL"
        sig["reasons"] = []
        sig["stop_loss"] = None
        sig["target"] = None
        sig["sizing"] = None
        return sig
    return wrapped
