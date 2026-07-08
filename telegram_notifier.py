"""
Sends signal notifications to you via Telegram Bot API.
Setup: message @BotFather on Telegram, /newbot, get the token.
Get your chat_id by messaging your new bot once, then visiting
https://api.telegram.org/bot<TOKEN>/getUpdates and reading the chat id
from the response (or just message @userinfobot).
"""
import requests
import config


def send_message(text: str) -> bool:
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("[warn] Telegram not configured; printing instead:\n", text)
        return False

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    resp = requests.post(url, data={
        "chat_id": config.TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
    }, timeout=15)

    if not resp.ok:
        print(f"[error] Telegram send failed: {resp.status_code} {resp.text}")
        return False
    return True


def _kite_chart_url(symbol: str, instrument_map: dict) -> str:
    if not instrument_map:
        return None
    token = instrument_map.get(symbol)
    if token is None:
        return None
    return f"https://kite.zerodha.com/chart/ext/tvc/NSE/{symbol}/{token}"


def format_signals_message(signals: list, instrument_map: dict = None,
                            blocked_by_sector: list = None,
                            blocked_by_correlation: list = None,
                            exit_events: list = None,
                            strength_context: dict = None,
                            beta_report: dict = None) -> str:
    """
    blocked_by_sector: list of (signal, reason) tuples from
    portfolio_construction.filter_by_sector_limit -- BUY signals held back
    by the sector-concentration cap.
    blocked_by_correlation: list of (signal, reason) tuples from
    portfolio_risk.filter_by_correlation_limit -- BUY signals held back by
    the correlation gate (only non-empty if that gate is enabled).
    exit_events: list of closed-position dicts from paper_trading.update()
    -- the automated exit engine's output for today.
    strength_context: calibration_cache.get_context() output, used to show
    each signal's historically observed win rate at its exact strength
    value, alongside the score itself.
    beta_report: portfolio_risk.portfolio_beta_report() output -- shown as
    context regardless of whether the correlation gate is enabled.
    """
    sells = [s for s in signals if s["signal"] == "SELL/EXIT"]
    buys = [s for s in signals if s["signal"] == "BUY"]

    # Every BUY signal is shown regardless of what it sizes to at your
    # configured capital -- this system does not decide affordability for
    # you or silently drop a signal because of it. suggested_quantity is
    # still computed and shown as a reference data point (it's genuinely
    # useful context), but you make the call on what to actually buy and
    # how much, manually, from this message.
    actionable = buys + sells
    lines = ["📊 *Daily Swing Scan*", ""]

    if exit_events:
        lines.append("*Paper-trade exits today (automated exit engine):*")
        for e in exit_events:
            sign = "+" if e["pnl"] >= 0 else ""
            lines.append(
                f"  🔔 {e['symbol']} — {e['exit_reason']} @ ₹{e['exit_price']} "
                f"(P&L {sign}{e['pnl']}, {sign}{e['return_pct']}%)"
            )
        lines.append("")

    if not actionable:
        lines.append("No signals above the Signal Strength threshold today.")
        if blocked_by_sector:
            lines.append(f"\n({len(blocked_by_sector)} BUY signal(s) held back by the sector-concentration cap.)")
        if blocked_by_correlation:
            lines.append(f"\n({len(blocked_by_correlation)} BUY signal(s) held back by the correlation gate.)")
        if beta_report and beta_report.get("portfolio_beta_avg") is not None:
            lines.append(f"\nOpen-position portfolio beta vs Nifty 50 (avg): {beta_report['portfolio_beta_avg']}")
        if not exit_events and len(lines) <= 2:
            return "📊 *Daily Swing Scan*\nNo signals above the Signal Strength threshold today."
        return "\n".join(lines)

    for s in sorted(actionable, key=lambda x: -x["confidence"]):
        emoji = "🟢" if s["signal"] == "BUY" else "🔴"
        strength_pct = round(s["confidence"] * 100)
        lines.append(f"{emoji} *{s['symbol']}* — {s['signal']} (Signal Strength {strength_pct}%)")
        lines.append(f"   Close: ₹{s['close']}  |  Reasons: {', '.join(s['reasons'])}")

        hist = (strength_context or {}).get("by_strength_value", {}).get(str(s["confidence"]))
        if hist:
            lines.append(
                f"   Historically at this strength: {hist['win_rate_pct']}% win rate "
                f"over {hist['trades']} backtested trades"
            )

        rs = s.get("relative_strength")
        if rs and rs.get("rs_vs_nifty_pct") is not None:
            nifty_part = f"{rs['rs_vs_nifty_pct']:+.1f}% vs Nifty"
            sector_part = ""
            if rs.get("rs_vs_sector_pct") is not None:
                sector_part = f", {rs['rs_vs_sector_pct']:+.1f}% vs {rs['sector']} peers"
            lines.append(f"   Relative strength ({rs['lookback_days']}d): {nifty_part}{sector_part}")

        if s["signal"] == "BUY":
            sizing = s.get("sizing") or {}
            lines.append(f"   Suggested stop: ₹{s['stop_loss']}  |  target: ₹{s['target']}")
            if sizing.get("qty", 0) >= 1:
                lines.append(f"   Suggested quantity: {sizing['qty']} share(s)  (₹{sizing['position_value']} position, risking ₹{sizing['risk_amount']})")
            else:
                reason = sizing.get("reason") or "no sizing available"
                lines.append(f"   Suggested quantity: 0 at your configured capital ({reason}) — shown anyway; size this yourself if you want in.")
        url = _kite_chart_url(s["symbol"], instrument_map)
        if url:
            lines.append(f"   [Open {s['symbol']} in Kite]({url})")
        lines.append("")

    if blocked_by_sector:
        lines.append(f"_({len(blocked_by_sector)} other BUY signal(s) held back by the sector-concentration cap -- see portfolio_construction.py.)_")
        lines.append("")

    if blocked_by_correlation:
        lines.append(f"_({len(blocked_by_correlation)} other BUY signal(s) held back by the correlation gate -- see portfolio_risk.py.)_")
        lines.append("")

    if beta_report and beta_report.get("portfolio_beta_avg") is not None:
        lines.append(f"_Open-position portfolio beta vs Nifty 50 (avg): {beta_report['portfolio_beta_avg']}_")
        lines.append("")

    lines.append("_Not financial advice. Signal Strength is a rule-based score (how many conditions agree), not a probability of profit. Size positions per your own risk management._")
    return "\n".join(lines)
