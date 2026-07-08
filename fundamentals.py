"""
Fundamentals fetching and filtering, applied to the watchlist before
technical signals are computed.

Data source: yfinance (Yahoo Finance), using .NS tickers. This is free
and convenient but NOT an official/guaranteed-accurate source for Indian
fundamentals -- field coverage and units are occasionally inconsistent
(e.g. debtToEquity sometimes looks like a ratio, sometimes like a
percentage, depending on the ticker). Spot-check a handful of values
against screener.in before trusting the filter blindly. If you need
reliable fundamentals for real capital decisions, a paid data vendor is
worth it.

Fundamentals change slowly (quarterly), so results are cached to disk and
only refreshed every FUNDAMENTAL_FILTERS['cache_refresh_days'] days --
both to avoid hammering Yahoo's API and because there's no reason to
re-fetch a P/E ratio every single day.
"""
import json
import os
from datetime import datetime, timedelta

import config

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fundamentals_cache.json")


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
    max_age = timedelta(days=config.FUNDAMENTAL_FILTERS.get("cache_refresh_days", 7))
    return datetime.utcnow() - fetched_at < max_age


def fetch_fundamentals(symbol: str, use_cache: bool = True) -> dict:
    """Returns a dict of fundamental metrics for one NSE symbol, or None on failure."""
    cache = _load_cache()
    cached = cache.get(symbol)
    if use_cache and cached and _is_fresh(cached["fetched_at"]):
        return cached["data"]

    try:
        import yfinance as yf
        info = yf.Ticker(f"{symbol}.NS").info
    except Exception as e:
        print(f"[warn] fundamentals fetch failed for {symbol}: {e}")
        return cached["data"] if cached else None

    data = {
        "pe_ratio": info.get("trailingPE"),
        "forward_pe": info.get("forwardPE"),
        "debt_to_equity": info.get("debtToEquity"),
        "roe": info.get("returnOnEquity"),
        "profit_margin": info.get("profitMargins"),
        "price_to_book": info.get("priceToBook"),
        "market_cap": info.get("marketCap"),
    }
    cache[symbol] = {"data": data, "fetched_at": datetime.utcnow().isoformat()}
    _save_cache(cache)
    return data


def passes_filter(fund: dict, filters: dict = None) -> tuple:
    """Returns (passes: bool, reasons: list[str]). reasons explains exclusions
    and also flags missing data so you know the filter is a judgment call,
    not a guarantee."""
    filters = filters or config.FUNDAMENTAL_FILTERS
    if fund is None:
        return False, ["no fundamental data available"]

    ok = True
    reasons = []

    pe = fund.get("pe_ratio")
    if filters.get("max_pe") is not None:
        if pe is None:
            reasons.append("P/E unavailable")
        elif pe <= 0 or pe > filters["max_pe"]:
            ok = False
            reasons.append(f"P/E {pe:.1f} outside acceptable range (max {filters['max_pe']})")

    de = fund.get("debt_to_equity")
    if filters.get("max_debt_to_equity") is not None:
        if de is None:
            reasons.append("D/E unavailable")
        elif de > filters["max_debt_to_equity"]:
            ok = False
            reasons.append(f"D/E {de:.1f} exceeds max {filters['max_debt_to_equity']}")

    roe = fund.get("roe")
    if filters.get("min_roe") is not None:
        if roe is None:
            reasons.append("ROE unavailable")
        elif roe < filters["min_roe"]:
            ok = False
            reasons.append(f"ROE {roe * 100:.1f}% below min {filters['min_roe'] * 100:.1f}%")

    return ok, reasons


def filter_watchlist(symbols: list, filters: dict = None) -> tuple:
    """Returns (passed: list[str], rejected: dict[str, list[str]])."""
    filters = filters or config.FUNDAMENTAL_FILTERS
    passed, rejected = [], {}
    for symbol in symbols:
        fund = fetch_fundamentals(symbol)
        ok, reasons = passes_filter(fund, filters)
        if ok:
            passed.append(symbol)
        else:
            rejected[symbol] = reasons
    return passed, rejected
