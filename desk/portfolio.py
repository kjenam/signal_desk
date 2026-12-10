"""Risk-managed PAPER portfolio. Pure code, no LLM: limits are enforced mechanically, never by prompt.

Limits: 10% per position, 30% per sector, >=10% cash, 10% max historical drawdown, stress-test loss budget 8% of NAV.
Long-only (paper). Every rejected / scaled-down trade is listed with the rule that did it.
"""

import pandas as pd

from . import data

CAPITAL = 1_000_000  # INR, paper
LIMITS = {"max_position": 0.10, "max_sector": 0.30, "min_cash": 0.10, "max_drawdown": 0.10, "stress_budget": 0.08}
# Assumed price impact (%) of a +100 bps rate shock by sector. These are stated assumptions, not forecasts.
RATE_SENS = {
    "Financial Services": -4,
    "Real Estate": -8,
    "Consumer Cyclical": -5,
    "Industrials": -3,
    "Utilities": -3,
    "Communication Services": -3,
    "Technology": -1,
    "Energy": -1.5,
    "Healthcare": -1,
    "Consumer Defensive": -1.5,
}


def _dd(weights):
    """Max drawdown (fraction, positive) of the weighted basket over the last year (cash earns 0)."""
    rets = []
    for t, w in weights.items():
        if w > 0:
            rets.append(data.series(t).pct_change().dropna()[-250:] * w)
    if not rets:
        return 0.0
    r = pd.concat(rets, axis=1).fillna(0).sum(axis=1)
    curve = (1 + r).cumprod()
    return float(-(curve / curve.cummax() - 1).min())


def _stress(weights, betas, sectors):
    mkt = sum(w * betas.get(t, 1.0) for t, w in weights.items()) * 0.10
    by_sec = {}
    for t, w in weights.items():
        by_sec[sectors[t]] = by_sec.get(sectors[t], 0) + w
    sec = (max(by_sec.values()) if by_sec else 0) * 0.15
    rate = -sum(w * RATE_SENS.get(sectors[t], -2) / 100 for t, w in weights.items())  # +100 bps
    return {"market_-10%": round(mkt * 100, 2), "worst_sector_-15%": round(sec * 100, 2), "rates_+100bps": round(max(rate, 0) * 100, 2)}


def build(forecasts):
    """forecasts: {ticker: {'p':..., 'direction':...}} -> portfolio dict."""
    log, w = [], {}
    sectors, betas, prices, vols = {}, {}, {}, {}
    for t, f in forecasts.items():
        m = data.metrics(t)
        sectors[t], betas[t], prices[t], vols[t] = data.sector_of(t), m["beta"], m["price"], m["vol_ann"]
        edge = f["p"] - 0.5
        if edge <= 0.03:
            w[t] = 0.0
            log.append(
                {
                    "ticker": t,
                    "rule": "no_edge",
                    "msg": f"{t}: probability {round(f['p'] * 100)}% gives no meaningful edge; paper portfolio is long-only, weight 0%.",
                }
            )
            continue
        vol_adj = min(1.5, max(0.5, 22 / max(vols[t], 1)))
        raw = (edge / 0.15) * LIMITS["max_position"] * vol_adj
        if raw > LIMITS["max_position"]:
            log.append(
                {
                    "ticker": t,
                    "rule": "max_position",
                    "msg": f"{t}: wanted {raw * 100:.1f}%, capped at {LIMITS['max_position'] * 100:.0f}% position limit.",
                }
            )
            raw = LIMITS["max_position"]
        w[t] = raw
    # sector cap
    by_sec = {}
    for t in w:
        by_sec.setdefault(sectors[t], []).append(t)
    for s, ts in by_sec.items():
        tot = sum(w[t] for t in ts)
        if tot > LIMITS["max_sector"]:
            k = LIMITS["max_sector"] / tot
            for t in ts:
                w[t] *= k
            log.append(
                {
                    "ticker": ",".join(ts),
                    "rule": "max_sector",
                    "msg": f"{s}: {tot * 100:.1f}% exceeds the {LIMITS['max_sector'] * 100:.0f}% sector limit; scaled down.",
                }
            )
    # cash buffer
    tot = sum(w.values())
    cap = 1 - LIMITS["min_cash"]
    if tot > cap:
        k = cap / tot
        w = {t: x * k for t, x in w.items()}
        log.append(
            {
                "ticker": "*",
                "rule": "min_cash",
                "msg": f"Invested {tot * 100:.1f}% > {cap * 100:.0f}%; scaled to keep {LIMITS['min_cash'] * 100:.0f}% cash.",
            }
        )
    # drawdown + stress, de-risk loop
    for i in range(30):
        dd = _dd(w)
        st = _stress({t: x for t, x in w.items() if x > 0}, betas, sectors)
        worst = max(st.values()) if st else 0
        if dd <= LIMITS["max_drawdown"] and worst <= LIMITS["stress_budget"] * 100:
            break
        why = (
            f"historical drawdown {dd * 100:.1f}% > {LIMITS['max_drawdown'] * 100:.0f}%"
            if dd > LIMITS["max_drawdown"]
            else f"stress loss {worst:.1f}% > {LIMITS['stress_budget'] * 100:.0f}% budget"
        )
        w = {t: x * 0.9 for t, x in w.items()}
        if i == 0 or i % 5 == 0:
            log.append({"ticker": "*", "rule": "drawdown/stress", "msg": f"De-risking: {why}; scaling all positions down."})
    dd = _dd(w)
    st = _stress({t: x for t, x in w.items() if x > 0}, betas, sectors)
    hold = []
    for t, x in sorted(w.items(), key=lambda kv: -kv[1]):
        amt = x * CAPITAL
        hold.append(
            {
                "ticker": t,
                "name": data.UNIVERSE.get(t, (t, ""))[0],
                "sector": sectors[t],
                "weight": round(x * 100, 2),
                "amount": round(amt),
                "shares": int(amt // prices[t]) if x > 0 else 0,
                "price": prices[t],
                "p": forecasts[t]["p"],
                "direction": forecasts[t]["direction"],
            }
        )
    sec_w = {}
    for h in hold:
        sec_w[h["sector"]] = round(sec_w.get(h["sector"], 0) + h["weight"], 2)
    invested = round(sum(h["weight"] for h in hold), 2)
    return {
        "capital": CAPITAL,
        "holdings": hold,
        "invested_pct": invested,
        "cash_pct": round(100 - invested, 2),
        "sector_weights": sec_w,
        "max_drawdown_pct": round(dd * 100, 2),
        "stress": {k: {"loss_pct": v, "pass": v <= LIMITS["stress_budget"] * 100} for k, v in st.items()},
        "limits": {k: round(v * 100, 1) for k, v in LIMITS.items()},
        "rule_log": log,
        "assumptions": "Rate-shock sensitivities by sector are stated assumptions; beta measured vs Nifty 50 over 2y. Paper money only.",
    }
