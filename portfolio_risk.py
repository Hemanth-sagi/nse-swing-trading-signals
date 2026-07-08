"""
Portfolio-level correlation and beta awareness -- upgrades the static
sector-count cap (portfolio_construction.py) with an actual quantitative
check: how correlated are your currently open positions' daily returns,
and what's the portfolio's approximate beta to the Nifty 50?

WHY THIS EXISTS: the external review's major weakness #6 was fair that a
sector cap alone doesn't catch everything -- two stocks in DIFFERENT
sectors can still move together almost identically (a large private bank
and a large NBFC often do), and "5 different sectors" that are all
high-beta cyclicals isn't actually diversified against a broad market
drawdown.

WHAT THIS DOES:
  1. Pairwise correlation gate: blocks a candidate BUY if its trailing daily
     returns are highly correlated (>= max_correlation) with an already-open
     paper position's returns.
  2. Informational portfolio beta report: average beta of open positions vs
     the Nifty 50, shown alongside signals regardless of whether the
     correlation gate is enabled.

WHAT THIS DOES NOT DO, stated plainly: this is NOT a full mean-variance /
covariance portfolio optimizer, does not compute portfolio VaR, and the
correlation gate has NOT been separately validated via a fresh walk-forward
backtest the way the market-regime filter was -- portfolio_backtester.py
doesn't currently model rejecting a trade based on what OTHER positions
happen to be open at the time (that would require simulating the gate's
path-dependent effect on which trades are taken, a materially bigger
project). This is a live-only heuristic layered on top of the
already-validated strategy, the same epistemic status as the static sector
map it extends -- which is why it defaults OFF in config until you've
watched it operate for a while and decided you want it gating real
decisions, not just reporting.
"""
import numpy as np
import pandas as pd

import config


def _returns_series(df: pd.DataFrame, window: int = 60) -> pd.Series:
    d = df.tail(window + 1).copy()
    d = d.set_index(pd.to_datetime(d["date"]).dt.normalize())
    return d["close"].pct_change().dropna()


def pairwise_correlation(df_a: pd.DataFrame, df_b: pd.DataFrame, window: int = 60) -> float:
    """Pearson correlation of trailing daily returns between two symbols'
    price histories, aligned by date. None if fewer than 10 overlapping
    days of data are available (too little to mean anything)."""
    ra, rb = _returns_series(df_a, window), _returns_series(df_b, window)
    aligned = pd.concat([ra, rb], axis=1, join="inner").dropna()
    if len(aligned) < 10:
        return None
    corr = aligned.iloc[:, 0].corr(aligned.iloc[:, 1])
    return round(float(corr), 3) if corr is not None and not np.isnan(corr) else None


def beta_vs_index(df: pd.DataFrame, index_df: pd.DataFrame, window: int = 60) -> float:
    """cov(stock, index) / var(index) over trailing daily returns. None if
    there isn't enough overlapping history."""
    if df is None or index_df is None or df.empty or index_df.empty:
        return None
    r_stock = _returns_series(df, window)
    r_index = _returns_series(index_df, window)
    aligned = pd.concat([r_stock, r_index], axis=1, join="inner").dropna()
    if len(aligned) < 10:
        return None
    cov = aligned.iloc[:, 0].cov(aligned.iloc[:, 1])
    var = aligned.iloc[:, 1].var()
    if not var or np.isnan(var):
        return None
    return round(float(cov / var), 2)


def check_correlation_limit(symbol: str, df: pd.DataFrame, open_positions: list,
                             enriched_data: dict, window: int = None) -> tuple:
    """
    Returns (ok: bool, reason: str|None). Fails open (True, None) if the
    gate is disabled in config, there are no open positions to compare
    against, the candidate's own data is missing, or there isn't enough
    overlapping history with a given open position to judge -- consistent
    with how portfolio_construction.check_sector_limit() and
    regime.is_bull() handle missing data.
    """
    params = config.PORTFOLIO_RISK_PARAMS
    if not params.get("enabled", False):
        return True, None
    if not open_positions or df is None or df.empty:
        return True, None

    window = window or params.get("correlation_window_days", 60)
    max_corr = params.get("max_correlation", 0.75)

    for pos in open_positions:
        other_symbol = pos["symbol"]
        if other_symbol == symbol:
            continue
        other_df = enriched_data.get(other_symbol)
        if other_df is None or other_df.empty:
            continue
        corr = pairwise_correlation(df, other_df, window=window)
        if corr is not None and corr >= max_corr:
            return False, (
                f"correlation gate: {symbol} is {corr:.2f} correlated with already-open "
                f"{other_symbol} (trailing {window}d), max allowed is {max_corr}"
            )
    return True, None


def filter_by_correlation_limit(signals: list, open_positions: list,
                                 enriched_data: dict, window: int = None) -> tuple:
    """
    Splits BUY signals into (allowed, blocked) based on the correlation
    gate. blocked is a list of (signal, reason) tuples, same shape as
    portfolio_construction.filter_by_sector_limit() for consistency. Only
    has any effect if config.PORTFOLIO_RISK_PARAMS['enabled'] is True.
    """
    allowed, blocked = [], []
    provisional = list(open_positions)
    for sig in signals:
        if sig.get("signal") != "BUY":
            allowed.append(sig)
            continue
        df = enriched_data.get(sig["symbol"])
        ok, reason = check_correlation_limit(sig["symbol"], df, provisional, enriched_data, window=window)
        if ok:
            allowed.append(sig)
            provisional.append({"symbol": sig["symbol"]})
        else:
            blocked.append((sig, reason))
    return allowed, blocked


def portfolio_beta_report(open_positions: list, enriched_data: dict,
                           index_df: pd.DataFrame, window: int = None) -> dict:
    """
    Informational only, always computed regardless of whether the
    correlation gate is enabled -- equal-weighted average beta of currently
    open positions vs the Nifty 50 (doesn't know your actual position
    sizes, just the position list from paper_trading.open_positions_only()).
    """
    window = window or config.PORTFOLIO_RISK_PARAMS.get("correlation_window_days", 60)
    betas = {}
    for pos in open_positions:
        df = enriched_data.get(pos["symbol"])
        if df is None:
            continue
        b = beta_vs_index(df, index_df, window=window)
        if b is not None:
            betas[pos["symbol"]] = b
    if not betas:
        return {"portfolio_beta_avg": None, "per_symbol": {}}
    return {
        "portfolio_beta_avg": round(sum(betas.values()) / len(betas), 2),
        "per_symbol": betas,
    }
