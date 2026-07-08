"""
Performance analytics over the paper-trading forward-test track record
(see paper_trading.py). Everything here operates on CLOSED paper trades --
i.e. genuine forward-tested outcomes, not backtest output.

Honesty notes:
- "Rolling Sharpe" here is computed directly from the sequence of per-trade
  returns (mean/std * sqrt(window)), NOT annualized against a fixed time
  frequency, because trades are not evenly spaced in calendar time. Treat
  it as a relative "is recent trade quality improving or degrading"
  signal, not a textbook annualized Sharpe ratio.
- The equity curve used for rolling CAGR/drawdown compounds trades
  SEQUENTIALLY in exit-date order, same simplification backtester.py uses
  (and the same caveat applies: if multiple positions were open
  concurrently, this is not a literal replay of shared-capital compounding
  -- portfolio_backtester.py's vectorbt engine is the correct tool for
  that question on backtest data; there is no live-forward equivalent of
  it yet since paper positions aren't currently capital-constrained
  against each other).
"""
from datetime import datetime

import numpy as np

try:
    from scipy import stats as _scipy_stats
except ImportError:
    _scipy_stats = None


def _closed_sorted(positions: list) -> list:
    closed = [p for p in positions if p.get("status") == "closed" and p.get("exit_date")]
    return sorted(closed, key=lambda p: p["exit_date"])


def rolling_sharpe(positions: list, window: int = 10) -> list:
    """Returns [{"exit_date":..., "rolling_sharpe": float}] using a trailing
    window of per-trade returns. None where fewer than `window` trades have
    happened yet."""
    closed = _closed_sorted(positions)
    returns = [p["return_pct"] for p in closed]
    out = []
    for i in range(len(closed)):
        if i + 1 < window:
            out.append({"exit_date": closed[i]["exit_date"], "rolling_sharpe": None})
            continue
        window_returns = returns[i + 1 - window: i + 1]
        std = np.std(window_returns, ddof=1) if len(window_returns) > 1 else 0
        sharpe = (np.mean(window_returns) / std * np.sqrt(window)) if std > 0 else None
        out.append({"exit_date": closed[i]["exit_date"], "rolling_sharpe": round(sharpe, 3) if sharpe is not None else None})
    return out


def equity_curve(positions: list, starting_value: float = 100.0) -> list:
    """Sequential compounding equity curve (see module docstring caveat).
    Returns [{"exit_date":..., "equity": float}]."""
    closed = _closed_sorted(positions)
    equity = starting_value
    curve = []
    for p in closed:
        equity *= (1 + p["return_pct"] / 100)
        curve.append({"exit_date": p["exit_date"], "equity": round(equity, 2)})
    return curve


def rolling_drawdown(positions: list) -> list:
    """Returns [{"exit_date":..., "drawdown_pct": float}] -- drawdown from
    the running peak of the sequential equity curve, as of each trade."""
    curve = equity_curve(positions)
    out, peak = [], None
    for point in curve:
        peak = point["equity"] if peak is None else max(peak, point["equity"])
        dd = (peak - point["equity"]) / peak * 100 if peak else 0.0
        out.append({"exit_date": point["exit_date"], "drawdown_pct": round(dd, 2)})
    return out


def rolling_cagr(positions: list) -> float:
    """CAGR implied by the sequential equity curve from the first to the
    most recent closed trade. Returns None with fewer than 2 closed trades
    or if the elapsed period is under a day."""
    closed = _closed_sorted(positions)
    if len(closed) < 2:
        return None
    curve = equity_curve(positions)
    start_date = datetime.fromisoformat(str(closed[0]["exit_date"]))
    end_date = datetime.fromisoformat(str(closed[-1]["exit_date"]))
    days = (end_date - start_date).days
    if days < 1:
        return None
    years = days / 365.25
    start_equity, end_equity = 100.0, curve[-1]["equity"]
    if start_equity <= 0 or years <= 0:
        return None
    cagr = ((end_equity / start_equity) ** (1 / years) - 1) * 100
    return round(cagr, 2)


def monthly_returns_table(positions: list) -> dict:
    """{"YYYY-MM": {"trades", "win_rate_pct", "avg_return_pct", "total_pnl"}}
    -- same shape as paper_trading.monthly_report()["by_month"], provided
    here too so analytics.py can be used standalone."""
    closed = _closed_sorted(positions)
    by_month = {}
    for p in closed:
        month = str(p["exit_date"])[:7]
        by_month.setdefault(month, []).append(p)

    table = {}
    for month, trades in sorted(by_month.items()):
        wins = [t for t in trades if t["pnl"] > 0]
        table[month] = {
            "trades": len(trades),
            "win_rate_pct": round(len(wins) / len(trades) * 100, 1),
            "avg_return_pct": round(sum(t["return_pct"] for t in trades) / len(trades), 2),
            "total_pnl": round(sum(t["pnl"] for t in trades), 2),
        }
    return table


def trade_duration_distribution(positions: list) -> dict:
    """Histogram of closed trades by holding-period bucket (days)."""
    closed = _closed_sorted(positions)
    buckets = {"1-5": 0, "6-10": 0, "11-15": 0, "16-20": 0, "21+": 0}
    for p in closed:
        d = p.get("days_held", 0)
        if d <= 5:
            buckets["1-5"] += 1
        elif d <= 10:
            buckets["6-10"] += 1
        elif d <= 15:
            buckets["11-15"] += 1
        elif d <= 20:
            buckets["16-20"] += 1
        else:
            buckets["21+"] += 1
    return buckets


def expectancy_distribution(positions: list) -> dict:
    """Distribution shape of per-trade returns: mean, std, skew, kurtosis
    (skew/kurtosis are None if scipy isn't installed), plus a coarse
    histogram. Skew/kurtosis matter here because expectancy alone hides
    whether returns are a few big wins carrying many small losses (positive
    skew) or the reverse (negative skew, the riskier shape) -- see
    stats_validation.py for a significance test on the mean itself."""
    closed = _closed_sorted(positions)
    returns = [p["return_pct"] for p in closed]
    if not returns:
        return {"trades": 0}

    arr = np.array(returns)
    buckets = {"<-5%": 0, "-5% to 0%": 0, "0% to 5%": 0, ">5%": 0}
    for r in returns:
        if r < -5:
            buckets["<-5%"] += 1
        elif r < 0:
            buckets["-5% to 0%"] += 1
        elif r < 5:
            buckets["0% to 5%"] += 1
        else:
            buckets[">5%"] += 1

    return {
        "trades": len(returns),
        "mean_return_pct": round(float(np.mean(arr)), 3),
        "std_return_pct": round(float(np.std(arr, ddof=1)), 3) if len(arr) > 1 else None,
        "skew": round(float(_scipy_stats.skew(arr)), 3) if _scipy_stats and len(arr) > 2 else None,
        "kurtosis": round(float(_scipy_stats.kurtosis(arr)), 3) if _scipy_stats and len(arr) > 3 else None,
        "histogram": buckets,
    }


def full_report(positions: list) -> dict:
    """Everything above, bundled -- what main.py's --paper-report prints."""
    return {
        "cagr_pct": rolling_cagr(positions),
        "monthly_returns": monthly_returns_table(positions),
        "trade_duration_distribution": trade_duration_distribution(positions),
        "expectancy_distribution": expectancy_distribution(positions),
        "rolling_sharpe_latest": (lambda rs: rs[-1]["rolling_sharpe"] if rs else None)(rolling_sharpe(positions)),
        "current_drawdown_pct": (lambda dd: dd[-1]["drawdown_pct"] if dd else None)(rolling_drawdown(positions)),
    }
