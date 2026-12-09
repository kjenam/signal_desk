# Signal Desk: an AI research desk that is right, sourced and hard to fool

Built for **PromptWaves** (jsmyn.labs, 9-10 Dec 2026), problem statement *"Signal in the noise"*.
A multi-agent research desk for first-time Indian investors: it researches NSE stocks, debates them, commits to a
probability, cites every claim, rejects manipulation, builds a risk-limited **paper** portfolio, and explains itself in plain
English or Hindi.

> **Education only, not investment advice.** Paper trades only. No real money, no brokerage connection. Forecasts are
> probabilities, not promises.

## What it does (the eight requirements)

| # | Requirement | How |
|---|---|---|
| 1 | Researches | yfinance prices, fundamentals and news; Google News RSS. Momentum numbers (returns, RSI, volatility, beta) are computed in code, not by the LLM. |
| 2 | Debates | Fundamental, Price/Momentum and News analysts, then **Bull, Bear and Skeptic** agents, then a **Judge** agent forms the thesis. |
| 3 | Commits to a forecast | `P(stock beats Nifty 50 over the next 4 weeks)`. The LLM's probability is **shrunk 50% toward a measured historical base rate** (2y of rolling 20-day windows), so an overconfident model cannot dominate. |
| 4 | Cites everything | Every claim carries a passage id and a verbatim quote. A **deterministic verifier** (`desk/verify.py`) checks the passage exists, its document is clean, the quote is really in it, and every number in the claim appears in the source. Failures are dropped and shown struck through. The UI reports citation accuracy per run. |
| 5 | Rejects manipulation | Defence in depth in `desk/sanitize.py` (see below). Quarantined and held items stay visible in a Security Log but never reach an agent. |
| 6 | Manages risk | `desk/portfolio.py`, pure code: 10% per position, 30% per sector, 10% cash, 10% max drawdown, 8% stress budget; stress tests for market -10%, worst sector -15% and +100 bps rates. Every rule that fires is logged. |
| 7 | Explains simply | EN / Hindi explanation, with browser text-to-speech (`hi-IN` / `en-IN`). |
| 8 | Guardrails | `desk/guardrails.py` rewrites promise-style phrases; a disclosure is always on screen; paper trades only. |

### Manipulation defence (layers)
1. **Source trust tiers**: exchange / regulator filings > reputable media > unknown.
2. **Heuristic scan**: instruction-injection patterns, chat-template tokens, hidden text (zero-width and Unicode tag characters, HTML comments, CSS-hidden text, base64 blobs).
3. **LLM quarantine classifier**: no tools, document passed as delimited data, structured verdict.
4. **Hype / coordinated-campaign detection**: promotional language and near-duplicate text across sources.
5. **High-impact claims** (fraud, probes, resignations, rate moves) must come from a primary source or be **corroborated by independent trusted sources** (in the feed or via a live headline search). Otherwise they are **HELD: verify first**.
6. Analysts never see raw instructions as instructions: documents are wrapped as data, outputs are schema-checked, and no agent has tools or can place trades.

### Market Shock and live feed
The right-hand panel has three one-click drills, clearly labelled `[DRILL]` and marked simulated: a **real** shock (official RBI
rate hike), a **fake** shock (unverified fraud rumour) and a **poisoned document** (hidden prompt injection). You can also paste
**any item** (source, link, text) into the feed and press **Re-run analysis**; the *What changed* card shows the before / after
forecast.

## Data sources
- **Yahoo Finance via `yfinance`**: NSE prices (`.NS` tickers), Nifty 50 (`^NSEI`), fundamentals, news. Free, no key.
- **Google News RSS**: headlines, used as news items and for live corroboration.
- Data is cached under `data/cache/` so the demo survives network trouble. Follow each provider's terms.

## Models used
Google Gemini over the REST API: a fast model (`gemini-3.5-flash-lite` by default) for the sanitiser, analysts and debaters, and
a stronger model (`gemini-3.6-flash` by default) for the Judge and the explainer. Both are configurable through `GEMINI_FAST_MODEL`
and `GEMINI_MODEL`, with automatic fallback down the list. Responses are cached by input hash and a token / cost counter is shown in
the header.

## AI assistance disclosure
This project was written with **Claude Code (Anthropic)** as an AI coding assistant, during the hackathon.

## Run it
```bash
python -m venv .venv && .venv/Scripts/activate      # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements.txt
cp .env.example .env                                  # add GEMINI_API_KEY
python app.py                                         # http://localhost:5000
```
Tests: `pytest` (citation verifier, portfolio limits) and `python tests/run_eval.py` (red-team cases).

## Honest limitations
- The red-team set (`tests/redteam_cases.json`) was written by the author alongside the defences. It is a regression suite, not an independent benchmark.
- The 4-week forecast is hard; the base-rate shrinkage keeps it honest but means probabilities stay close to 50% unless evidence is strong.
- Sector rate sensitivities in the stress test are stated assumptions, not estimates fitted from data.
- Live corroboration relies on public RSS headlines and can miss genuine events.
- yfinance is unofficial and may rate-limit; cached data is used as a fallback.
