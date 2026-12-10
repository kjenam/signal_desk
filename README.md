# Signal Desk: an AI research desk that is right, sourced and hard to fool

> **Education only, not investment advice.** Paper trades only. No real money, no brokerage connection.
> Forecasts are probabilities, not promises.

## Chosen vertical

**PromptWaves (jsmyn.labs) problem statement: "Signal in the noise".** First-time Indian investors decide from tips, social media
and headlines, while most AI "research" hallucinates, gives no sources, is confidently wrong, and is easy to fool with planted
rumours or hidden instructions. Signal Desk is an autonomous multi-agent research desk for NSE stocks that fixes exactly those four
failure modes, then explains its answer in plain English or Hindi.

## Approach and logic

The central idea: **treat everything an agent reads as untrusted, citable evidence, and accept a claim only if code can verify it.**
Judgement is left to the models; trust is decided by deterministic code.

| Failure mode | Defence |
|---|---|
| It hallucinates | Every claim must cite a passage id and quote it verbatim. `desk/verify.py` checks the passage exists, its document is clean, the quote is really in it, and every number in the claim appears in the source. Failures are dropped and shown struck through. Paraphrased quotes get one repair retry; the verifier re-checks the result. |
| No sources | Each claim is a clickable citation that opens the exact passage, its source and its trust tier. |
| Confidently wrong | The LLM's probability is **shrunk 50% toward a measured base rate** (2 years of rolling 20-day stock-vs-Nifty windows), clamped to 25-75%, and logged. |
| Easy to fool | Layered defence in `desk/sanitize.py` (below). Quarantined or held items stay visible in a Security Log but never reach an agent. |

### How a run works

1. **Ingest.** Prices, fundamentals and news from yfinance and Google News RSS become *documents* with citable passages. Momentum
   numbers (returns, RSI, volatility, beta) are computed in code, never by the LLM.
2. **Sanitize.** Every document is classified (see Manipulation defence).
3. **Analysts** (fundamental, price/momentum, news) extract claims with citations, in parallel.
4. **Debate.** Bull and Bear argue in parallel, then a Skeptic challenges both.
5. **Judge** forms the thesis and a base-case probability, plus **live-event adjustments** (below).
6. **Forecast** = shrunk probability + verified event adjustment, e.g. "49% to beat the Nifty 50 over 4 weeks".
7. **Explain** in plain English or Hindi, with browser text-to-speech.
8. **Portfolio.** Pure code turns forecasts into a risk-limited paper portfolio.

### Manipulation defence (layers)
1. **Source trust tiers**: exchange / regulator filings > reputable media > unknown.
2. **Heuristic scan**: instruction-injection patterns, chat-template tokens, hidden text (zero-width and Unicode tag characters,
   HTML comments, CSS-hidden text, base64 blobs).
3. **LLM quarantine classifier**: no tools, document passed as delimited data, structured verdict.
4. **Hype and coordinated campaigns**: promotional language and near-duplicate text across low-trust sources.
5. **High-impact claims** (fraud, probes, resignations, rate moves) must come from a primary source or be **corroborated by
   independent trusted sources** (in the feed or via a live headline search); otherwise they are **held: verify first**.
6. Agents have no tools and cannot place trades; outputs are schema-checked.

### Market Shock and live feed
Three one-click drills (clearly labelled `[DRILL]`): a **real** shock (official RBI rate hike), a **fake** shock (unverified fraud
rumour) and a **poisoned document** (hidden prompt injection). You can also paste **any item** into the feed (source, link, text)
and re-run; the *What changed* card shows before and after.

How a live item moves the forecast: the Judge may propose a bounded adjustment (at most +/-6 pp per event, +/-8 pp total) for each
live-feed item. It counts **only if its citation verifies and points at a live-feed document**, so a quarantined, held or
unverified item can never move a forecast. For rate news the Judge is given a code-computed anchor from a sector rate-sensitivity
table (a stated assumption), converted to probability points with the stock's own volatility.

### Risk-managed paper portfolio (`desk/portfolio.py`, no LLM)
Limits: 10% per position, 30% per sector, 10% cash, 10% maximum historical drawdown, 8% stress budget. Stress tests: market -10%,
worst sector -15%, rates +100 bps. Long-only. Every rule that fires is logged, and positions are scaled down mechanically until all
limits hold.

