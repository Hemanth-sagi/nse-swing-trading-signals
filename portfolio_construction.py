"""
Basic portfolio construction: sector-concentration guardrail.

The review's major weakness #6 was fair: every symbol in this system was
treated completely independently. Nothing stopped it from recommending,
say, four concurrent bank positions and calling that a diversified
five-position portfolio. This module doesn't attempt full correlation-aware
optimization (that needs a return-covariance model and is a bigger project
-- see the README's "not yet implemented" list) -- it does the simplest
version that actually helps: cap how many OPEN positions can exist in the
same sector at once.

SECTOR_MAP below is a STATIC, MANUALLY-ASSIGNED classification of this
project's Nifty 50 watchlist, written from general knowledge of these
companies' primary business -- it is NOT sourced from a data vendor's
official sector taxonomy (e.g. GICS), and a name like Grasim (cement +
chemicals + financial services conglomerate) or Adani Enterprises
(diversified conglomerate) is genuinely multi-sector in reality. Treat
this as a reasonable approximation for concentration-limiting purposes,
not an authoritative classification. Replace with a real vendor's sector
data before relying on this for anything beyond a rough sanity check.
"""
import config

SECTOR_MAP = {
    "RELIANCE": "Energy/Conglomerate", "ONGC": "Energy", "BPCL": "Energy", "IOC": "Energy",
    "COALINDIA": "Energy/Mining",

    "TCS": "IT", "INFY": "IT", "HCLTECH": "IT", "WIPRO": "IT", "TECHM": "IT",

    "HDFCBANK": "Banking", "ICICIBANK": "Banking", "SBIN": "Banking", "KOTAKBANK": "Banking",
    "AXISBANK": "Banking", "INDUSINDBK": "Banking",

    "BAJFINANCE": "Financial Services", "BAJAJFINSV": "Financial Services",
    "HDFCLIFE": "Financial Services", "SBILIFE": "Financial Services",

    "HINDUNILVR": "FMCG", "ITC": "FMCG", "NESTLEIND": "FMCG", "BRITANNIA": "FMCG",

    "MARUTI": "Auto", "M&M": "Auto", "EICHERMOT": "Auto", "HEROMOTOCO": "Auto",
    "BAJAJ-AUTO": "Auto", "TMPV": "Auto",

    "TATASTEEL": "Metals", "JSWSTEEL": "Metals", "HINDALCO": "Metals",

    "SUNPHARMA": "Pharma/Healthcare", "DRREDDY": "Pharma/Healthcare", "CIPLA": "Pharma/Healthcare",
    "DIVISLAB": "Pharma/Healthcare", "APOLLOHOSP": "Pharma/Healthcare",

    "BHARTIARTL": "Telecom",

    "LT": "Capital Goods/Infra",

    "ULTRACEMCO": "Cement", "SHREECEM": "Cement", "GRASIM": "Cement/Diversified",

    "NTPC": "Power/Utilities", "POWERGRID": "Power/Utilities",

    "ADANIENT": "Conglomerate", "ADANIPORTS": "Infrastructure/Logistics",

    "TITAN": "Consumer Discretionary", "ASIANPAINT": "Consumer Discretionary",

    "UPL": "Chemicals/Agri",

    # --- Curated mid-caps added to broaden the watchlist beyond Nifty 50 ---
    "FEDERALBNK": "Banking", "IDFCFIRSTB": "Banking",
    "CHOLAFIN": "Financial Services", "MUTHOOTFIN": "Financial Services",
    "SBICARD": "Financial Services", "PFC": "Financial Services",
    "RECLTD": "Financial Services", "CDSL": "Financial Services",

    "PERSISTENT": "IT", "COFORGE": "IT", "MPHASIS": "IT",

    "LUPIN": "Pharma/Healthcare", "AUROPHARMA": "Pharma/Healthcare",
    "TORNTPHARM": "Pharma/Healthcare", "BIOCON": "Pharma/Healthcare",

    "MOTHERSON": "Auto", "BHARATFORG": "Auto", "TVSMOTOR": "Auto", "ASHOKLEY": "Auto",

    "TRENT": "Consumer Discretionary", "PAGEIND": "Consumer Discretionary",

    "DABUR": "FMCG", "GODREJCP": "FMCG", "MARICO": "FMCG",

    "GODREJPROP": "Realty",

    "SIEMENS": "Capital Goods/Infra", "HAVELLS": "Capital Goods/Infra",
    "VOLTAS": "Capital Goods/Infra", "POLYCAB": "Capital Goods/Infra",
    "CUMMINSIND": "Capital Goods/Infra",

    "PIDILITIND": "Chemicals", "SRF": "Chemicals", "PIIND": "Chemicals", "DEEPAKNTR": "Chemicals",

    "GAIL": "Energy", "PETRONET": "Energy",

    # --- Curated "quality/reliable" tier from Nifty 500 (see config.py's
    # WATCHLIST comment for the honesty caveat -- qualitative curation, not
    # a backtested selection) ---
    "DMART": "Retail",

    "TATACONSUM": "FMCG", "VBL": "FMCG", "PGHH": "FMCG", "COLPAL": "FMCG",

    "ABBOTINDIA": "Pharma/Healthcare", "IPCALAB": "Pharma/Healthcare",
    "ALKEM": "Pharma/Healthcare", "SYNGENE": "Pharma/Healthcare",

    "ASTRAL": "Building Materials", "SUPREMEIND": "Building Materials",
    "APLAPOLLO": "Building Materials", "KAJARIACER": "Building Materials",

    "KEI": "Capital Goods/Infra",

    "BOSCHLTD": "Auto", "SKFINDIA": "Auto", "TIINDIA": "Auto",

    "SUNDARMFIN": "Financial Services", "HDFCAMC": "Financial Services",
    "ICICIPRULI": "Financial Services", "ICICIGI": "Financial Services",

    "IRCTC": "Travel/Tourism", "INDIGO": "Travel/Tourism",

    "NAVINFLUOR": "Chemicals", "VINATIORGA": "Chemicals",
}


