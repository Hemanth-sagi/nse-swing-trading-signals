"""
Turns a BUY signal (entry price + ATR-based stop-loss) into an actual share
quantity, given your real capital and risk settings in config.RISK_PARAMS.

Two independent caps are applied, and the smaller one wins:
  1. Risk-based: never risk more than risk_per_trade_pct of capital if the
     stop-loss is hit. qty = floor(risk_amount / (entry_price - stop_loss)).
  2. Position-cap: never put more than max_position_pct_of_capital of
     capital into one position. qty = floor(max_position_value / entry_price).

With small capital, many stocks will size to 0 shares -- that's the math
correctly telling you the position isn't viable at this capital, not a bug.
A BUY signal with qty=0 gets excluded from notifications rather than telling
you to "buy 0 shares", which would just be confusing.
"""
import math

import config


def suggested_quantity(entry_price: float, stop_loss: float, volatility_scalar: float = 1.0) -> dict:
    """
    volatility_scalar: from volatility_targeting.py, defaults to 1.0 (no
    change) unless config.VOLATILITY_TARGETING_PARAMS['enabled'] is True.
    Scales the RISK budget only -- the position-value cap (never put more
    than max_position_pct_of_capital into one name) is untouched, so this
    can only shrink or grow risk-based sizing within that hard ceiling.
    """
    rp = config.RISK_PARAMS
    capital = rp["capital"]
    risk_amount = capital * rp["risk_per_trade_pct"] / 100 * volatility_scalar
    max_position_value = capital * rp["max_position_pct_of_capital"] / 100

    per_share_risk = entry_price - stop_loss
    if per_share_risk <= 0 or entry_price <= 0:
        return {"qty": 0, "position_value": 0, "reason": "invalid entry/stop price"}

    qty_by_risk = math.floor(risk_amount / per_share_risk)
    qty_by_cap = math.floor(max_position_value / entry_price)
    qty = max(0, min(qty_by_risk, qty_by_cap))

    reason = None
    if qty < 1:
        if qty_by_cap < 1:
            reason = (
                f"1 share (₹{entry_price:.0f}) exceeds your position cap of "
                f"₹{max_position_value:.0f} ({rp['max_position_pct_of_capital']}% of capital)"
            )
        else:
            reason = (
                f"risk-based sizing rounds to 0 shares: ₹{risk_amount:.0f} risk budget "
                f"÷ ₹{per_share_risk:.0f} stop distance"
            )

    return {
        "qty": qty,
        "position_value": round(qty * entry_price, 2),
        "risk_amount": round(risk_amount, 2),
        "reason": reason,
    }
