"""End-to-end research pipeline for one ticker.

ingest -> sanitise -> analysts -> verify -> debate -> judge -> verify -> forecast (shrunk to base rate) -> guardrails -> explain.
`emit(stage, payload)` streams progress to the UI. mode="full" runs the debate; mode="quick" is one analyst + judge (used for
the whole watchlist so the portfolio can be built).
"""
import time

from . import agents, data, feed, forecast, guardrails, llm, portfolio, sanitize, verify

RESULTS = {}  # ticker -> latest result (in memory)


def _emit_default(stage, payload=None):
    pass


def _vc(res):
    return [c for c in res if c.get("verified")]


def _safe(res, default):
    if isinstance(res, list) and len(res) == 1 and isinstance(res[0], dict):  # model wrapped the object in a list
        res = res[0]
    return default if isinstance(res, Exception) or not isinstance(res, dict) else res


def run(ticker, mode="full", emit=_emit_default, trigger=""):
    t0 = time.time()
    _emit = emit

    def emit(stage, payload=None):  # noqa: F811  (adds elapsed seconds so slow stages are visible)
        _emit(stage, {**(payload or {}), "t": round(time.time() - t0, 1)})

    name, sector = data.UNIVERSE.get(ticker, (ticker, "Unknown"))
    prev = RESULTS.get(ticker)
    errors = []
    emit("start", {"ticker": ticker, "name": name, "mode": mode, "trigger": trigger})

    # 1. ingest
    emit("ingest", {"msg": f"Fetching live market data and news for {name}"})
    try:
        metrics, _ = data.ingest(ticker)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Market data unavailable ({type(e).__name__}); check your connection") from e
    emit("ingest_done", {"metrics": metrics})

    # 2. sanitise
    emit("sanitize", {"msg": "Scanning every document for injection, hype and unverified claims"})
    decisions = sanitize.process(ticker)
    emit("sanitize_done", {"decisions": decisions})
    all_docs = feed.list_docs(ticker, include_market=True)
    security = [{"id": d["id"], "title": d["title"], "source": d["source"], "trust": d["trust"], "status": d["status"],
                 "reasons": d["reasons"], "simulated": d["simulated"], "kind": d["kind"]}
                for d in all_docs if d["status"] in ("quarantined", "held")]
    ev_docs = agents.select_evidence(all_docs)
    evidence = agents.evidence_block(ev_docs)
    emit("evidence", {"count": len(ev_docs), "docs": [{"id": d["id"], "title": d["title"], "source": d["source"], "trust": d["trust"], "kind": d["kind"],
                                                         "simulated": d["simulated"]} for d in ev_docs]})

    analysts, debate, judge = {}, [], {}
    verified_all = []
    if not llm.available():
        errors.append("GEMINI_API_KEY missing: AI stages skipped, using base rate only")
    else:
        # 3. analysts
        roles = ["fundamental", "technical", "news"] if mode == "full" else ["news"]
        emit("analysts", {"msg": "Analysts reading the evidence", "roles": roles})
        outs = agents.parallel([(r, (lambda r=r: agents.run_analyst(r, name, sector, evidence))) for r in roles])
        for r in roles:
            o = _safe(outs[r], None)
            if o is None:
                errors.append(f"{r} analyst failed: {outs[r]}")
                continue
            claims = verify.verify_all(o.get("claims", []))
            analysts[r] = {"summary": o.get("summary", ""), "claims": claims}
            verified_all += _vc(claims)
        emit("analysts_done", {"analysts": analysts, "citations": verify.stats(*[a["claims"] for a in analysts.values()])})

        # 4. debate
        if mode == "full" and verified_all:
            emit("debate", {"msg": "Bull and Bear argue; Skeptic challenges"})
            outs = agents.parallel([("bull", lambda: agents.run_debater("bull", name, evidence, verified_all)),
                                    ("bear", lambda: agents.run_debater("bear", name, evidence, verified_all))])
            for side in ("bull", "bear"):
                o = _safe(outs[side], None)
                if o is None:
                    errors.append(f"{side} failed: {outs[side]}")
                    continue
                debate.append({"agent": side, "argument": o.get("argument", ""), "confidence": o.get("confidence"),
                               "points": verify.verify_all(o.get("points", []))})
            others = "\n".join(f"{d['agent'].upper()}: {d['argument']}" for d in debate)
            try:
                o = agents.run_debater("skeptic", name, evidence, verified_all, others)
                debate.append({"agent": "skeptic", "argument": o.get("argument", ""), "confidence": o.get("confidence"),
                               "points": verify.verify_all(o.get("points", []))})
            except Exception as e:  # noqa: BLE001
                errors.append(f"skeptic failed: {e}")
            emit("debate_done", {"debate": debate})
            for d in debate:
                verified_all += _vc(d["points"])

        # 5. judge
        emit("judge", {"msg": "Judge forming the thesis"})
        macro = [d for d in ev_docs if d["kind"] in ("macro", "user")]
        macro_note = ("Recent market-wide / user-supplied items are in the evidence; weigh them by trust and say how they change sector exposure."
                      if macro else "")
        if macro:
            # Code-computed anchor for interest-rate items: sector sensitivity relative to the market average, converted to
            # probability points with the stock's own volatility (normal approx: dp = 0.399 * d_mu / sigma).
            sens = portfolio.RATE_SENS.get(sector, -2)
            avg = sum(portfolio.RATE_SENS.get(v[1], -2) for v in data.UNIVERSE.values()) / len(data.UNIVERSE)
            sigma = max(2.0, metrics["vol_ann"] * 0.8 / (13 ** 0.5))
            pp100 = round(39.9 * (sens - avg) / sigma, 1)
            macro_note += (f" MODEL ANCHOR for interest-rate items (stated assumption): this sector's assumed price reaction to +100 bps is {sens}% "
                           f"versus {avg:.1f}% for the market average, which is about {pp100:+} pp on the probability of beating the Nifty 50 per +100 bps "
                           f"(multiply by bps/100; a cut flips the sign). Start from this anchor for rate-related items and move away from it only "
                           f"for cited reasons such as leverage (Debt/Equity) or cash-rich balance sheets.")
        debate_text = "\n".join(f"{d['agent'].upper()}: {d['argument']}" for d in debate) or "(no debate in quick mode)"
        try:
            j = agents.run_judge(name, sector, evidence, verified_all, debate_text, metrics["base_rate"], macro_note)
            j["drivers"] = verify.verify_all(j.get("drivers", []))
            j["risks"] = verify.verify_all(j.get("risks", []))
            judge = j
        except Exception as e:  # noqa: BLE001
            errors.append(f"judge failed: {e}")
        emit("judge_done", {"judge": judge})

    # 6. forecast (shrunk to base rate)
    p_llm = judge.get("probability_outperform") if judge else None
    try:
        p_llm = float(p_llm) if p_llm is not None else None
    except (TypeError, ValueError):
        p_llm = None
    # Live-feed event adjustments: only counted if the citation verifies AND points at a live-feed (macro / user) document.
    events, adj = [], 0.0
    for e in (judge.get("events") or []) if judge else []:
        if not isinstance(e, dict):
            continue
        chk = verify.verify_claim({"text": e.get("event", ""), "cite": e.get("cite"), "quote": e.get("quote")})
        doc, _ = feed.get_passage(chk.get("cite"))
        live = bool(doc and doc["kind"] in ("macro", "user"))
        try:
            pp = max(-6.0, min(6.0, float(e.get("pp_adjustment", 0))))
        except (TypeError, ValueError):
            pp = 0.0
        applied = bool(chk["verified"] and live)
        if applied:
            adj += pp / 100
        events.append({"event": e.get("event", ""), "effect": e.get("effect_on_this_stock", ""), "pp": pp, "why": e.get("why", ""),
                       "cite": chk.get("cite"), "quote": e.get("quote", ""), "verified": chk["verified"], "applied": applied,
                       "reason": chk["reason"] if not live and chk["verified"] is False else ("not a live-feed item" if chk["verified"] and not live else chk["reason"]),
                       "doc_source": chk.get("doc_source", "")})
    if judge:
        judge["events"] = events
    fc = forecast.blend(p_llm, metrics["base_rate"], adj)
    feed.log_forecast(ticker, fc["p"], fc["direction"], fc["base_rate"], metrics["price"])
    emit("forecast", {"forecast": fc})

    drivers = _vc(judge.get("drivers", [])) if judge else []
    risks = _vc(judge.get("risks", [])) if judge else []
    cites = verify.stats(*[a["claims"] for a in analysts.values()], *[d["points"] for d in debate],
                         judge.get("drivers", []) if judge else [], judge.get("risks", []) if judge else [])

    # 7. explain (full mode only; quick mode can be explained on demand)
    explain = {}
    if mode == "full" and llm.available() and judge:
        emit("explain", {"msg": "Writing the plain-language explanation"})
        change = ""
        if prev and prev.get("forecast"):
            change = f"Previous forecast was {round(prev['forecast']['p'] * 100)}%; now {round(fc['p'] * 100)}%."
            if trigger:
                change += f" Trigger: {trigger}."
        try:
            ex = agents.run_explainer(name, fc, drivers, risks, "see portfolio", change)
            explain = {k: guardrails.clean_text(str(ex.get(k, "")))[0] for k in ("en", "hi")}
        except Exception as e:  # noqa: BLE001
            errors.append(f"explainer failed: {e}")

    diff = None
    if prev and prev.get("forecast"):
        pd_, pn = prev["forecast"]["p"], fc["p"]
        diff = {"prev_p": pd_, "new_p": pn, "delta_pp": round((pn - pd_) * 100, 1), "prev_direction": prev["forecast"]["direction"],
                "new_direction": fc["direction"], "trigger": trigger,
                "prev_secured": len(prev.get("security", [])), "now_secured": len(security)}

    result = {"ticker": ticker, "name": name, "sector": sector, "mode": mode, "as_of": metrics["as_of"], "metrics": metrics,
              "security": security, "evidence": [{"id": d["id"], "title": d["title"], "source": d["source"], "trust": d["trust"], "kind": d["kind"],
                                                  "simulated": d["simulated"]} for d in ev_docs],
              "analysts": analysts, "debate": debate, "judge": judge, "forecast": fc, "citations": cites, "explain": explain,
              "diff": diff, "errors": errors, "usage": llm.usage(), "seconds": round(time.time() - t0, 1),
              "disclosure": guardrails.DISCLOSURE}
    if prev and mode == "quick" and prev.get("explain") and not explain:
        result["explain"] = {}
    RESULTS[ticker] = result
    emit("done", {"result": result})
    return result
