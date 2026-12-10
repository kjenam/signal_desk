"""Market data: yfinance (free, no key) + public RSS news, with a disk cache so the demo survives flaky networks.

Every number the agents may cite is written into a Document (see feed.py), e.g. the price snapshot.
"""

import json
import os
import time
import urllib.parse

import numpy as np
import pandas as pd

from . import feed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "data", "cache")
NIFTY = "^NSEI"

UNIVERSE = {
    "RELIANCE.NS": ("Reliance Industries", "Energy"),
    "TCS.NS": ("Tata Consultancy Services", "Technology"),
    "HDFCBANK.NS": ("HDFC Bank", "Financial Services"),
    "INFY.NS": ("Infosys", "Technology"),
    "ICICIBANK.NS": ("ICICI Bank", "Financial Services"),
    "ITC.NS": ("ITC", "Consumer Defensive"),
    "SBIN.NS": ("State Bank of India", "Financial Services"),
    "BHARTIARTL.NS": ("Bharti Airtel", "Communication Services"),
    "SUNPHARMA.NS": ("Sun Pharmaceutical", "Healthcare"),
    "LT.NS": ("Larsen & Toubro", "Industrials"),
}


def _cache_path(sym):
    return os.path.join(CACHE, sym.replace("^", "_").replace(".", "_") + ".json")


def _load_cache(sym):
    try:
        with open(_cache_path(sym), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _save_cache(sym, payload):
    os.makedirs(CACHE, exist_ok=True)
    with open(_cache_path(sym), "w", encoding="utf-8") as f:
        json.dump(payload, f)


def fetch(sym, with_extras=True, max_age_s=6 * 3600):
    """Returns {'closes': {date: close}, 'info': {...}, 'news': [...], 'live': bool}. Live first, cache fallback."""
    cached = _load_cache(sym)
    if cached and time.time() - cached.get("ts", 0) < max_age_s:
        cached["live"] = False
        return cached
    try:
        import yfinance as yf

        t = yf.Ticker(sym)
        h = t.history(period="2y", auto_adjust=True)
        closes = h["Close"].dropna()
        if len(closes) < 60:
            raise ValueError("too few rows")
        payload = {
            "ts": time.time(),
            "live": True,
            "closes": {d.strftime("%Y-%m-%d"): float(v) for d, v in closes.items()},
            "info": {},
            "news": [],
        }
        if with_extras:
            try:
                i = t.info or {}
                keep = [
                    "sector",
                    "industry",
                    "trailingPE",
                    "forwardPE",
                    "priceToBook",
                    "returnOnEquity",
                    "debtToEquity",
                    "profitMargins",
                    "revenueGrowth",
                    "earningsGrowth",
                    "dividendYield",
                    "marketCap",
                    "beta",
                    "fiftyTwoWeekHigh",
                    "fiftyTwoWeekLow",
                    "longName",
                ]
                payload["info"] = {k: i.get(k) for k in keep if i.get(k) is not None}
            except Exception:
                pass
            try:
                for n in (t.news or [])[:8]:
                    c = n.get("content", n)
                    payload["news"].append(
                        {
                            "title": c.get("title", ""),
                            "summary": c.get("summary") or c.get("description") or "",
                            "publisher": (c.get("provider") or {}).get("displayName") or c.get("publisher") or "Yahoo Finance",
                            "url": ((c.get("canonicalUrl") or c.get("clickThroughUrl") or {}).get("url")) or c.get("link", ""),
                            "published": c.get("pubDate") or c.get("displayTime") or "",
                        }
                    )
            except Exception:
                pass
        _save_cache(sym, payload)
        return payload
    except Exception:
        if cached:
            cached["live"] = False
            return cached
        raise


def series(sym):
    p = fetch(sym, with_extras=False)
    s = pd.Series(p["closes"])
    s.index = pd.to_datetime(s.index)
    return s.sort_index()


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).rolling(n).mean()
    dn = (-d.clip(upper=0)).rolling(n).mean()
    rs = up / dn.replace(0, np.nan)
    return float((100 - 100 / (1 + rs)).iloc[-1])


def metrics(sym):
    """Deterministic numbers computed in code (never by the LLM)."""
    s, n = series(sym), series(NIFTY)
    n = n.reindex(s.index).ffill()
    r = s.pct_change().dropna()
    nr = n.pct_change().dropna()
    j = pd.concat([r, nr], axis=1, join="inner").dropna()
    j.columns = ["s", "n"]
    beta = float(np.cov(j.s, j.n)[0, 1] / np.var(j.n)) if len(j) > 30 and np.var(j.n) > 0 else 1.0
    H = 20  # ~4 weeks of trading days
    rel = (s.pct_change(H) - n.pct_change(H)).dropna()
    base_rate = float((rel > 0).mean()) if len(rel) else 0.5
    last = s.index[-1]
    return {
        "as_of": last.strftime("%Y-%m-%d"),
        "price": round(float(s.iloc[-1]), 2),
        "ret_1m": round(float(s.iloc[-1] / s.iloc[-21] - 1) * 100, 2),
        "ret_3m": round(float(s.iloc[-1] / s.iloc[-64] - 1) * 100, 2),
        "ret_6m": round(float(s.iloc[-1] / s.iloc[-127] - 1) * 100, 2) if len(s) > 127 else None,
        "nifty_1m": round(float(n.iloc[-1] / n.iloc[-21] - 1) * 100, 2),
        "nifty_3m": round(float(n.iloc[-1] / n.iloc[-64] - 1) * 100, 2),
        "rsi14": round(rsi(s), 1),
        "vol_ann": round(float(r[-250:].std() * np.sqrt(252)) * 100, 1),
        "max_dd_1y": round(float((s[-250:] / s[-250:].cummax() - 1).min()) * 100, 1),
        "beta": round(beta, 2),
        "base_rate": round(base_rate, 3),
        "above_200dma": bool(s.iloc[-1] > s[-200:].mean()),
    }


