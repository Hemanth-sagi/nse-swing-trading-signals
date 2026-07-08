"""
Configuration for the swing-trading signal system.

SECURITY NOTE: Never hardcode API keys/secrets/tokens here. This file reads
them from environment variables. Set them in your shell, a .env file (loaded
via python-dotenv), or your OS's secret manager -- never commit real values
to version control.
"""
import os

try:
    from dotenv import load_dotenv
    load_dotenv()  # loads variables from a .env file in this folder, if present
except ImportError:
    pass  # python-dotenv not installed -- fall back to real env vars only

# ---------------------------------------------------------------------------
# Zerodha Kite Connect credentials
# ---------------------------------------------------------------------------
KITE_API_KEY = os.environ.get("KITE_API_KEY", "")
KITE_API_SECRET = os.environ.get("KITE_API_SECRET", "")
# Kite access tokens expire every day at ~8:30 PM IST. Run kite_auth.py each
# morning (or automate it) to refresh this. See README for details.
KITE_ACCESS_TOKEN = os.environ.get("KITE_ACCESS_TOKEN", "")

# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

# ---------------------------------------------------------------------------
# Zerodha login credentials -- ONLY needed for auto_kite_auth.py (fully
# unattended daily runs). Treat these with the same care as your banking
# password, because functionally that's what they are.
# ---------------------------------------------------------------------------
ZERODHA_USER_ID = os.environ.get("ZERODHA_USER_ID", "")
ZERODHA_PASSWORD = os.environ.get("ZERODHA_PASSWORD", "")
ZERODHA_TOTP_SECRET = os.environ.get("ZERODHA_TOTP_SECRET", "")

