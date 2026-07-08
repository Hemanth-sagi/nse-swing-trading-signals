# Stock Planner — NSE Swing-Trading Signal System

A personal, **notify-only** swing-trading system for NSE (India) equities.
It fetches official market data via Zerodha Kite Connect, computes technical
indicators, generates rule-based BUY signals with a transparent Signal
Strength score, validates itself with several layers of backtesting plus a
live paper-trading forward test, and pushes notifications to Telegram. A
local dashboard shows current holdings and realized/unrealized P&L.

This project has been through one round of external professional review
(see [External review & response](#external-review--response)) — strong
marks on engineering, an honest "not yet a proven edge" on the strategy
itself. Most of the review's recommendations have since been implemented
in some form (forward-testing, an automated exit engine, sector exposure
limits, statistical significance testing, signal calibration, relative
strength, portfolio correlation/beta, volatility targeting, Monte Carlo
simulation, parameter sensitivity); a smaller remaining set (new
third-party data sources like VIX or true market-wide breadth, adaptive
signal thresholds, cross-validated parameter optimization) has not — both
lists are documented in full, including which additions are live-by-default
vs. informational-only vs. off-by-default pending further validation.

**It does not place orders.** Every signal is a suggestion for a human to
act on (or ignore) manually. There is no auto-execution path anywhere in
this codebase.

This README is written for someone reviewing the system's design and
methodology, not just running it — it documents *what* each part does,
*why* it's built that way, and — importantly — **what has and hasn't been
validated**, including specific backtest results and known weaknesses.

---

## Table of contents

1. [Disclaimer](#disclaimer)
2. [System overview / data flow](#system-overview--data-flow)
3. [Data layer](#data-layer)
4. [Indicators](#indicators)
5. [Strategies](#strategies)
6. [Market regime filter](#market-regime-filter)
7. [Position sizing & risk management](#position-sizing--risk-management)
8. [Transaction cost model](#transaction-cost-model)
9. [Backtesting methodology](#backtesting-methodology)
10. [Validation results (what we actually found)](#validation-results-what-we-actually-found)
11. [Known limitations & open problems](#known-limitations--open-problems)
12. [External review & response](#external-review--response)
13. [Paper trading / forward-testing engine](#paper-trading--forward-testing-engine)
14. [Automated exit engine](#automated-exit-engine)
15. [Portfolio construction (sector limits)](#portfolio-construction-sector-limits)
16. [Relative strength](#relative-strength)
17. [Portfolio risk (correlation & beta)](#portfolio-risk-correlation--beta)
18. [Volatility targeting](#volatility-targeting)
19. [Signal Strength & calibration cache](#signal-strength--calibration-cache)
20. [Statistical validation](#statistical-validation)
21. [Notifications (Telegram)](#notifications-telegram)
22. [Dashboard](#dashboard)
23. [Trade ledger & realized P&L](#trade-ledger--realized-pl)
24. [Authentication & credentials](#authentication--credentials)
25. [Setup](#setup)
26. [Usage / CLI reference](#usage--cli-reference)
27. [Scheduling](#scheduling)
28. [File structure](#file-structure)
29. [Security notes](#security-notes)

---

## Disclaimer

This is not financial advice, and is not built or reviewed by a licensed
financial advisor. It is a personal decision-support tool. Nothing here
predicts future returns, and past backtest performance does not guarantee
future results — markets change regimes, and this system's own results
(documented below) show real strategy performance swinging significantly
across different historical windows. Anyone using this, or capital
decisions based on it, does so entirely at their own risk. If this is ever
extended to advise anyone other than its owner, note that SEBI requires
Registered Investment Advisor (RIA) registration to give investment advice
to third parties in India.

---

## System overview / data flow

```
                     ┌─────────────────────┐
                     │   Zerodha Kite       │
                     │   Connect API        │   (official NSE OHLCV data,
                     └──────────┬───────────┘    daily/EOD candles)
                                │
                     ┌──────────▼───────────┐
                     │   data_fetcher.py     │  fetch history per symbol,
                     │                       │  build instrument-token map
                     └──────────┬───────────┘
                                │
                     ┌──────────▼───────────┐
                     │   indicators.py       │  SMA, RSI, MACD, ATR, ADX
                     └──────────┬───────────┘
                                │
              ┌─────────────────┼─────────────────┐
              │                                    │
   ┌──────────▼───────────┐          ┌─────────────▼────────────┐
   │  strategy.py           │          │ strategy_meanreversion.py │
   │  (trend-following)     │          │ (mean-reversion,          │
   │  NOT used for live      │          │  regime-gated) — CURRENT  │
   │  signals as of now      │          │  LIVE STRATEGY             │
   └──────────┬───────────┘          └─────────────┬────────────┘
              │                                    │
              │                       ┌─────────────▼────────────┐
              │                       │      regime.py             │
              │                       │ (Nifty 50 index regime:    │
              │                       │  bull / not-bull gate)     │
              │                       └─────────────┬────────────┘
              └─────────────────┬──────────────────┘
                                │
                     ┌──────────▼───────────┐
                     │  position_sizer.py    │  entry + stop -> share qty
                     └──────────┬───────────┘
                                │
                     ┌──────────▼───────────┐
                     │  telegram_notifier.py │  BUY/SELL message,
                     │                       │  confidence %, Kite deep link
                     └───────────────────────┘

  Validation (offline, not part of the live daily path):
    backtester.py            -- per-symbol, single-position, in-sample + OOS
    portfolio_backtester.py  -- shared-capital (vectorbt), OOS, walk-forward folds

  Portfolio tracking (separate from signal generation):
    trade_ledger.py    -- FIFO-matched realized P&L from logged Kite fills
    dashboard.py        -- console holdings + P&L report
    dashboard_server.py  -- persistent Flask page at localhost:5001
```

Two independent strategy modules exist in this codebase (`strategy.py` and
`strategy_meanreversion.py`). **As of the current version, only the
mean-reversion strategy is wired into the live daily signal path**
(`main.py`'s default run and `daily_pipeline.py`). `strategy.py`
(trend-following) remains in the codebase and is still exercised by its own
backtest/walk-forward CLI flags for comparison, but does not generate live
notifications. See [Strategies](#strategies) for why.

---

## Data layer

**`data_fetcher.py`** — all price data comes from **Zerodha Kite Connect**
(`kite.historical_data()`), chosen over free alternatives (e.g. yfinance)
for official-exchange data accuracy. Requires an active Kite Connect
subscription and a daily-refreshed access token (see
[Authentication](#authentication--credentials)).

- `fetch_history(symbol, kite, instrument_map, lookback_days)` — returns a
  DataFrame of `[date, open, high, low, close, volume]` for one symbol.
- `fetch_watchlist_history(watchlist, lookback_days)` — fetches the whole
  configured watchlist, skipping (and logging) any symbol that fails
  rather than aborting the whole run.
- Two different lookback windows are used for two different purposes:
  - `config.STRATEGY_PARAMS["lookback_days"]` (300 days) — for **live**
    signal generation, which only needs enough history for indicator
    warm-up plus recent price action.
  - `config.STRATEGY_PARAMS["backtest_lookback_days"]` (2000 days, ~5.5
    years) — for **backtesting**, matching Kite's maximum supported range
    for `"day"`-interval history in a single request. Using the short
    window for backtesting was an earlier bug in this project: testing a
    strategy on ~7.5 months of one market regime is not a meaningful
    validation.
- `kite_chart_url(symbol, instrument_map)` — builds a direct
  `kite.zerodha.com/chart/ext/tvc/...` deep link per symbol, included in
  Telegram notifications so a signal can be opened directly in Kite's web
  chart.

**Watchlist**: the Nifty 50 index constituents (`config.WATCHLIST`, 50
symbols), spanning a wide price range (~₹140 to ~₹30,000/share) — this is
deliberate: with limited capital, `position_sizer.py` will naturally size
some of the more expensive names to 0 shares, which is intended behavior,
not a bug.

---

## Indicators

**`indicators.py`** — implemented directly with pandas/numpy rather than
via `pandas_ta` (chosen for dependency-stability reasons, not performance).
All are backward-looking / causal (no future data leaks into any value at
row *i*), which is what makes the walk-forward backtesting in this project
valid without extra bookkeeping.

| Indicator | Function | Notes |
|---|---|---|
| SMA (short & long) | `_sma` | rolling mean, no smoothing beyond the window |
| RSI | `_rsi` | Wilder's method (EWM with `alpha=1/length`) |
| MACD (line/signal/hist) | `_macd` | standard 12/26/9 EMA-based |
| ATR | `_atr` | Wilder's method, used for stop/target sizing |
| ADX | `_adx` | Wilder's method; trend-**strength** filter (not direction) used by `strategy.py`'s regime gate |

`add_indicators(df)` appends all of the above as new columns without
mutating the input DataFrame.

---

## Strategies

### 1. `strategy.py` — trend-following (not currently live)

Rule-based, explicitly **not** a black-box model: every signal reports
which specific conditions fired, so it can be backtested and calibrated
rather than trusted blindly.

- Four independent boolean conditions, each with a fixed weight (sums to
  1.0): `trend` (0.30, short SMA vs long SMA), `momentum` (0.25, RSI band),
  `macd` (0.25, MACD line vs signal), `volume` (0.20, volume surge vs its
  own rolling average).
- **Confidence = sum of weights of conditions that are true.** This is a
  *weighted vote*, not a probability of profit — the calibration report in
  `backtester.py` exists specifically to check whether higher confidence
  historically correlated with a higher win rate.
- A separate bullish/bearish condition set produces BUY vs SELL/EXIT
  signals independently; whichever side has higher confidence (and clears
  `min_confidence_to_notify`, default 0.6) wins.
- **ADX regime gate**: BUY signals additionally require
  `adx >= adx_trend_threshold` (default 20) — below that, the market is
  considered range-bound/choppy, where this condition set is prone to
  whipsaw losses (this was added in direct response to backtest results,
  see below). SELL/EXIT is **not** gated by ADX — exiting a losing
  position shouldn't require a trending market.
- Stop-loss / target are ATR-multiple based
  (`config.RISK_PARAMS["stop_loss_atr_multiple"]` = 1.5,
  `target_atr_multiple"]` = 3.0 → nominal 2:1 reward:risk before costs).

### 2. `strategy_meanreversion.py` — mean-reversion + regime filter (current live strategy)

Built after `strategy.py` showed no real edge in backtesting (flat
confidence calibration, near-breakeven expectancy even with the ADX
filter). Tests a different, contrarian hypothesis: **buy a short-term
oversold dip while the stock is still in a longer-term uptrend** ("buy the
dip", not "catch the falling knife" in an outright downtrend).

- Three independent conditions, weighted: `uptrend` (0.35, `close >
  sma_long`), `oversold` (0.35, `rsi < 30`), `turning` (0.30, MACD
  histogram rising vs the prior bar).
- Because the weights are fixed values that sum in only a few ways,
  **confidence can only ever take three discrete values**: 0.65 (two of
  the three conditions, excluding one specific pair), 0.70 (`uptrend` +
  `oversold` without `turning`), or 1.0 (all three). There is no
  continuous scale between these. `min_confidence_to_notify` = 0.65, so
  every fired signal is one of these three exact numbers.
- Stop-loss is a **wider** ATR multiple than the trend strategy (2.5×,
  vs 1.5×) — tight stops are known to specifically hurt mean-reversion
  systems (a stop that's too tight exits before the reversion has time to
  play out). Target is matched at 2.5× (1:1 reward:risk) — this specific
  ratio was chosen after diagnosing that the strategy's observed win rate
  (~53–59%) cleared the ~50% breakeven this ratio requires, but not the
  ~62.5% breakeven a wider (1.5×) target would have required. See
  "Validation results" below for the exact numbers this was tuned against.
- No separate SELL/EXIT rule — this module only proposes entries; exits
  are, in the backtester, simulated via stop/target/max-holding-days, and
  in live use are the trader's own responsibility (see
  [Known limitations](#known-limitations--open-problems)).
- Only proposes BUY entries when the [market regime filter](#market-regime-filter)
  also agrees the broader market is trending.

---

## Market regime filter

**`regime.py`** — added after backtesting showed the mean-reversion
strategy's edge was **regime-dependent**, not universal: an out-of-sample
train/test split showed Sharpe flipping from **+1.22 (train) to −0.89
(test)** in the exact window where the Nifty 50 benchmark's own return
fell from **+96% to +7%** over the same split. In other words: the
strategy's "buy the dip, the [longer-term] uptrend will resume" logic
implicitly assumes the *broader* market is genuinely trending — it broke
down once the broader market itself stopped trending.

- Fetches the Nifty 50 index's own OHLC history via the same Kite Connect
  path (`data_fetcher.fetch_history`, index trading symbol `"NIFTY 50"`).
- Classifies each day as **bull** (index closes above its own **200-day
  SMA**) or not. Backward-looking only — safe for walk-forward use.
- `strategy_meanreversion.generate_signal` calls `regime.is_bull(...)` and
  will **not** fire a BUY, regardless of its own confidence score, unless
  the broader-market regime is also bullish.
- Fails **open** (doesn't block signals) if regime data can't be fetched
  at all; fails **closed** (blocks signals) if regime data exists but
  doesn't yet cover the date in question (i.e. too early in history to
  know).
- Toggle: `config.REGIME_PARAMS["enabled"]` (default `True`).

**Effect measured** (see validation results below): out-of-sample TEST
period return went from **−16.1% → −1.9%**, Sharpe from **−0.89 → −0.08**,
max drawdown from **21.6% → 7.7%** after adding this filter. It converted a
period of real capital loss into a period of roughly-flat, controlled-risk
behavior — a meaningful risk-management improvement, though not by itself
proof of a durable, standalone statistical edge.

---

## Position sizing & risk management

**`position_sizer.py`** — turns a signal's entry price + ATR-derived stop
into an actual share quantity, using two independent caps (the smaller
wins):

1. **Risk-based**: never risk more than `risk_per_trade_pct` of capital if
   the stop is hit. `qty = floor(risk_amount / (entry_price - stop_loss))`.
2. **Position-cap**: never put more than `max_position_pct_of_capital` of
   capital into one position. `qty = floor(max_position_value /
   entry_price)`.

`config.RISK_PARAMS` (values are the user's own configuration, tune per
your own capital and risk tolerance):

```python
RISK_PARAMS = {
    "capital": <your tradeable capital>,
    "risk_per_trade_pct": 1.0,             # % of capital risked per trade
    "stop_loss_atr_multiple": 1.5,          # trend strategy's stop
    "target_atr_multiple": 3.0,             # trend strategy's target
    "max_open_positions": 5,
    "max_position_pct_of_capital": 20,
}
```

With small capital, many higher-priced stocks will size to **0 shares** —
this is the math correctly saying the position isn't viable at current
capital, not a bug. Signals that size to 0 are excluded from Telegram
notifications (shown only as a count) rather than telling the user to
"buy 0 shares."

---

## Transaction cost model

**`config.COST_PARAMS`** — approximates Zerodha/NSE/SEBI costs for
backtesting realism (these change over time; verify current rates
yourself before trusting them):

```python
COST_PARAMS = {
    "brokerage_pct": 0.0,          # Zerodha: zero brokerage on equity delivery
    "stt_sell_pct": 0.1,            # Securities Transaction Tax, sell side only
    "exchange_txn_pct": 0.00345,    # NSE transaction charges
    "gst_pct": 18,                  # GST on (brokerage + exchange txn charges)
    "stamp_duty_buy_pct": 0.015,    # stamp duty, buy side only
    "slippage_pct": 0.05,           # assumed slippage per leg
}
```

Applied per-trade in `backtester.py` (`_trade_costs`) and as a blended
per-order fee fraction in `portfolio_backtester.py`
(`_blended_fee_fraction`) for vectorbt. A backtest that ignores costs
entirely is fiction — this project deliberately includes them, even though
they're an approximation rather than a line-by-line brokerage-statement
replica.

---

## Backtesting methodology

This project uses **two separate backtesting engines** that answer
different questions, plus **three levels of validation rigor** applied on
top of either engine. Do not treat any single number from either engine in
isolation — the whole point of this project's iteration was discovering
that early single-number backtests were misleading.

### Engine 1 — `backtester.py` (per-symbol, simplified)

- Walks each symbol's history day-by-day; whenever a signal fires BUY,
  simulates entry at next day's open, exits at stop-loss / target /
  `max_holding_days` (default 20), whichever comes first.
- **Known limitation, stated in its own docstring**: single position at a
  time, no shared capital across symbols — this makes its
  `final_equity_approx` figure genuinely unreliable when trade counts are
  high and clearly overlap in real time (observed producing nonsensical
  values like 39 trillion in one run — a real, documented artifact of its
  naive sequential-compounding assumption, not a data error). **Do not
  trust `final_equity_approx` / `max_drawdown_pct_approx` from this
  engine** — use `win_rate_pct`, `avg_net_return_pct`, and the calibration
  report instead, and use Engine 2 for anything equity-curve-related.
- `calibration_report()` is the single most important output of this
  engine: buckets trades by confidence and reports win rate per bucket.
  If a 0.9-confidence signal doesn't win more often than a 0.6 one
  historically, the confidence score is decorative, not meaningful.

### Engine 2 — `portfolio_backtester.py` (shared-capital, via `vectorbt`)

- Simulates the **entire watchlist simultaneously** with **one shared pool
  of capital**, proper ATR-based position sizing, and realistic exposure
  limits (positions compete for the same rupees) — this is the number that
  answers "what would actually happen to my account."
- Built on `vbt.Portfolio.from_signals(...)` with per-row stop/target
  matrices derived directly from each strategy's own signal dict (not
  hardcoded to one strategy's stop/target multiples — this was a bug fixed
  mid-project, since the two strategies use different stop/target ratios).
- Reports standard portfolio metrics: Total Return, Sharpe, Sortino,
  Calmar, Omega, Profit Factor, Max Drawdown, Win Rate, Expectancy.

### Validation rigor, layered on top of either engine

1. **In-sample** (`--backtest`, `--portfolio-backtest`): full history,
   single run. Establishes a baseline but says nothing about
   generalization — a strategy can look good purely by fitting noise in
   the exact history it was tested on.
2. **Out-of-sample train/test split** (`--backtest-oos[-mr]`,
   `--portfolio-backtest-oos[-mr]`): first 70% of history = TRAIN, last
   30% = TEST, run as two independent simulations (fresh capital each).
   The core question: does TEST roughly agree with TRAIN (same sign,
   similar ballpark), or does performance flip/collapse on data the
   "tuning" (informally, via this whole iterative process) never directly
   seȩ? A TRAIN-good/TEST-bad divergence is the textbook curve-fit warning
   sign.
3. **Walk-forward, multi-fold** (`--portfolio-backtest-folds[-mr]`):
   splits the full history into **N (default 4) contiguous, independent
   folds**, each run as its own fresh simulation. Stronger than a single
   70/30 split, which has exactly one arbitrary boundary and can hide
   inconsistency depending on luck of where that boundary falls. The
   question here: does Sharpe/return/profit factor stay in a similar
   ballpark across *most* folds, or does the strategy swing between
   strongly positive and strongly negative depending on which historical
   window you happen to look at?

None of these three levels are a substitute for genuine forward
(live, going-forward) validation — see
[Known limitations](#known-limitations--open-problems).

---

## Validation results (what we actually found)

All figures below are from actual runs against ~5.3 years of Nifty-50
history (2021-03 to 2026-07) fetched via Kite Connect, at the capital
level configured in `config.py` at the time. Included here in full because
this project's central finding is *methodological*: several early,
in-sample-only numbers looked good and turned out not to hold up, and an
external reviewer should be able to see that progression, not just a final
number.

**Simple buy-and-hold benchmark over the same period: +110.44%.** Every
active strategy variant below is compared against this baseline as well as
against itself in/out of sample.

### Trend-following (`strategy.py`), full 5.3-year in-sample

| Metric | Value |
|---|---|
| Total Return | −1.06% |
| Sharpe | 0.070 |
| Profit Factor | 0.993 |

Materially underperforms buy-and-hold; near-breakeven at best.

### Trend-following, out-of-sample train/test split (portfolio-level)

| | TRAIN (2021-03→2024-12) | TEST (2024-12→2026-07) |
|---|---|---|
| Return | +14.77% | −9.55% |
| Sharpe | 0.405 | −0.460 |
| Profit Factor | 1.069 | 0.877 |
| Max Drawdown | 31.4% | 13.9% |

### Trend-following, walk-forward (4 folds)

| Fold | Return | Sharpe | Profit Factor | Max DD |
|---|---|---|---|---|
| 1 (2021-03→2022-07) | −7.98% | −0.376 | 0.882 | 31.4% |
| 2 (2022-07→2023-11) | +8.52% | 0.684 | 1.105 | 13.6% |
| 3 (2023-11→2025-03) | +2.42% | 0.243 | 1.016 | 18.4% |
| 4 (2025-03→2026-07) | +4.93% | 0.403 | 1.056 | 14.0% |

One of four folds is a clear loser with a large (31%) drawdown; the rest
are only modestly positive.

### Mean-reversion (`strategy_meanreversion.py`), before the regime filter

Full-period portfolio backtest: Total Return +74.09%, Sharpe 1.033,
Profit Factor 1.227, Win Rate 53.8%, Max Drawdown 15.3% — the best
single-number result in the project at that point. **But** the
out-of-sample split told a different story:

| | TRAIN | TEST |
|---|---|---|
| Return | +60.35% | −16.11% |
| Sharpe | 1.220 | −0.887 |
| Profit Factor | 1.283 | 0.758 |
| Max Drawdown | 13.6% | 21.6% |

This divergence (strong TRAIN, clearly negative TEST) is what motivated
building the regime filter — the strong full-period number was
substantially explained by one favorable sub-period, not a stable,
period-independent edge.

### Mean-reversion **with** the regime filter, out-of-sample split

| | TRAIN | TEST |
|---|---|---|
| Return | +39.09% | −1.93% |
| Sharpe | 0.953 | −0.083 |
| Profit Factor | 1.266 | 0.944 |
| Max Drawdown | 13.6% | 7.8% |

TEST is no longer a clear loser — it's roughly flat/breakeven, with
materially lower drawdown than before the filter.

### Mean-reversion with regime filter, walk-forward (4 folds) — strongest result

| Fold | Return | Sharpe | Profit Factor | Win Rate | Max DD | Trades |
|---|---|---|---|---|---|---|
| 1 (2021-03→2022-07) | +3.16% | 0.327 | 1.114 | 47.1% | 10.1% | 85 |
| 2 (2022-07→2023-11) | +3.61% | 0.351 | 1.035 | 54.1% | 13.5% | 215 |
| 3 (2023-11→2025-03) | +17.91% | 1.203 | 1.287 | 56.2% | 13.5% | 258 |
| 4 (2025-03→2026-07) | +0.07% | 0.071 | 1.003 | 52.9% | 7.8% | 104 |

**All four folds are non-negative**, with profit factor never below 1.0 —
the first time in this project that a strategy variant cleared every fold
without a clear loss. This is the current best evidence for the strategy,
and is why it's the one wired into live notifications. It is **not**
proof of a guaranteed forward edge — see the caveat immediately below.

### A caveat that applies to *all* of the above

The regime filter and the mean-reversion reward:risk ratio (2.5:2.5,
chosen specifically because the observed ~53–59% win rate cleared its
~50% breakeven) were both designed by looking at this same historical
data. Walk-forward and OOS splits check that a strategy's *rules*
generalize across time periods, but they cannot fully rule out that the
rules themselves were shaped by already having seen how this history
played out. The only test that closes that gap is genuine forward
(live-going-forward) evidence — signals graded after the fact, on data
the design process never touched at all. That forward-testing phase has
not yet started as of this writing.

---

## Known limitations & open problems

- **Forward-testing evidence is only just starting to accumulate.** The
  paper-trading engine (below) now exists and logs every live signal
  prospectively, but as of this writing it has not yet run long enough to
  produce a meaningful track record. The review's own success criterion is
  6–12 months of forward-tested data — treat all backtested Sharpe/return
  figures as encouraging, not conclusive, until that accumulates.
- **`backtester.py`'s equity/drawdown figures can be nonsensical** at high
  trade counts (documented 39-trillion artifact) — use
  `portfolio_backtester.py` for anything equity-curve-related.
- **Discrete, coarse Signal Strength scores.** Because
  `strategy_meanreversion.py`'s weights are fixed values, the score can
  only be 0.65, 0.70, or 1.0 — there is no fine-grained tiering. The
  calibration cache (below) attaches historical win rate per exact value
  once enough backtested trades exist at that value, but this doesn't fix
  the underlying coarseness — see "Existing components that need changes:
  Confidence Score" in the external review for the suggested fuller fix
  (a genuinely calibrated probability model), which has not been built.
- **Fundamentals filter (`fundamentals.py`) uses free, best-effort data**
  (yfinance) — field coverage and units are inconsistent across NSE
  tickers; missing fields currently let a stock through with a warning
  rather than excluding it. Spot-check against a paid source before
  trusting for real capital decisions.
- **Transaction cost constants are approximate** and will drift from
  actual Zerodha/NSE/SEBI rates over time.
- **`trade_ledger.py`'s realized P&L is only as complete as logged Kite
  fills.** Kite's API only exposes *today's* trades, not historical ones —
  any day the ledger-logging step is skipped is trade history that cannot
  be recovered later. Pre-existing holdings from before this system
  started will also be absent from realized P&L (shown as a warning when
  a sell exceeds logged buy history for a symbol).
- **`auto_kite_auth.py` depends on undocumented Zerodha login endpoints**
  and can break without warning if Zerodha changes their login flow; the
  manual fallback (`kite_auth.py`) always works.
- **Sector map is a static, manually-written approximation**, not sourced
  from a data vendor (see Portfolio construction below) — several NSE
  names are genuinely multi-sector and were forced into one bucket.
- **Statistical significance tests assume independence trades don't
  actually have** (see Statistical validation below) — treat p-values/CIs
  from `stats_validation.py` as a rough gut-check, not rigorous proof.
- **Paper trading positions are not capital-constrained against each
  other** — unlike `portfolio_backtester.py`'s backtest engine, the paper
  ledger doesn't model shared capital or exposure limits across
  simultaneously open paper positions. It answers "did each individual
  signal work out", not "what would my whole account have done."
- **Relative strength (`relative_strength.py`) is informational-only on
  live signals, not a live gate.** It shows each BUY's return vs. the
  Nifty 50 and vs. its sector peers over a lookback window, but does not
  change which signals fire, their Signal Strength, or sizing. An
  EXPERIMENTAL gated variant exists (`--backtest-oos-mr-rs`) for comparing
  out-of-sample results with vs. without an RS requirement, but it hasn't
  been promoted to live — see [Relative strength](#relative-strength)
  below for why.
- **Portfolio correlation/beta (`portfolio_risk.py`) and volatility
  targeting (`volatility_targeting.py`) both default OFF in config.**
  Unlike the market-regime filter, neither has been separately validated
  via a fresh walk-forward backtest — `portfolio_backtester.py` doesn't
  model rejecting a trade based on concurrently open positions, and
  re-running the walk-forward harness with either gate active is a bigger
  project than this pass attempted. They're live-only heuristics layered
  on top of the already-validated strategy; turn them on deliberately
  after watching them operate for a while, not by default.
- **Monte Carlo simulation and parameter-sensitivity checks exist**
  (`stats_validation.monte_carlo_paths`, `main.py --montecarlo-mr` /
  `--sensitivity-mr`) but only resample/re-run against history already
  seen — they answer "how fragile is this backtest to sequencing luck or
  small parameter tweaks", not "what would happen in a market we haven't
  seen." No cross-validated parameter optimization with strict hold-out
  was attempted.
- **Still no new EXTERNAL data sources** (VIX/volatility regime, true
  market breadth across all of NSE, earnings-quality/fundamental composite
  scoring) — these remain NOT implemented; India VIX and NSE-wide breadth
  aren't reliably available for free, and building relative strength
  (above) from data already being fetched was judged the better use of
  effort than chasing an unverified paid feed. See
  [External review & response](#external-review--response) for the full
  list of what was and wasn't addressed.
- **Single-machine, single-user design.** No multi-tenant considerations;
  not built or reviewed for advising anyone but its own operator.

---

## External review & response

This project was reviewed by an external process against professional
quant-research standards. Summary scores given: Software Engineering
9.5/10, Quantitative Research 7/10, Confidence of long-term outperformance
5–6/10. The review's core conclusion — strong engineering, not yet a
statistically proven trading edge — matches this project's own
[validation results](#validation-results-what-we-actually-found) section
above; nothing here disputes that assessment.

**Implemented in direct response** (Phase 1 items, plus tractable pieces
of Phase 2/3):

| Review item | What was built |
|---|---|
| "No live forward testing" | `paper_trading.py` — logs every live signal as a hypothetical position, evaluates it daily against real subsequent price data, produces a monthly report (`--paper-report`) |
| "Live system has no automated exit engine" | Same module: daily stop-loss/target/time-based/trailing-stop evaluation. Automated *evaluation*, not automated *order placement* — this system remains notify-only by design |
| "No portfolio optimization (sector/correlation awareness)" | `portfolio_construction.py` — static sector map + a max-open-positions-per-sector cap, checked against currently open paper positions before a BUY is surfaced |
| "No statistical significance testing" | `stats_validation.py` — bootstrap confidence intervals and a t-test p-value on trade expectancy (`--stats` / `--stats-mr`), with an explicit caveat about the independence assumption these tests require and this data doesn't strictly satisfy |
| "Confidence score... rename to Signal Strength and calibrate using historical win rates" | Renamed throughout user-facing text; `calibration_cache.py` attaches each live signal's historically observed win rate at that exact score |
| "Add: rolling Sharpe, rolling CAGR, rolling drawdown, monthly returns, trade duration distribution, expectancy distribution" | `analytics.py`, operating on the paper-trading ledger, all included in `--paper-report` |
| "Relative strength/momentum ranking" (Phase 2) | `relative_strength.py` — stock's return vs. Nifty 50 and vs. sector peers over a lookback window, shown on every live signal (informational); an experimental gated variant is backtest-comparable via `--backtest-oos-mr-rs` but not live |
| "Portfolio optimization: correlation limits, beta control" (Phase 2/3) | `portfolio_risk.py` — pairwise correlation gate between a candidate and open positions (default OFF), plus an always-on informational portfolio-beta-vs-Nifty report |
| "Volatility targeting / adaptive thresholds" (Phase 2/3, partial) | `volatility_targeting.py` — scales position size by the Nifty 50's own ATR% vs. its trailing baseline (a proxy, since a real volatility index isn't reliably free); default OFF. Adaptive *signal thresholds* (as opposed to position sizing) were not attempted |
| "Monte Carlo simulation / parameter sensitivity" (Phase 3) | `stats_validation.monte_carlo_paths()` (`--montecarlo-mr`) resamples the historical trade sequence for an equity-outcome distribution; `main.py --sensitivity-mr` re-runs the backtest across a small stop/target grid to check for knife-edge sensitivity |

**Explicitly NOT implemented** (would require new EXTERNAL data sources,
substantially more engineering, or both — listed here rather than silently
skipped):

- India VIX / true volatility-regime data, NSE-wide market breadth
  (advance/decline across the whole exchange, not just the watchlist),
  sector rotation via an official sector taxonomy, earnings-quality/
  fundamental composite scoring (Phase 2 "Strategy Improvements") — none
  of these are reliably available for free, unlike relative strength and
  the volatility-targeting proxy, which were built from data already being
  fetched
- Cross-validated parameter optimization with strict hold-out periods,
  adaptive/volatility-scaled *signal* thresholds (as opposed to the
  position-sizing scalar that was built) (Phase 2/3)
- Benchmarking against equal-weight, top-momentum, SMA-crossover, and
  random-entry baselines (buy-and-hold and the strategy's own in/out-of-
  sample comparisons already exist; the others do not)
- A full covariance-aware portfolio optimizer (correlation/beta are now
  checked pairwise and reported, respectively — see `portfolio_risk.py` —
  but this isn't mean-variance optimization)
- Dashboard additions: equity curve chart, exposure heatmap, sector
  allocation view, trade journal UI (the underlying data for some of this
  now exists via `analytics.py` and `paper_trading.py`, but no dashboard
  UI work was done to visualize it yet)

---

## Paper trading / forward-testing engine

**`paper_trading.py`** — directly addresses the review's highest-priority
finding: every validation layer described above, however rigorous, is
still scored against history the strategy design already had access to.
This module is the one part of the system that cannot make that mistake,
because it only ever grades a signal against price data that did not
exist yet when the signal fired.

- The day a live BUY signal survives the regime filter and the sector cap
  (see below), a hypothetical position is opened: entry price, initial
  stop, target, suggested quantity, and the exact Signal Strength score
  that fired it, all logged to `paper_trades.json` (git-ignored).
- Each subsequent day, every open paper position is re-evaluated against
  freshly fetched price data (see [Automated exit engine](#automated-exit-engine)
  below) and closed out on a stop/target/time/trailing-stop hit.
- `paper_trading.monthly_report()` aggregates closed positions by exit
  month: trade count, win rate, average return, total P&L, plus an overall
  summary and current open-position count. Run `python main.py
  --paper-report` to see it, alongside the analytics below.
- **This does not place real orders.** It requires no broker connection
  beyond the price data already being fetched for live signals — the
  "position" only exists in `paper_trades.json`.
- **Caveat**: paper positions are not capital-constrained against each
  other (see Known limitations) — this measures per-signal quality, not
  whole-account outcomes.

---

## Automated exit engine

The review noted the live system had no automated exit engine beyond
manual GTT orders. Given this project's notify-only design (see the top of
this README — there is deliberately no order-placement path anywhere),
"automated" here means **automatic daily evaluation and alerting**, not
automatic order placement:

- **Stop-loss monitoring**: if a day's low touches the current stop, the
  paper position closes at the stop price.
- **Target monitoring**: if a day's high touches the target, it closes at
  the target price. (Stop-loss is checked first if both would have
  triggered the same day — a gap through both is more realistically a
  stop-out, matching `backtester.py`'s existing convention.)
- **Time-based exit**: forces a close after `PAPER_TRADING_PARAMS
  ["max_holding_days"]` (default 20) trading days, mirroring the same
  parameter used throughout backtesting.
- **Trailing stop**: once the unrealized favorable move clears
  `trailing_activation_r` (default 1.0R — one multiple of the initial
  risk distance), the stop ratchets up to `trailing_lock_r` (default
  0.0R, i.e. breakeven). This is a basic "move to breakeven after 1R"
  rule, not full ATR-based trailing.
- Every exit is surfaced in the Telegram message under "Paper-trade exits
  today" — real GTT orders on real holdings are still the user's own
  responsibility to place; this only automates the paper-tracking side.

---

## Portfolio construction (sector limits)

**`portfolio_construction.py`** — addresses the review's "every stock
treated independently" critique with the simplest version that actually
helps: a hard cap on concurrently open positions per sector.

- `SECTOR_MAP` is a **static, manually-written** classification of this
  project's watchlist (Nifty 50 plus a curated set of liquid mid-caps — see
  Setup below; the module's own docstring has the full caveat) — not
  sourced from an official taxonomy like GICS, and
  several names (Grasim, Adani Enterprises) are genuinely multi-sector in
  reality. Treat it as a rough concentration guardrail, not authoritative.
- `config.PORTFOLIO_PARAMS["max_open_positions_per_sector"]` (default 2)
  — a BUY signal for a symbol whose sector already has this many open
  paper positions is held back and reported in the Telegram message
  ("held back by the sector-concentration cap") rather than silently
  dropped.
- This does **not** implement correlation limits, beta control, or
  volatility targeting on its own — those are separate modules, below.

---

## Relative strength

**`relative_strength.py`** — the concrete answer to "how would a
professional trader actually read a chart before buying": don't just ask
if a stock is oversold, ask whether it's lagging or leading the broader
market and its own peers over the same window.

- Computed entirely from data already being fetched — the Nifty 50's
  history (already pulled for the regime filter) and the watchlist's own
  sector peers (`portfolio_construction.SECTOR_MAP`) — no new external
  data source, unlike VIX or true market breadth (see Known limitations).
- Every live signal's Telegram message now shows a line like *"Relative
  strength (20d): +2.1% vs Nifty, +2.6% vs Banking peers"* when there's
  enough history to compute it. **This is informational only** — it does
  not change which signals fire, their Signal Strength score, or sizing.
- An EXPERIMENTAL gate also exists (`relative_strength.gate_ok` /
  `make_rs_gated_signal_fn`) that would additionally require a BUY
  candidate to not be lagging the Nifty 50 over the same window. Compare
  it against the current (ungated) behavior out-of-sample with:
  ```bash
  python main.py --backtest-oos-mr-rs
  ```
  This is **not wired into live signals** — the regime filter only went
  live after clearing exactly this kind of out-of-sample comparison, and
  the RS gate hasn't been put through that decision yet. Run the flag
  above and decide for yourself before changing that.
- **Limitation stated plainly**: sector relative strength is
  live-signal-only. Backtesting it properly would require reconstructing
  the whole watchlist's aligned return matrix at every historical day, not
  just one symbol's own history — a bigger project than this pass
  attempted.

---

## Portfolio risk (correlation & beta)

**`portfolio_risk.py`** — upgrades the static sector-count cap with an
actual quantitative check, addressing the review's point that two stocks
in *different* sectors can still move together almost identically (a large
private bank and a large NBFC, for instance).

- **Correlation gate**: blocks a candidate BUY if its trailing daily
  returns are correlated >= `PORTFOLIO_RISK_PARAMS["max_correlation"]`
  (default 0.75, trailing 60 days) with an already-open paper position.
  **Off by default** (`PORTFOLIO_RISK_PARAMS["enabled"] = False`) — see
  below for why.
- **Portfolio beta report**: always computed regardless of the gate above
  — the equal-weighted average beta of currently open paper positions vs.
  the Nifty 50, shown in the Telegram message and console output. Purely
  informational context; doesn't block anything.
- **Why the gate defaults off**: unlike the regime filter, this has NOT
  been separately validated with a fresh walk-forward backtest —
  `portfolio_backtester.py` doesn't currently model rejecting a trade
  based on what other positions happen to be open at the time (simulating
  that path-dependent effect is materially more work than this pass
  attempted). This is a live-only heuristic with the same epistemic status
  as the static sector map it extends, not a backtested-and-proven
  improvement. Turn it on in `config.py` once you've watched the beta
  report for a while and decided you want it gating real decisions.
- **Not a full portfolio optimizer** — no mean-variance optimization, no
  portfolio VaR, no automatic rebalancing suggestion.

---

## Volatility targeting

**`volatility_targeting.py`** — scales position size by how volatile the
*broader market* currently is, not just the individual stock's own ATR
(which only sets the stop distance — a different question from how much
overall risk to carry right now).

- No real volatility index (India VIX) is reliably available for free
  (see Known limitations), so this uses a proxy: the Nifty 50's own ATR as
  a % of its price, compared to its own trailing median (default 200-day
  baseline). Elevated index volatility scales position size down; unusually
  calm conditions scale it up, capped at 1.5x so this never more than 1.5x's
  normal risk-per-trade.
- **Off by default** (`VOLATILITY_TARGETING_PARAMS["enabled"] = False`) —
  same reasoning as the correlation gate above: this changes position-
  sizing math directly and hasn't been re-validated via a fresh backtest.
  Watch it operate (the scalar is printed in the console output each run)
  before enabling it against anything resembling real capital.
- When enabled, applies only to the risk-based sizing calculation in
  `position_sizer.py` — the hard position-value cap
  (`max_position_pct_of_capital`) is untouched, so this can only adjust
  sizing within that existing ceiling, never exceed it.

---

## Signal Strength & calibration cache

The review specifically flagged the "confidence" score as a rule-count
being presented with the connotation of a probability, and suggested
renaming it and calibrating it against historical win rates. Both are now
done:

- All user-facing text (Telegram messages) now says **"Signal Strength"**
  instead of "confidence" — the underlying value and math are unchanged
  (still a fixed weighted sum of independent boolean conditions, still
  only ever 0.65 / 0.70 / 1.0 for the mean-reversion strategy).
- **`calibration_cache.py`** runs a full backtest (expensive — ~50 symbols
  x up to 2000 days via Kite Connect) to compute the historical win rate
  and average return at each *exact* Signal Strength value actually
  observed, caches the result to `calibration_cache.json`, and refreshes
  it at most every `CALIBRATION_CACHE_PARAMS["max_age_days"]` (default 7)
  days — not on every single daily run, since that backtest is too
  expensive to redo daily.
- Each live signal in the Telegram message now shows, when data exists:
  *"Historically at this strength: NN% win rate over NN backtested
  trades"* — directly under the score itself.
- This calibrates the *reporting*, not the *scoring model itself* — the
  review's fuller suggestion (a genuinely probabilistic, continuously-
  valued confidence model) would require redesigning
  `strategy_meanreversion.py`'s scoring from a rule-count into an actual
  statistical model (e.g. logistic regression over the underlying
  features) and has not been attempted here.

---

## Statistical validation

**`stats_validation.py`** — addresses "no statistical significance
testing" (review Major Weakness #8, and Phase 3's Monte Carlo/bootstrap/
confidence-interval/p-value list), operating on a strategy's backtested
per-trade returns:

- **Bootstrap confidence interval**: resamples the trade list with
  replacement 5,000 times, reports the 95% percentile interval on mean
  trade return and win rate. A wide interval (or one that includes zero)
  means the headline number is fragile; a narrow one that excludes zero
  is meaningfully stronger evidence than the point estimate alone.
- **One-sample t-test**: is mean trade return significantly different
  from zero? Reports the t-statistic and p-value.
- Run via `python main.py --stats-mr` (mean-reversion) or `--stats`
  (trend-following).
- **Read the module's docstring caveat before trusting a p-value here**:
  trades from the same backtest are not strictly independent,
  identically-distributed samples — overlapping holding periods and
  shared market-regime exposure violate the assumption these tests rely
  on. Treat results as a directional signal-vs-noise check, not rigorous
  statistical proof. This limitation is inherent to testing a trading
  strategy's trades this way, not a bug in the implementation — a fully
  rigorous treatment would need block-bootstrap or time-series-aware
  resampling, which was not implemented.

**Monte Carlo simulation** (`stats_validation.monte_carlo_paths`, review's
Phase 3 request) extends the same bootstrap idea from a single summary
statistic to a whole equity path: resamples the historical trade sequence
1,000 times and reports percentile bands (p5/p25/p50/p75/p95) on final
equity and max drawdown, plus what fraction of simulated paths ended below
starting capital. Run via:
```bash
python main.py --montecarlo-mr
```
**Scope note**: this reshuffles the order/repetition of trades this exact
strategy already produced historically — it does not simulate a different
market or different strategy. It answers "how much did this one backtest's
specific sequence of wins/losses matter to the final number", a narrower
question than "what could happen in conditions we haven't seen."

**Parameter sensitivity** (`main.py --sensitivity-mr`) re-runs the
mean-reversion backtest across a small grid of stop/target ATR multiples
near the currently configured 2.5x/2.5x, to check whether results are a
stable plateau (healthy) or a knife-edge that only looks good at exactly
the hardcoded values (an overfitting warning sign). No cross-validated
optimization with strict hold-out periods was attempted — this is a coarse
diagnostic, not a tuning procedure.

---

## Notifications (Telegram)

**`telegram_notifier.py`** — sends a formatted message per run listing
each actionable signal (BUY, or SELL/EXIT from the trend strategy when
that path is used), including:

- **Signal Strength** (renamed from "confidence" per the external review),
  shown as a plain percentage (65%, 70%, or 100% for the current
  mean-reversion strategy), plus its historically observed win rate when
  the calibration cache has data for that exact value
- **Relative strength** vs. Nifty 50 and sector peers (informational, see
  above) when there's enough history to compute it
- Close price, and the specific conditions that fired
- For BUY: suggested stop-loss, target, and suggested share quantity
  (from `position_sizer.py`), including the position value and rupee
  amount at risk. **Every BUY signal is shown regardless of what it sizes
  to** — if it sizes to 0 shares at your configured capital, that's shown
  as a data point ("0 at your configured capital... size this yourself if
  you want in"), not a reason to hide the signal. This system does not
  decide affordability for you; you decide, from this message
- A direct Kite chart deep link per symbol
- A count of BUY signals held back by the sector cap, or (if enabled) the
  correlation gate — these are still gates the system applies (sector
  concentration, correlation), unlike affordability which it no longer
  filters on at all
- The open-position portfolio's average beta vs. the Nifty 50, when there
  are open positions and enough data to compute it
- Any paper-trade exits from the automated exit engine that happened today

Always ends with: *"Not financial advice. Signal Strength is a rule-based
score (how many conditions agree), not a probability of profit. Size
positions per your own risk management."*

---

## Dashboard

Two separate views over the same underlying data (current Kite holdings +
the local trade ledger), for different levels of convenience:

- **`dashboard.py`** — one-shot console report: holdings table
  (unrealized P&L, live from Kite) + realized P&L table (from
  `trade_ledger.py`) + combined total.
- **`dashboard_server.py`** — a small Flask app serving the same
  information as an HTML page at `http://localhost:5001`, auto-refreshing
  every 60 seconds, so it can be left open in a browser tab rather than
  re-run manually. Can be registered to auto-start at login via the
  included `com.hemanth.investmentdashboard.plist` (macOS `launchd`
  example — update the paths inside for your own machine before using it).

---

## Trade ledger & realized P&L

**`trade_ledger.py`** — Kite's API only exposes *today's* trade fills, with
no endpoint for historical ones, so this module builds its own persistent
history:

- `append_new_trades(kite)` — fetches today's fills via `kite.trades()`
  and appends any not already logged (deduplicated by `trade_id`) to a
  local JSON file (`trades_ledger.json`, git-ignored).
- `compute_realized_pnl(ledger)` — FIFO-matches BUY/SELL fills per symbol
  to compute realized P&L on closed round-trips, separate from Kite's own
  `holdings()` unrealized P&L for positions still open.
- Both `dashboard.py` and `daily_pipeline.py` call `append_new_trades`
  automatically, so the ledger stays current without a separate manual
  step — but a day this isn't run at all is a day of fills permanently
  unrecoverable from Kite's API.

---

## Authentication & credentials

Zerodha Kite Connect access tokens expire daily (~8:30 PM IST). Two paths
exist:

- **`kite_auth.py`** (manual, default): prints a login URL, you log in and
  paste back the resulting `request_token`, and it saves the day's access
  token to disk (`token_store.py`, owner-only file permissions) so
  `main.py` / `daily_pipeline.py` can read it automatically for the rest
  of the day — including from a cron job, with no env var re-export
  needed. Takes about 20 seconds each morning.
- **`auto_kite_auth.py`** (optional, fully unattended): logs in
  automatically using a stored Zerodha user ID, password, and TOTP secret.
  Required for a zero-manual-step cron pipeline, but stores account
  credentials on the machine running it, and depends on undocumented
  Zerodha login endpoints that can change without notice. See the
  module's own docstring for the full trade-off before enabling this.

`config.py` reads all credentials from environment variables (or a local
`.env` file via `python-dotenv`) — **nothing is hardcoded**, and no real
values are stored in this repository. See `.env.example` for the full list
of variables needed and what each is for.

---

## Setup

1. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

2. **Kite Connect API** — create an app at
   [developers.kite.trade](https://developers.kite.trade) (requires an
   active Kite Connect subscription, billed by Zerodha). Copy
   `.env.example` to `.env` and fill in `KITE_API_KEY` / `KITE_API_SECRET`.
   Each morning, run `python kite_auth.py` to refresh the daily access
   token (or set up `auto_kite_auth.py` for unattended login — see above).

3. **Telegram bot** — message **@BotFather** → `/newbot` → get a bot
   token. Message your new bot once, then find your `chat_id` via
   `https://api.telegram.org/bot<TOKEN>/getUpdates` or **@userinfobot**.
   Fill in `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` in `.env`.

4. **Edit `config.py`** for your own setup:
   - `WATCHLIST` — symbols to scan (default: Nifty 50 + a curated set of
     liquid mid-caps + a "quality/reliable" tier from Nifty 500, 111 symbols
     total — see the module's own comment before adding more; new symbols
     also need a `portfolio_construction.SECTOR_MAP` entry or they're
     treated as "Unclassified" for the sector cap). **The Nifty 500 tier
     was curated qualitatively from general knowledge of well-run, liquid
     businesses — NOT from a backtest or live performance screen** (no
     market data access was available when it was built); it carries none
     of the validation rigor applied to the actual strategy elsewhere in
     this README. Note also that the market-regime filter gates BUY
     signals for the WHOLE watchlist identically based on Nifty 50's own
     trend — a bigger watchlist means more coverage once the regime is
     bullish, not more signals on a day the regime isn't
   - `RISK_PARAMS["capital"]` — your actual tradeable capital
   - `FUNDAMENTAL_FILTERS["enabled"]` — set `False` to skip fundamentals
     entirely and scan on technicals alone
   - `REGIME_PARAMS["enabled"]` — set `False` to disable the market-regime
     gate on mean-reversion BUY signals
   - `RELATIVE_STRENGTH_PARAMS["enabled"]` — set `False` to hide the RS
     annotation on live signals (default on; informational only either way)
   - `PORTFOLIO_RISK_PARAMS["enabled"]` — set `True` to turn on the
     correlation gate (default off — see [Portfolio risk](#portfolio-risk-correlation--beta))
   - `VOLATILITY_TARGETING_PARAMS["enabled"]` — set `True` to turn on
     volatility-scaled position sizing (default off — see
     [Volatility targeting](#volatility-targeting))
   - Strategy thresholds in `STRATEGY_PARAMS` / `MR_PARAMS` if tuning
     sensitivity

5. **Never commit `.env`, `.kite_access_token`, or `trades_ledger.json`**
   — all three are in `.gitignore` already; keep it that way.

---

## Usage / CLI reference

```bash
python main.py                              # live daily signals (mean-reversion, regime-filtered) + Telegram
python main.py --backtest                   # per-symbol, in-sample, trend-following + calibration report
python main.py --backtest-oos                # per-symbol, out-of-sample split, trend-following
python main.py --backtest-oos-mr              # per-symbol, out-of-sample split, mean-reversion
python main.py --portfolio-backtest           # shared-capital, in-sample, trend-following (vectorbt)
python main.py --portfolio-backtest-mr        # shared-capital, in-sample, mean-reversion
python main.py --portfolio-backtest-oos       # shared-capital, out-of-sample split, trend-following
python main.py --portfolio-backtest-oos-mr    # shared-capital, out-of-sample split, mean-reversion
python main.py --portfolio-backtest-folds     # shared-capital, walk-forward (4 folds), trend-following
python main.py --portfolio-backtest-folds-mr  # shared-capital, walk-forward (4 folds), mean-reversion

python daily_pipeline.py     # fully automated daily run: log fills, filter fundamentals,
                              # fetch data + regime, generate signals, notify Telegram,
                              # Telegram-alert on any stage failure

python main.py --paper-report   # forward-test track record: monthly returns, rolling
                                 # Sharpe/CAGR/drawdown, trade duration & expectancy
                                 # distributions -- from paper_trading.py's ledger
python main.py --stats-mr       # bootstrap CI + t-test significance on mean-reversion's
                                 # backtested trade returns (stats_validation.py)
python main.py --stats          # same statistical validation for trend-following
python main.py --montecarlo-mr  # Monte Carlo: resamples mean-reversion's backtested trade
                                 # sequence 1000x for a distribution of equity outcomes
python main.py --sensitivity-mr # re-runs the backtest across a small stop/target grid to
                                 # check for knife-edge parameter sensitivity
python main.py --backtest-oos-mr-rs   # out-of-sample: mean-reversion WITH vs WITHOUT an
                                       # experimental relative-strength gate (not live)

python dashboard.py          # one-shot console holdings + P&L report
python dashboard_server.py   # persistent web dashboard at http://localhost:5001

python check_kite_connection.py   # read-only sanity check: profile/margins/holdings/orders
python check_telegram.py          # sends a test Telegram message
python check_kite_link.py SYMBOL  # sends a test Kite deep link for one symbol
```

**Recommended order before trusting any live signal:** run `--backtest`
for the calibration report, then the OOS variant, then the walk-forward
variant, for whichever strategy you intend to act on — in that order of
increasing rigor.

---

## Scheduling

Point a scheduler at `daily_pipeline.py` (not `main.py`) once
`auto_kite_auth.py` is configured, timed after Kite's EOD data settles
(~15:45 IST is generally safe).

**cron (Linux/Mac):**
```
45 15 * * 1-5  cd /path/to/this/repo && /usr/bin/python3 daily_pipeline.py >> run.log 2>&1
```

**Windows Task Scheduler:** trigger weekdays 15:45, action
`python daily_pipeline.py`, working directory = this repo, running as a
user whose environment (or a loaded `.env`) includes all required
credentials.

If not automating login, schedule `main.py` instead and run
`kite_auth.py` manually each morning first.

For the dashboard to be always-on, see `com.hemanth.investmentdashboard.plist`
(macOS `launchd` example — update the hardcoded paths for your own
machine) or an equivalent scheduled task on other platforms.

---

## File structure

```
config.py                  central configuration (env-var based, no secrets hardcoded)
data_fetcher.py             Kite Connect data access
indicators.py                technical indicator calculations
regime.py                    Nifty 50 market-regime (bull/not-bull) classifier
strategy.py                  trend-following signal generator (not live)
strategy_meanreversion.py    mean-reversion signal generator (current live strategy)
position_sizer.py            entry+stop -> share quantity
fundamentals.py               yfinance-based fundamentals filter, disk-cached
backtester.py                 per-symbol backtest engine + confidence calibration
portfolio_backtester.py        shared-capital backtest engine (vectorbt) + OOS + walk-forward
paper_trading.py                forward-testing engine: logs live signals, evaluates daily
                                 exits (stop/target/time/trailing), monthly performance report
portfolio_construction.py        static sector map + max-open-positions-per-sector cap
relative_strength.py              RS vs Nifty/sector (informational) + experimental backtest gate
portfolio_risk.py                  correlation gate (default off) + informational beta report
volatility_targeting.py             position-size scalar from index ATR% (default off)
calibration_cache.py              caches historical win-rate-by-Signal-Strength for live display
analytics.py                      rolling Sharpe/CAGR/drawdown, monthly returns, distributions
stats_validation.py                bootstrap CI + t-test + Monte Carlo on trade returns
telegram_notifier.py           Telegram message formatting/sending
trade_ledger.py                 FIFO realized-P&L ledger from logged Kite fills
dashboard.py                     console holdings/P&L report
dashboard_server.py               persistent Flask web dashboard
main.py                           manual/debug entry point (live signals + all backtest CLI flags)
daily_pipeline.py                  fully automated daily run (intended cron target)
kite_auth.py                        manual daily Kite login flow
auto_kite_auth.py                    unattended TOTP-based Kite login (optional)
token_store.py                       persists today's Kite access token to disk
check_kite_connection.py              read-only Kite connectivity sanity check
check_telegram.py                      Telegram sanity check
check_kite_link.py                     Kite deep-link sanity check
com.hemanth.investmentdashboard.plist   macOS launchd example for dashboard_server.py
.env.example                            template for required environment variables
requirements.txt                        Python dependencies
```

---

## Security notes

- All credentials (Kite API key/secret/access token, Telegram bot
  token/chat ID, and — if using `auto_kite_auth.py` — Zerodha user ID/
  password/TOTP secret) are read from environment variables or a local
  `.env` file. **None are hardcoded anywhere in this codebase.**
- `.gitignore` already excludes `.env`, `.kite_access_token`,
  `trades_ledger.json`, `paper_trades.json`, `fundamentals_cache.json`,
  `calibration_cache.json`, `dashboard_server.log`, `venv/`, and
  `__pycache__/` — verify this stays true before ever pushing to a remote,
  especially a public one. None of these contain credentials, but they do
  contain your personal trading/signal history, which is still worth
  keeping out of a shared repo.
- `token_store.py` writes the daily Kite access token with owner-only
  file permissions (`chmod 600`) — treat that file like a password for
  the rest of the day it was issued, since it grants full API access to
  the linked Zerodha account.
- If using `auto_kite_auth.py`, the machine running it can fully log into
  the linked Zerodha account using the stored credentials — treat that
  machine's security as equivalent to the trading account's own security.
- This repository, as shared for review, contains **no real API keys,
  tokens, user IDs, or passwords** — all credential fields are empty in
  `.env.example` and must be filled in locally, never committed.
