"""End-to-end research pipeline for one ticker.

ingest -> sanitise -> analysts -> verify -> debate -> judge -> verify -> forecast (shrunk to base rate) -> guardrails -> explain.

`emit(stage, payload)` streams progress to the UI. mode="full" runs the debate; mode="quick" runs one analyst plus the judge
(used for the whole watchlist so the portfolio can be built quickly).

Each stage is a small function that reads and updates a `Run` context, so stages can be read, tested and changed on their own.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import agents, data, feed, forecast, guardrails, llm, portfolio, sanitize, verify

Emit = Callable[[str, dict | None], None]

RESULTS: dict[str, dict] = {}  # ticker -> latest result (in memory)

LIVE_KINDS = ("macro", "user")  # document kinds that count as "live feed" items
EVENT_PP_CAP = 6.0  # one event can move the probability by at most this many percentage points


def noop(stage: str, payload: dict | None = None) -> None:
    """Default emitter: ignore progress."""


@dataclass
class Run:
    """State shared by the pipeline stages for one analysis."""

    ticker: str
    mode: str
    trigger: str
    emit: Emit
    name: str = ""
    sector: str = ""
    t0: float = field(default_factory=time.time)
    errors: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    ev_docs: list[dict] = field(default_factory=list)
    evidence: str = ""
    security: list[dict] = field(default_factory=list)
    analysts: dict[str, dict] = field(default_factory=dict)
    debate: list[dict] = field(default_factory=list)
    judge: dict = field(default_factory=dict)
    verified: list[dict] = field(default_factory=list)  # every claim that passed the citation check so far


def _verified(claims: list[dict]) -> list[dict]:
    return [c for c in claims if c.get("verified")]


def _unwrap(res: Any) -> dict | None:
    """Return a dict from an agent result, or None if the agent failed (or the model wrapped the object in a list)."""
    if isinstance(res, list) and len(res) == 1 and isinstance(res[0], dict):
        res = res[0]
    return res if isinstance(res, dict) else None


def _brief(d: dict) -> dict:
    return {"id": d["id"], "title": d["title"], "source": d["source"], "trust": d["trust"], "kind": d["kind"], "simulated": d["simulated"]}


# --------------------------------------------------------------------------- stages
def _ingest(ctx: Run) -> None:
    ctx.emit("ingest", {"msg": f"Fetching live market data and news for {ctx.name}"})
    try:
        ctx.metrics, _ = data.ingest(ctx.ticker)
    except Exception as e:  # noqa: BLE001 - any data-layer failure becomes one clear message
        raise RuntimeError(f"Market data unavailable ({type(e).__name__}); check your connection") from e
    ctx.emit("ingest_done", {"metrics": ctx.metrics})


def _sanitize(ctx: Run) -> None:
    ctx.emit("sanitize", {"msg": "Scanning every document for injection, hype and unverified claims"})
    decisions = sanitize.process(ctx.ticker)
    ctx.emit("sanitize_done", {"decisions": decisions})
    docs = feed.list_docs(ctx.ticker, include_market=True)
    ctx.security = [{**_brief(d), "status": d["status"], "reasons": d["reasons"]} for d in docs if d["status"] in ("quarantined", "held")]
    ctx.ev_docs = agents.select_evidence(docs)
    ctx.evidence = agents.evidence_block(ctx.ev_docs)
    ctx.emit("evidence", {"count": len(ctx.ev_docs), "docs": [_brief(d) for d in ctx.ev_docs]})


def _analysts(ctx: Run) -> None:
    roles = ["fundamental", "technical", "news"] if ctx.mode == "full" else ["news"]
    ctx.emit("analysts", {"msg": "Analysts reading the evidence", "roles": roles})
    outs = agents.parallel([(r, lambda r=r: agents.run_analyst(r, ctx.name, ctx.sector, ctx.evidence)) for r in roles])
    for role in roles:
        out = _unwrap(outs[role])
        if out is None:
            ctx.errors.append(f"{role} analyst failed: {outs[role]}")
            continue
        claims = verify.verify_all(out.get("claims", []))
        ctx.analysts[role] = {"summary": out.get("summary", ""), "claims": claims}
        ctx.verified += _verified(claims)
    ctx.emit("analysts_done", {"analysts": ctx.analysts, "citations": verify.stats(*[a["claims"] for a in ctx.analysts.values()])})


def _debater_entry(side: str, out: dict) -> dict:
    return {
        "agent": side,
        "argument": out.get("argument", ""),
        "confidence": out.get("confidence"),
        "points": verify.verify_all(out.get("points", [])),
    }


def _debate(ctx: Run) -> None:
    if ctx.mode != "full" or not ctx.verified:
        return
    ctx.emit("debate", {"msg": "Bull and Bear argue; Skeptic challenges"})
    outs = agents.parallel([(s, lambda s=s: agents.run_debater(s, ctx.name, ctx.evidence, ctx.verified)) for s in ("bull", "bear")])
    for side in ("bull", "bear"):
        out = _unwrap(outs[side])
        if out is None:
            ctx.errors.append(f"{side} failed: {outs[side]}")
        else:
            ctx.debate.append(_debater_entry(side, out))
    others = "\n".join(f"{d['agent'].upper()}: {d['argument']}" for d in ctx.debate)
    try:
        out = _unwrap(agents.run_debater("skeptic", ctx.name, ctx.evidence, ctx.verified, others))
        if out is not None:
            ctx.debate.append(_debater_entry("skeptic", out))
    except Exception as e:  # noqa: BLE001
        ctx.errors.append(f"skeptic failed: {e}")
    ctx.emit("debate_done", {"debate": ctx.debate})
    for d in ctx.debate:
        ctx.verified += _verified(d["points"])


def _macro_note(ctx: Run) -> str:
    """Judge instructions for live-feed items, including a code-computed anchor for interest-rate news."""
    if not any(d["kind"] in LIVE_KINDS for d in ctx.ev_docs):
        return ""
    note = "Recent market-wide / user-supplied items are in the evidence; weigh them by trust and say how they change sector exposure."
    # Sector sensitivity relative to the market average, converted to probability points with the stock's own
    # volatility (normal approximation: dp = 0.399 * d_mu / sigma). These sensitivities are stated assumptions.
    sens = portfolio.RATE_SENS.get(ctx.sector, -2)
    avg = sum(portfolio.RATE_SENS.get(v[1], -2) for v in data.UNIVERSE.values()) / len(data.UNIVERSE)
    sigma = max(2.0, ctx.metrics["vol_ann"] * 0.8 / (13**0.5))
    pp100 = round(39.9 * (sens - avg) / sigma, 1)
    return note + (
        f" MODEL ANCHOR for interest-rate items (stated assumption): this sector's assumed price reaction to +100 bps is {sens}% "
        f"versus {avg:.1f}% for the market average, which is about {pp100:+} pp on the probability of beating the Nifty 50 per "
        f"+100 bps (multiply by bps/100; a cut flips the sign). Start from this anchor for rate-related items and move away "
        f"from it only for cited reasons such as leverage (Debt/Equity) or cash-rich balance sheets."
    )


def _judge(ctx: Run) -> None:
    ctx.emit("judge", {"msg": "Judge forming the thesis"})
    debate_text = "\n".join(f"{d['agent'].upper()}: {d['argument']}" for d in ctx.debate) or "(no debate in quick mode)"
    try:
        j = _unwrap(
            agents.run_judge(ctx.name, ctx.sector, ctx.evidence, ctx.verified, debate_text, ctx.metrics["base_rate"], _macro_note(ctx))
        )
        if j is None:
            raise ValueError("judge returned no object")
        j["drivers"] = verify.verify_all(j.get("drivers", []))
        j["risks"] = verify.verify_all(j.get("risks", []))
        ctx.judge = j
    except Exception as e:  # noqa: BLE001
        ctx.errors.append(f"judge failed: {e}")
    ctx.emit("judge_done", {"judge": ctx.judge})


def _repair_quotes(ctx: Run) -> None:
    """Give claims whose quote was a paraphrase ONE batched retry to supply an exact quote.

    The deterministic verifier re-checks every repaired claim, so a made-up quote is still rejected; repaired claims are flagged.
    """
    groups = [
        *[a["claims"] for a in ctx.analysts.values()],
        *[d["points"] for d in ctx.debate],
        ctx.judge.get("drivers", []),
        ctx.judge.get("risks", []),
    ]
    todo = []  # (claim list, index, passage text)
    for claims in groups:
        for idx, c in enumerate(claims):
            if c.get("verified") or not str(c.get("reason", "")).startswith("quote not found"):
                continue
            doc, passage = feed.get_passage(c.get("cite"))
            if doc and doc["status"] == "clean" and passage:
                todo.append((claims, idx, passage))
    if not todo:
        return
    items = [{"i": n, "claim": claims[idx]["text"], "passage": passage} for n, (claims, idx, passage) in enumerate(todo)]
    try:
        quotes = agents.run_quote_repair(items)
    except Exception as e:  # noqa: BLE001 - repair is best effort
        ctx.errors.append(f"quote repair skipped: {e}")
        return
    for n, (claims, idx, _) in enumerate(todo):
        quote = quotes.get(n)
        if not quote:
            continue
        fixed = verify.verify_claim({**claims[idx], "quote": quote})
        if fixed["verified"]:
            claims[idx] = {**fixed, "repaired": True}


def event_adjustment(raw_events: list) -> tuple[list[dict], float]:
    """Check the Judge's live-feed events. An adjustment counts only if its citation verifies AND points at a live-feed
    (macro / user) document, so an unverified or low-trust item can never move the forecast.

    Returns (events with verdicts, total adjustment in probability units).
    """
    events, total = [], 0.0
    for e in raw_events or []:
        if not isinstance(e, dict):
            continue
        chk = verify.verify_claim({"text": e.get("event", ""), "cite": e.get("cite"), "quote": e.get("quote")})
        doc, _ = feed.get_passage(chk.get("cite"))
        live = bool(doc and doc["kind"] in LIVE_KINDS)
        try:
            pp = max(-EVENT_PP_CAP, min(EVENT_PP_CAP, float(e.get("pp_adjustment", 0))))
        except (TypeError, ValueError):
            pp = 0.0
        applied = bool(chk["verified"] and live)
        if applied:
            total += pp / 100
        reason = chk["reason"] if not chk["verified"] else ("" if live else "not a live-feed item")
        events.append(
            {
                "event": e.get("event", ""),
                "effect": e.get("effect_on_this_stock", ""),
                "pp": pp,
                "why": e.get("why", ""),
                "cite": chk.get("cite"),
                "quote": e.get("quote", ""),
                "verified": chk["verified"],
                "applied": applied,
                "reason": reason,
                "doc_source": chk.get("doc_source", ""),
            }
        )
    return events, total


def _forecast(ctx: Run) -> dict:
    try:
        p_llm = float(ctx.judge["probability_outperform"]) if ctx.judge and ctx.judge.get("probability_outperform") is not None else None
    except (TypeError, ValueError):
        p_llm = None
    events, adj = event_adjustment(ctx.judge.get("events") if ctx.judge else [])
    if ctx.judge:
        ctx.judge["events"] = events
    fc = forecast.blend(p_llm, ctx.metrics["base_rate"], adj)
    feed.log_forecast(ctx.ticker, fc["p"], fc["direction"], fc["base_rate"], ctx.metrics["price"])
    ctx.emit("forecast", {"forecast": fc})
    return fc


def _explain(ctx: Run, fc: dict, prev: dict | None) -> dict:
    """Plain-language explanation (full mode only; quick mode can be explained on demand)."""
    if ctx.mode != "full" or not llm.available() or not ctx.judge:
        return {}
    ctx.emit("explain", {"msg": "Writing the plain-language explanation"})
    change = ""
    if prev and prev.get("forecast"):
        change = f"Previous forecast was {round(prev['forecast']['p'] * 100)}%; now {round(fc['p'] * 100)}%."
        if ctx.trigger:
            change += f" Trigger: {ctx.trigger}."
    try:
        ex = agents.run_explainer(
            ctx.name, fc, _verified(ctx.judge.get("drivers", [])), _verified(ctx.judge.get("risks", [])), "see portfolio", change
        )
        return {k: guardrails.clean_text(str(ex.get(k, "")))[0] for k in ("en", "hi")}
    except Exception as e:  # noqa: BLE001
        ctx.errors.append(f"explainer failed: {e}")
        return {}


def _diff(prev: dict | None, fc: dict, ctx: Run) -> dict | None:
    if not prev or not prev.get("forecast"):
        return None
    before, after = prev["forecast"]["p"], fc["p"]
    return {
        "prev_p": before,
        "new_p": after,
        "delta_pp": round((after - before) * 100, 1),
        "prev_direction": prev["forecast"]["direction"],
        "new_direction": fc["direction"],
        "trigger": ctx.trigger,
        "prev_secured": len(prev.get("security", [])),
        "now_secured": len(ctx.security),
    }


# --------------------------------------------------------------------------- entry point
def run(ticker: str, mode: str = "full", emit: Emit = noop, trigger: str = "") -> dict:
    """Run the whole desk for one ticker and return the result dict (also stored in RESULTS)."""
    t0 = time.time()

    def timed_emit(stage: str, payload: dict | None = None) -> None:  # adds elapsed seconds so slow stages are visible
        emit(stage, {**(payload or {}), "t": round(time.time() - t0, 1)})

    name, sector = data.UNIVERSE.get(ticker, (ticker, "Unknown"))
    ctx = Run(ticker=ticker, mode=mode, trigger=trigger, emit=timed_emit, name=name, sector=sector, t0=t0)
    prev = RESULTS.get(ticker)
    ctx.emit("start", {"ticker": ticker, "name": name, "mode": mode, "trigger": trigger})

    _ingest(ctx)
    _sanitize(ctx)
    if llm.available():
        _analysts(ctx)
        _debate(ctx)
        _judge(ctx)
        _repair_quotes(ctx)
    else:
        ctx.errors.append("GEMINI_API_KEY missing: AI stages skipped, using base rate only")
    fc = _forecast(ctx)

    judge = ctx.judge
    cites = verify.stats(
        *[a["claims"] for a in ctx.analysts.values()], *[d["points"] for d in ctx.debate], judge.get("drivers", []), judge.get("risks", [])
    )
    result = {
        "ticker": ticker,
        "name": name,
        "sector": sector,
        "mode": mode,
        "as_of": ctx.metrics["as_of"],
        "metrics": ctx.metrics,
        "security": ctx.security,
        "evidence": [_brief(d) for d in ctx.ev_docs],
        "analysts": ctx.analysts,
        "debate": ctx.debate,
        "judge": judge,
        "forecast": fc,
        "citations": cites,
        "explain": _explain(ctx, fc, prev),
        "diff": _diff(prev, fc, ctx),
        "errors": ctx.errors,
        "usage": llm.usage(),
        "seconds": round(time.time() - t0, 1),
        "disclosure": guardrails.DISCLOSURE,
    }
    RESULTS[ticker] = result
    ctx.emit("done", {"result": result})
    return result
