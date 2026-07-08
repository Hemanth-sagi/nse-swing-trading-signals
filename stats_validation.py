"""
Statistical significance testing -- the review flagged this as entirely
missing (Major Weakness #8, Phase 3 "Statistical Validation"). Operates on
a list of per-trade returns (e.g. from backtester.py's trade dicts, or
paper_trading.py's closed positions), and answers a narrower, more honest
question than a single expectancy number can: "is this mean return
distinguishable from zero/noise, and how much would it plausibly vary if
history had played out slightly differently?"

Two tools, deliberately kept simple rather than building a full quant-stats
suite:
  1. A one-sample t-test of mean trade return against zero (Major
     Weakness #8's "p-values").
  2. A bootstrap confidence interval on mean return and win rate (Phase
     3's "Monte Carlo simulation / bootstrap testing / confidence
     intervals").

IMPORTANT CAVEAT, read before trusting a p-value here: trade returns from
the SAME backtest are not independent, identically-distributed samples in
the strict statistical sense -- overlapping holding periods, shared market
exposure, and serial correlation across trades (e.g. many trades on the
same stock, or many stocks moving together in the same market regime) all
violate the i.i.d. assumption a textbook t-test relies on. Treat the
p-value as a rough signal-vs-noise gut check, not a rigorous proof of
significance. A p-value under 0.05 here should raise your confidence
somewhat; it should not be read as "5% chance this is due to luck" in the
strict frequentist sense, because the independence assumption doesn't
actually hold for overlapping/correlated trades.
"""
import numpy as np

try:
    from scipy import stats as _scipy_stats
except ImportError:
    _scipy_stats = None


def t_test_vs_zero(returns: list) -> dict:
    """One-sample t-test: is the mean trade return significantly different
    from zero? Requires scipy; returns an explanatory dict if unavailable."""
    if _scipy_stats is None:
        return {"error": "scipy not installed -- add scipy to requirements.txt and pip install"}
    if len(returns) < 2:
        return {"error": "need at least 2 trades"}

    arr = np.array(returns)
    t_stat, p_value = _scipy_stats.ttest_1samp(arr, 0)
    return {
        "n_trades": len(returns),
        "mean_return_pct": round(float(np.mean(arr)), 4),
        "t_stat": round(float(t_stat), 4),
        "p_value": round(float(p_value), 4),
        "significant_at_5pct": bool(p_value < 0.05),
    }


def bootstrap_ci(returns: list, n_boot: int = 5000, ci: float = 0.95, seed: int = 42) -> dict:
    """
    Bootstrap confidence interval on mean trade return and win rate: resample
    the trade list WITH replacement n_boot times, compute the statistic on
    each resample, and report the percentile interval. This asks "if history
    had dealt out a slightly different sequence of these same trades, how
    much would the headline number have wobbled?" -- a wide interval means
    the point estimate is fragile; a narrow one (that excludes zero) is a
    genuinely stronger signal than the point estimate alone.
    """
    if len(returns) < 5:
        return {"error": "need at least 5 trades for a meaningful bootstrap"}

    rng = np.random.default_rng(seed)
    arr = np.array(returns)
    n = len(arr)
    alpha = 1 - ci

    boot_means = np.empty(n_boot)
    boot_win_rates = np.empty(n_boot)
    for i in range(n_boot):
        sample = rng.choice(arr, size=n, replace=True)
        boot_means[i] = sample.mean()
        boot_win_rates[i] = (sample > 0).mean() * 100

    mean_lo, mean_hi = np.percentile(boot_means, [alpha / 2 * 100, (1 - alpha / 2) * 100])
    win_lo, win_hi = np.percentile(boot_win_rates, [alpha / 2 * 100, (1 - alpha / 2) * 100])

    return {
        "n_trades": n,
        "n_boot": n_boot,
        "ci_level": ci,
        "mean_return_pct_point_estimate": round(float(arr.mean()), 4),
        "mean_return_pct_ci": [round(float(mean_lo), 4), round(float(mean_hi), 4)],
        "mean_excludes_zero": bool(mean_lo > 0 or mean_hi < 0),
        "win_rate_pct_point_estimate": round(float((arr > 0).mean() * 100), 2),
        "win_rate_pct_ci": [round(float(win_lo), 2), round(float(win_hi), 2)],
    }


def monte_carlo_paths(returns: list, n_sims: int = 1000, starting_capital: float = None, seed: int = 7) -> dict:
    """
    Monte Carlo simulation (review's Phase 3 request), built as a direct
    extension of bootstrap_ci's resampling idea: instead of resampling to
    get a confidence interval on one summary statistic, resample the whole
    TRADE SEQUENCE with replacement n_sims times and simulate the resulting
    equity curve each time. This shows a DISTRIBUTION of plausible outcomes
    instead of the single equity curve one particular backtest happened to
    produce.

    IMPORTANT SCOPE NOTE: this reshuffles the ORDER and REPETITION of
    trades this exact strategy already produced historically -- it does
    NOT simulate a different market, different strategy, or different
    volatility regime. It answers "how much did the specific sequence of
    wins/losses in this one backtest matter to the final number?", which is
    a real and useful question, but a narrower one than "what could happen
    in a market we haven't seen" (which no resampling of past trades can
    tell you).
    """
    if len(returns) < 5:
        return {"error": "need at least 5 trades for a meaningful Monte Carlo simulation"}

    capital = starting_capital if starting_capital else 15000
    rng = np.random.default_rng(seed)
    arr = np.array(returns)
    n = len(arr)

    finals = np.empty(n_sims)
    max_dds = np.empty(n_sims)
    for i in range(n_sims):
        seq = rng.choice(arr, size=n, replace=True)
        equity = capital
        curve = [equity]
        for r in seq:
            equity *= (1 + r / 100)
            curve.append(equity)
        finals[i] = equity
        peak, max_dd = curve[0], 0.0
        for v in curve:
            peak = max(peak, v)
            max_dd = max(max_dd, (peak - v) / peak * 100)
        max_dds[i] = max_dd

    pctiles = [5, 25, 50, 75, 95]
    final_p = np.percentile(finals, pctiles)
    dd_p = np.percentile(max_dds, pctiles)

    return {
        "n_sims": n_sims,
        "n_trades_per_sim": n,
        "starting_capital": capital,
        "final_equity_percentiles": {f"p{p}": round(float(v), 0) for p, v in zip(pctiles, final_p)},
        "max_drawdown_pct_percentiles": {f"p{p}": round(float(v), 1) for p, v in zip(pctiles, dd_p)},
        "pct_sims_ending_below_starting_capital": round(float((finals < capital).mean() * 100), 1),
    }


def full_report(returns: list) -> dict:
    return {
        "t_test": t_test_vs_zero(returns),
        "bootstrap": bootstrap_ci(returns),
    }