# Access token: prefer env var; fall back to the token persisted on disk by
# auto_kite_auth.py / kite_auth.py so a separately-invoked cron process can
# read the token generated earlier that day without the env var still
# being set from an interactive shell.
if not KITE_ACCESS_TOKEN:
    try:
        import token_store
        KITE_ACCESS_TOKEN = token_store.load_token()
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Watchlist -- Nifty 50 (broad on purpose, spans a wide price range from
# ~Rs.140 to Rs.4500+ per share) PLUS a curated set of liquid, well-known
# mid-cap names across sectors the Nifty 50 alone doesn't cover (financials,
# IT, pharma, auto ancillaries, consumer, chemicals, PSU/capital-markets
# infra). This does NOT scan the full NSE universe (2000+ listed stocks) --
# that's a deliberate scope choice, not full market coverage. The
# market-regime filter (regime.py) still gates BUY signals for the WHOLE
# watchlist identically based on Nifty 50's own trend -- adding more symbols
# here increases coverage/opportunity on days the regime is bullish, it does
# NOT override the regime gate on days it isn't. With small capital,
# position_sizer.py will naturally skip stocks too expensive to buy even 1
# share under your risk rules -- that's intentional, not a bug. Edit freely;
# these are NSE trading symbols (as used by Kite Connect and, with ".NS"
# appended, by yfinance). If you add a symbol here, also add it to
# portfolio_construction.SECTOR_MAP, or it will be treated as
# "Unclassified" and fail open on the sector-concentration cap.
# ---------------------------------------------------------------------------
WATCHLIST = [
    # --- Nifty 50 ---
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY",
    "HINDUNILVR", "ITC", "SBIN", "BHARTIARTL", "KOTAKBANK",
    "LT", "AXISBANK", "BAJFINANCE", "ASIANPAINT", "MARUTI",
    "HCLTECH", "SUNPHARMA", "TITAN", "ULTRACEMCO", "NESTLEIND",
    "WIPRO", "ONGC", "NTPC", "POWERGRID", "M&M",
    "TMPV", "TATASTEEL", "JSWSTEEL", "ADANIENT", "ADANIPORTS",
    "COALINDIA", "BAJAJFINSV", "HDFCLIFE", "SBILIFE", "GRASIM",
    "BRITANNIA", "DRREDDY", "CIPLA", "EICHERMOT", "HEROMOTOCO",
    "BAJAJ-AUTO", "DIVISLAB", "APOLLOHOSP", "INDUSINDBK", "TECHM",
    "UPL", "BPCL", "HINDALCO", "SHREECEM", "IOC",

    # --- Curated liquid mid-caps, added to broaden coverage beyond Nifty 50 ---
    "FEDERALBNK", "IDFCFIRSTB", "CHOLAFIN", "MUTHOOTFIN", "SBICARD",
    "PERSISTENT", "COFORGE", "MPHASIS",
    "LUPIN", "AUROPHARMA", "TORNTPHARM", "BIOCON",
    "MOTHERSON", "BHARATFORG", "TVSMOTOR", "ASHOKLEY",
    "TRENT", "PAGEIND", "DABUR", "GODREJCP", "MARICO", "PIDILITIND",
    "GODREJPROP",
    "SIEMENS", "HAVELLS", "VOLTAS", "POLYCAB", "CUMMINSIND",
    "SRF", "PIIND", "DEEPAKNTR",
    "GAIL", "PETRONET",
    "PFC", "RECLTD",
    "CDSL",

    # --- Curated "quality/reliable" tier from Nifty 500, added on request.
    # IMPORTANT HONESTY NOTE: this list was NOT selected by any backtest or
    # live performance screen -- the sandbox this was built in has no market
    # data access to run one. It's a qualitative curation from general
    # knowledge of consistently well-run, liquid, reputationally strong
    # businesses (as of a mid-2025 knowledge cutoff), the same way an
    # informed retail investor might shortlist "quality names" by
    # reputation. It carries NONE of the validation rigor (backtesting,
    # out-of-sample checks, walk-forward testing) applied to the actual
    # trading strategy elsewhere in this project. Treat it as a reasonable
    # starting universe for the system's own fundamentals/technical/regime
    # filters to evaluate -- not as a vetted "buy these" list on its own. ---
    "DMART", "TATACONSUM", "VBL", "PGHH", "COLPAL",
    "ABBOTINDIA", "IPCALAB", "ALKEM", "SYNGENE",
    "ASTRAL", "SUPREMEIND", "APLAPOLLO", "KEI",
    "BOSCHLTD", "SKFINDIA", "TIINDIA",
    "SUNDARMFIN", "HDFCAMC", "ICICIPRULI", "ICICIGI",
    "IRCTC", "INDIGO",
    "NAVINFLUOR", "VINATIORGA", "KAJARIACER",
]

# ---------------------------------------------------------------------------
# Strategy parameters (swing trading, EOD signals)
# ---------------------------------------------------------------------------
STRATEGY_PARAMS = {
    "short_ma": 20,
    "long_ma": 50,
    "rsi_period": 14,
    "rsi_oversold": 35,
    "rsi_overbought": 65,
    "atr_period": 14,
    "adx_period": 14,
    "adx_trend_threshold": 20,      # BUY signals require ADX >= this (regime filter,
                                     # see indicators.py:_adx -- below ~20 the market is
                                     # range-bound and this system's condition types
                                     # (MA/RSI/MACD) are prone to whipsaw losses there;
                                     # raise toward 25 for stricter/fewer/higher-quality signals
    "volume_avg_period": 20,
    "volume_surge_multiple": 1.5,   # volume must exceed avg*this to confirm
    "min_confidence_to_notify": 0.6,  # 0-1 scale; below this, stay silent
    "lookback_days": 300,           # history to fetch for LIVE signal generation --
                                     # deliberately short, this only needs enough for
                                     # indicator warm-up + recent data, not backtesting depth
    "backtest_lookback_days": 2000,  # history to fetch for BACKTESTING -- Kite's day-interval
                                      # API supports up to 2000 days (~5.5 years) per request.
                                      # Using the same short window as live signals for
                                      # backtesting was a real limitation: ~7.5 months is one
                                      # narrow slice of one market regime, not a robust test.
}

# ---------------------------------------------------------------------------
# Risk management -- applied to every signal before it's shown to you
# ---------------------------------------------------------------------------
RISK_PARAMS = {
    "capital": 15000,                # your actual tradeable capital
    "risk_per_trade_pct": 1.0,      # % of capital you're willing to risk per trade
    "stop_loss_atr_multiple": 1.5,  # stop = entry - 1.5 * ATR
    "target_atr_multiple": 3.0,     # target = entry + 3 * ATR (2:1 reward:risk)
    "max_open_positions": 5,        # cap concurrent swing positions
    "max_position_pct_of_capital": 20,  # cap any single position's size
}

# ---------------------------------------------------------------------------
# Market regime filter -- mean-reversion's "buy the dip, the uptrend resumes"
# logic implicitly assumes the BROADER market is genuinely trending up, not
# just the one stock. The out-of-sample test showed the strategy's Sharpe
# flipped from 1.22 (TRAIN) to -0.89 (TEST) in exactly the same window where
# the Nifty benchmark's own return fell from +96% to +7% -- i.e. the strategy
# worked in a bull regime and broke down once the broader market stopped
# trending. This filter gates mean-reversion BUY signals to only fire when
# the index itself is above its own long-term SMA. See regime.py.
# ---------------------------------------------------------------------------
REGIME_PARAMS = {
    "enabled": True,
    "index_symbol": "NIFTY 50",   # Kite trading symbol for the Nifty 50 index itself
    "sma_period": 200,             # index must close above this SMA to count as "bull"
}

# ---------------------------------------------------------------------------
# Paper trading / forward-testing -- addresses the review's #1 priority:
# every backtest number in this project (including the walk-forward ones) is
# still fit to history the strategy design already saw. This is the only
# validation layer that scores signals against data the design process could
# not have looked at, because it hasn't happened yet when the signal fires.
# See paper_trading.py.
# ---------------------------------------------------------------------------
PAPER_TRADING_PARAMS = {
    "enabled": True,
    "max_holding_days": 20,          # force a time-based exit after this many trading days
    "trailing_activation_r": 1.0,    # once unrealized gain >= this many R (multiples of
                                       # initial risk), ratchet the stop up -- a basic
                                       # trailing-stop rule, not full ATR-trailing
    "trailing_lock_r": 0.0,          # where the stop moves to once activated, in R terms
                                       # (0.0 = breakeven; e.g. 0.5 would lock in half of a
                                       # 1R move once trailing activates)
}

# ---------------------------------------------------------------------------
# Portfolio construction -- basic sector-concentration guardrail. This is a
# STATIC, MANUALLY-ASSIGNED classification (see portfolio_construction.py),
# not sourced from a data vendor -- treat it as approximate. It exists to
# stop the system recommending, say, 4 concurrent bank positions and calling
# that "diversified" just because they're 4 different tickers.
# ---------------------------------------------------------------------------
PORTFOLIO_PARAMS = {
    "enabled": True,
    "max_open_positions_per_sector": 2,
}

# ---------------------------------------------------------------------------
# Signal-strength calibration cache -- refreshes at most every N days (this
# means re-running a full backtest, which is not cheap: ~50 symbols x up to
# 2000 days each via Kite Connect). Stale-but-present data is preferred over
# blocking the daily pipeline on a fresh backtest every single run.
# ---------------------------------------------------------------------------
CALIBRATION_CACHE_PARAMS = {
    "max_age_days": 7,
}

# ---------------------------------------------------------------------------
# Relative strength -- how a stock's recent return compares to the Nifty 50
# and its own sector peers (see relative_strength.py). ALWAYS computed and
# shown as informational context on live signals; enabled/lookback here only
# controls that annotation. The EXPERIMENTAL backtest-only gate
# (relative_strength.gate_ok) is not controlled by config at all -- it's
# only reachable via main.py's --backtest-oos-mr-rs /
# --portfolio-backtest-oos-mr-rs flags, deliberately kept separate from
# anything that could accidentally affect live signals.
# ---------------------------------------------------------------------------
RELATIVE_STRENGTH_PARAMS = {
    "enabled": True,
    "lookback_days": 20,
}

# ---------------------------------------------------------------------------
# Portfolio correlation/beta -- see portfolio_risk.py. UNLIKE the sector cap,
# this heuristic has NOT been separately walk-forward validated (the
# backtester doesn't model rejecting trades based on concurrently open
# positions), so the GATE defaults to disabled. The informational beta
# report is always computed regardless of this flag.
# ---------------------------------------------------------------------------
PORTFOLIO_RISK_PARAMS = {
    "enabled": False,           # correlation gate off by default -- see module docstring
    "max_correlation": 0.75,
    "correlation_window_days": 60,
}

# ---------------------------------------------------------------------------
# Volatility targeting -- see volatility_targeting.py. Scales position
# sizing by the Nifty 50's own ATR% vs its trailing baseline (a proxy for a
# real volatility index, which isn't reliably available for free -- see
# README known limitations). Off by default: this directly changes sizing
# math and should be watched via paper trading before it affects anything
# resembling real capital.
# ---------------------------------------------------------------------------
VOLATILITY_TARGETING_PARAMS = {
    "enabled": False,
    "min_scalar": 0.5,
    "max_scalar": 1.5,
    "baseline_lookback_days": 200,
}

# ---------------------------------------------------------------------------
# Fundamentals filter -- applied to the watchlist BEFORE technical signals
# are computed. Data comes from yfinance (free, but unofficial/best-effort
# for NSE fundamentals -- spot-check a few values against screener.in
# before trusting it blindly; field definitions and units aren't always
# consistent). Set "enabled": False to skip this stage entirely.
# ---------------------------------------------------------------------------
FUNDAMENTAL_FILTERS = {
    "enabled": True,
    "max_pe": 60,                 # exclude richly-valued names above this trailing P/E
    "max_debt_to_equity": 150,    # yfinance reports this roughly as a percentage-like number
    "min_roe": 0.10,              # require at least 10% return on equity
    "cache_refresh_days": 7,      # fundamentals change slowly; don't refetch daily
}

# ---------------------------------------------------------------------------
# Transaction costs -- approximate, for backtesting realism (delivery/CNC
# equity trades on Zerodha as of early 2026; VERIFY current rates yourself,
# these change). Backtests that ignore costs are fiction.
# ---------------------------------------------------------------------------
COST_PARAMS = {
    "brokerage_pct": 0.0,        # Zerodha: zero brokerage on equity delivery
    "stt_sell_pct": 0.1,         # Securities Transaction Tax, sell side only
    "exchange_txn_pct": 0.00345, # NSE transaction charges
    "gst_pct": 18,               # GST on (brokerage + exchange txn charges)
    "stamp_duty_buy_pct": 0.015, # stamp duty, buy side only
    "slippage_pct": 0.05,        # assumed slippage per leg -- tune to reality
}