def sector_for(symbol: str) -> str:
    return SECTOR_MAP.get(symbol, "Unclassified")


def check_sector_limit(symbol: str, open_positions: list) -> tuple:
    """
    Returns (ok: bool, reason: str|None). open_positions: list of position
    dicts with a "symbol" key (e.g. from paper_trading.open_positions_only()).
    """
    if not config.PORTFOLIO_PARAMS.get("enabled", True):
        return True, None

    sector = sector_for(symbol)
    if sector == "Unclassified":
        return True, None  # fail open rather than silently blocking unmapped symbols

    max_per_sector = config.PORTFOLIO_PARAMS.get("max_open_positions_per_sector", 2)
    same_sector_open = [p for p in open_positions if sector_for(p["symbol"]) == sector]

    if len(same_sector_open) >= max_per_sector:
        held = ", ".join(p["symbol"] for p in same_sector_open)
        return False, (
            f"sector cap reached: already {len(same_sector_open)} open position(s) in "
            f"{sector} ({held}), max is {max_per_sector}"
        )
    return True, None


def filter_by_sector_limit(signals: list, open_positions: list) -> tuple:
    """
    Splits BUY signals into (allowed, blocked) based on the sector cap.
    blocked is a list of (signal, reason) tuples so callers can report why
    a signal was held back rather than silently dropping it.
    """
    allowed, blocked = [], []
    # Track sector counts as we go, so two new BUY signals in the same
    # sector in the SAME run don't both slip through the cap independently.
    provisional = list(open_positions)
    for sig in signals:
        if sig.get("signal") != "BUY":
            allowed.append(sig)
            continue
        ok, reason = check_sector_limit(sig["symbol"], provisional)
        if ok:
            allowed.append(sig)
            provisional.append({"symbol": sig["symbol"]})
        else:
            blocked.append((sig, reason))
    return allowed, blocked
