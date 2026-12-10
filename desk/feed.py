"""Document store. Every piece of text the agents may read is a Document with citable passages.

status: pending -> clean | held (unverified rumour) | quarantined (injection / manipulation)
Only status == "clean" documents ever reach an agent prompt.
"""

import hashlib
import json
import os
import re
import sqlite3
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "desk.db")
_lock = threading.Lock()

MARKET = "MARKET"  # ticker value for macro / market-wide items


def _conn():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS docs (
        id TEXT PRIMARY KEY, ticker TEXT, source TEXT, trust TEXT, kind TEXT, title TEXT, url TEXT,
        published TEXT, text TEXT, status TEXT, reasons TEXT, simulated INTEGER DEFAULT 0, added REAL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS forecasts (
        ts REAL, ticker TEXT, p REAL, direction TEXT, base_rate REAL, price REAL, horizon_days INTEGER)""")
    return c


def split_passages(text, max_chars=420):
    """Split text into sentence-group passages (p1, p2, ...)."""
    text = re.sub(r"\s+", " ", text or "").strip()
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9₹\"'(])", text)
    out, cur = [], ""
    for s in sents:
        if cur and len(cur) + len(s) + 1 > max_chars:
            out.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        out.append(cur)
    return out or [text]


def make_id(ticker, source, title, text):
    h = hashlib.sha1(f"{ticker}|{source}|{title}|{text[:200]}".encode("utf-8", "ignore")).hexdigest()[:8]
    return f"{(ticker or 'X').replace('.NS', '').lower()}-{h}"


def add_doc(ticker, source, trust, kind, title, text, url="", published="", simulated=False, doc_id=None, status="pending"):
    doc_id = doc_id or make_id(ticker, source, title, text)
    with _lock, _conn() as c:
        c.execute(
            """INSERT OR REPLACE INTO docs
            (id,ticker,source,trust,kind,title,url,published,text,status,reasons,simulated,added)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (doc_id, ticker, source, trust, kind, title, url, published, text, status, "[]", 1 if simulated else 0, time.time()),
        )
    return doc_id


def set_decision(doc_id, status, reasons, trust=None):
    """Record the sanitiser's verdict (and, if known, the resolved trust tier) for a document."""
    with _lock, _conn() as c:
        if trust is None:
            c.execute("UPDATE docs SET status=?, reasons=? WHERE id=?", (status, json.dumps(reasons), doc_id))
        else:
            c.execute("UPDATE docs SET status=?, reasons=?, trust=? WHERE id=?", (status, json.dumps(reasons), trust, doc_id))


def reset_to_pending(kind="news"):
    """Mark documents of one kind as unreviewed so the sanitiser re-checks them (used after changing the rules)."""
    with _lock, _conn() as c:
        c.execute("UPDATE docs SET status='pending', reasons='[]' WHERE kind=?", (kind,))


def _row(r):
    d = dict(r)
    d["reasons"] = json.loads(d.get("reasons") or "[]")
    d["simulated"] = bool(d.get("simulated"))
    d["passages"] = [{"id": f"{d['id']}#p{i + 1}", "text": p} for i, p in enumerate(split_passages(d["text"]))]
    return d


def get_doc(doc_id):
    with _conn() as c:
        r = c.execute("SELECT * FROM docs WHERE id=?", (doc_id,)).fetchone()
    return _row(r) if r else None


def list_docs(ticker=None, include_market=True, status=None):
    q, args = "SELECT * FROM docs WHERE 1=1", []
    if ticker:
        if include_market:
            q += " AND (ticker=? OR ticker=?)"
            args += [ticker, MARKET]
        else:
            q += " AND ticker=?"
            args.append(ticker)
    if status:
        q += " AND status=?"
        args.append(status)
    q += " ORDER BY added DESC"
    with _conn() as c:
        return [_row(r) for r in c.execute(q, args).fetchall()]


def get_passage(cite):
    """cite like 'rel-ab12cd34#p2' -> (doc, passage_text) or (None, None)."""
    if not cite or "#p" not in cite:
        return None, None
    doc_id, _, n = cite.partition("#p")
    d = get_doc(doc_id)
    if not d:
        return None, None
    try:
        i = int(n) - 1
        return d, d["passages"][i]["text"] if 0 <= i < len(d["passages"]) else None
    except ValueError:
        return d, None


def delete_simulated():
    with _lock, _conn() as c:
        c.execute("DELETE FROM docs WHERE simulated=1")


def delete_user_items():
    """Remove drill / user-added items (macro + user kinds) so a demo can start clean."""
    with _lock, _conn() as c:
        c.execute("DELETE FROM docs WHERE simulated=1 OR kind IN ('user','macro')")


def log_forecast(ticker, p, direction, base_rate, price, horizon_days=20):
    with _lock, _conn() as c:
        c.execute("INSERT INTO forecasts VALUES (?,?,?,?,?,?,?)", (time.time(), ticker, p, direction, base_rate, price, horizon_days))