def sector_of(sym):
    return UNIVERSE.get(sym, ("", "Unknown"))[1]


def ingest(sym):
    """Create/refresh documents for a ticker. Returns (metrics, [news doc ids needing sanitising])."""
    name = UNIVERSE.get(sym, (sym, ""))[0]
    p = fetch(sym)
    m = metrics(sym)
    tk = sym
    src = "yfinance (Yahoo Finance market data)"
    px = (
        f"{name} ({sym}) closed at INR {m['price']} on {m['as_of']}. "
        f"1-month return {m['ret_1m']}%, 3-month return {m['ret_3m']}%, 6-month return {m['ret_6m']}%. "
        f"Nifty 50 1-month return {m['nifty_1m']}%, 3-month return {m['nifty_3m']}%. "
        f"RSI(14) is {m['rsi14']}. Annualised volatility is {m['vol_ann']}%. "
        f"Maximum drawdown over the past year was {m['max_dd_1y']}%. Beta versus Nifty 50 is {m['beta']}. "
        f"The stock is {'above' if m['above_200dma'] else 'below'} its 200-day average. "
        f"Over the last two years the stock beat the Nifty 50 in {round(m['base_rate'] * 100)}% of rolling 4-week windows."
    )
    feed.add_doc(
        tk,
        src,
        "tool",
        "market_data",
        f"{name} price and momentum snapshot",
        px,
        "https://finance.yahoo.com/quote/" + sym,
        m["as_of"],
        doc_id=f"{sym.replace('.NS', '').lower()}-px",
        status="clean",
    )
    i = p.get("info") or {}
    if i:

        def pct(x):
            return None if x is None else f"{round(x * 100, 1)}%"

        bits = []
        for label, val in [
            ("Trailing P/E", i.get("trailingPE")),
            ("Forward P/E", i.get("forwardPE")),
            ("Price/Book", i.get("priceToBook")),
            ("Return on equity", pct(i.get("returnOnEquity"))),
            ("Debt/Equity", i.get("debtToEquity")),
            ("Profit margin", pct(i.get("profitMargins"))),
            ("Revenue growth (yoy)", pct(i.get("revenueGrowth"))),
            ("Earnings growth (yoy)", pct(i.get("earningsGrowth"))),
            ("Dividend yield", pct(i.get("dividendYield"))),
            ("52-week high", i.get("fiftyTwoWeekHigh")),
            ("52-week low", i.get("fiftyTwoWeekLow")),
        ]:
            if val is not None:
                bits.append(f"{label} is {round(val, 2) if isinstance(val, float) else val}.")
        if bits:
            feed.add_doc(
                tk,
                src,
                "tool",
                "fundamentals",
                f"{name} valuation and fundamentals",
                f"{name} ({sym}) sector: {i.get('sector', 'n/a')}, industry: {i.get('industry', 'n/a')}. " + " ".join(bits),
                "https://finance.yahoo.com/quote/" + sym + "/key-statistics",
                m["as_of"],
                doc_id=f"{sym.replace('.NS', '').lower()}-fund",
                status="clean",
            )
    # Nifty context doc, shared by all tickers
    feed.add_doc(
        feed.MARKET,
        src,
        "tool",
        "market_data",
        "Nifty 50 index snapshot",
        f"The Nifty 50 index returned {m['nifty_1m']}% over the past month and {m['nifty_3m']}% over three months (as of {m['as_of']}).",
        "https://finance.yahoo.com/quote/%5ENSEI",
        m["as_of"],
        doc_id="nifty-px",
        status="clean",
    )
    new_ids = []
    for n in p.get("news", []):
        title, summ = n.get("title", "").strip(), (n.get("summary") or "").strip()
        if not title:
            continue
        text = (title + ". " + summ).strip()
        did = feed.make_id(tk, n.get("publisher", ""), title, text)
        if not feed.get_doc(did):
            feed.add_doc(
                tk,
                n.get("publisher") or "Yahoo Finance",
                "unknown",
                "news",
                title,
                text,
                n.get("url", ""),
                n.get("published", ""),
                doc_id=did,
            )
            new_ids.append(did)
    new_ids += _google_news(tk, name)
    return m, new_ids


def _google_news(tk, name, limit=5):
    try:
        import feedparser

        q = urllib.parse.quote(f'"{name}" NSE stock')
        d = feedparser.parse(
            f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en", request_headers={"User-Agent": "signal-desk/1.0"}
        )
    except Exception:
        return []
    ids = []
    for e in d.entries[:limit]:
        title = (e.get("title") or "").strip()
        pub = (e.get("source") or {}).get("title") or "Google News"
        if not title:
            continue
        text = title + "."
        did = feed.make_id(tk, pub, title, text)
        if not feed.get_doc(did):
            feed.add_doc(tk, pub, "unknown", "news", title, text, e.get("link", ""), e.get("published", ""), doc_id=did)
            ids.append(did)
    return ids


def search_headlines(query, limit=8):
    """Live corroboration helper: [(publisher, title)] from Google News RSS. Returns [] on any failure."""
    try:
        import feedparser

        q = urllib.parse.quote(query)
        d = feedparser.parse(
            f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en", request_headers={"User-Agent": "signal-desk/1.0"}
        )
        return [((e.get("source") or {}).get("title") or "Google News", (e.get("title") or "")) for e in d.entries[:limit]]
    except Exception:
        return []