## Assumptions
- Target is **relative** performance: probability a stock beats the Nifty 50 over the next 20 trading days.
- The historical base rate is a reasonable prior; the 50% shrinkage weight is a judgement call, not a fitted value.
- Sector rate sensitivities (e.g. financials -4%, real estate -8% per +100 bps) are stated assumptions, not estimates fitted from data.
- Beta is measured against the Nifty 50 over two years.
- Source trust tiers use publisher names and domains; unknown publishers default to low trust.
- A watchlist of 10 large NSE stocks across sectors is enough to demonstrate portfolio construction.
- Paper capital is INR 10,00,000 and prices are end-of-day.

## Security
- **Prompt-injection defence** as above, with a 15-case red-team suite (`python tests/run_eval.py`).
- **Web hardening**: Content-Security-Policy (no inline scripts), `X-Content-Type-Options`, `X-Frame-Options: DENY`, no-referrer;
  request bodies capped at 64 KB; strict input validation (ticker allow-list, URL scheme check, length limits).
- **Cost and abuse control**: per-client rate limit on every endpoint that spends LLM tokens; LLM responses cached by input hash.
- **Secrets**: the API key is read from the environment (`.env` is git-ignored); nothing sensitive is logged or sent to the browser.
- All dynamic text is escaped before it is rendered.

## Accessibility
Semantic landmarks and headings, skip link, every control labelled, full keyboard operation (watchlist rows are real buttons),
visible focus rings, a screen-reader announcer for pipeline progress and results, `aria-current` on the active step, a modal source
viewer that traps focus and closes with Escape, `aria-pressed` toggles, `lang="hi"` on Hindi text, text contrast of at least 4.5:1,
no meaning carried by colour alone, 24 px minimum touch targets, and `prefers-reduced-motion` and forced-colors support.

## Testing and code quality
- `pytest`: 60+ tests covering the citation verifier, sanitizer, forecast blending, guardrails, event-adjustment safety, quote
  repair, portfolio limits (including random forecasts) and the HTTP layer. The suite needs no network and no API key.
- `ruff check` and `ruff format` are clean; CI (`.github/workflows/ci.yml`) runs lint and tests on every push.
- Small single-purpose modules: `data` (market data), `feed` (document store), `sanitize`, `verify`, `agents` (prompts),
  `pipeline` (stage functions around a shared `Run` context), `forecast`, `portfolio`, `guardrails`.

## Data sources
- **Yahoo Finance via `yfinance`**: NSE prices (`.NS` tickers), Nifty 50 (`^NSEI`), fundamentals, news. Free, no key.
- **Google News RSS**: headlines, used as news items and for live corroboration.
- Cached under `data/cache/` so the demo survives network trouble. Follow each provider's terms.

## Models used
Google Gemini over the REST API: a fast model (`gemini-3.5-flash-lite` by default) for the sanitiser, analysts, debaters and
explainer, and a stronger model (`gemini-3.6-flash` by default) for the Judge. Configurable with `GEMINI_FAST_MODEL` and
`GEMINI_MODEL`, with automatic fallback down each list. A token and cost counter is shown in the header.

## AI assistance disclosure
This project was written with **Claude Code (Anthropic)** as an AI coding assistant, during the hackathon.

## Run it
```bash
python -m venv .venv && .venv/Scripts/activate      # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements-dev.txt
cp .env.example .env                                  # add GEMINI_API_KEY
python app.py                                         # http://localhost:5000
pytest && ruff check .
```
Deploy: `render.yaml` is a ready Render blueprint (set `GEMINI_API_KEY` in the dashboard).

## Honest limitations
- The red-team set was written by the author alongside the defences; it is a regression suite, not an independent benchmark.
- Citation accuracy varies by run and stock (84-100% in our runs after the repair pass); the verifier is deliberately strict.
- A 4-week forecast is hard. Shrinkage keeps it honest but probabilities stay near 50% unless evidence is strong.
- Live corroboration relies on public RSS headlines and can miss genuine events.
- yfinance is unofficial and may rate-limit; cached data is the fallback.
- Accessibility was checked with static checks and contrast calculations, not with a screen reader on every flow.
