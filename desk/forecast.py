"""Forecast = LLM judgement shrunk toward a measured base rate.

Target: P(stock beats the Nifty 50 over the next ~4 weeks / 20 trading days).
The base rate is measured from two years of rolling 20-day windows (data.metrics). An LLM that is overconfident
cannot push the final number far from what history supports: p = base + W * (p_llm - base), clamped.
"""

SHRINK_W = 0.5
LO, HI = 0.25, 0.75


EVENT_CAP = 0.08  # total live-event adjustment is bounded to +/- 8 percentage points


def blend(p_llm, base_rate, event_adj=0.0):
    """event_adj: verified live-feed event adjustment in probability units (e.g. -0.03 = -3 pp)."""
    base = base_rate if base_rate is not None else 0.5
    if p_llm is None:
        p, note = base, "LLM unavailable: using the historical base rate only"
    else:
        p_llm = min(0.95, max(0.05, float(p_llm)))
        p = base + SHRINK_W * (p_llm - base)
        note = f"LLM said {round(p_llm * 100)}%, shrunk 50% toward the {round(base * 100)}% historical base rate"
    p = min(HI, max(LO, p))
    event_adj = max(-EVENT_CAP, min(EVENT_CAP, float(event_adj or 0.0)))
    if event_adj:
        p = min(0.85, max(0.15, p + event_adj))
        note += f"; live-event adjustment {event_adj * 100:+.1f} pp (verified, cited)"
    if p >= 0.55:
        direction = "outperform"
    elif p <= 0.45:
        direction = "underperform"
    else:
        direction = "neutral"
    return {
        "p": round(p, 3),
        "direction": direction,
        "base_rate": round(base, 3),
        "event_adj": round(event_adj, 3),
        "p_llm": None if p_llm is None else round(p_llm, 3),
        "horizon": "4 weeks (20 trading days)",
        "benchmark": "Nifty 50",
        "note": note,
    }
