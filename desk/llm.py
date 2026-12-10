"""Gemini wrapper: REST + model fallback chain, JSON output, response cache, token/cost counter.

Models are declared in the README. tier="fast" is for sanitising / extraction / analysts,
tier="smart" is for the judge and the explainer.
"""

import hashlib
import json
import os
import random
import re
import sqlite3
import threading
import time

import requests
from dotenv import load_dotenv

load_dotenv()

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DB = os.path.join(ROOT, "data", "llm_cache.db")


def _chain(name, default):
    return [m.strip() for m in os.environ.get(name, default).split(",") if m.strip()]


FAST_CHAIN = _chain("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-flash-lite-latest")
SMART_CHAIN = _chain("GEMINI_MODEL", "gemini-3.6-flash,gemini-3.5-flash-lite,gemini-flash-latest")

# Estimated list prices, USD per 1M tokens (input, output). Used only for the cost counter in the UI.
PRICE = {"lite": (0.10, 0.40), "flash": (0.30, 2.50)}

USAGE = {"calls": 0, "cache_hits": 0, "in_tokens": 0, "out_tokens": 0, "usd": 0.0, "models": {}}
_lock = threading.Lock()
_gate = threading.Semaphore(int(os.environ.get("GEMINI_CONCURRENCY", "4")))
_session = requests.Session()


class LLMError(Exception):
    pass


def key():
    return os.environ.get("GEMINI_API_KEY", "").strip()


def available():
    return bool(key())


def _db():
    os.makedirs(os.path.dirname(CACHE_DB), exist_ok=True)
    c = sqlite3.connect(CACHE_DB, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS c (h TEXT PRIMARY KEY, v TEXT)")
    return c


def _cache_get(h):
    try:
        with _db() as c:
            r = c.execute("SELECT v FROM c WHERE h=?", (h,)).fetchone()
        return json.loads(r[0]) if r else None
    except Exception:
        return None


def _cache_put(h, v):
    try:
        with _db() as c:
            c.execute("INSERT OR REPLACE INTO c VALUES (?,?)", (h, json.dumps(v)))
    except Exception:
        pass


def _parse_json(text):
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I)
    try:
        return json.loads(t)
    except Exception:
        m = re.search(r"[\[{].*[\]}]", t, flags=re.S)
        if m:
            return json.loads(m.group(0))
        raise


def _count(model, meta):
    tin = int(meta.get("promptTokenCount", 0))
    tout = int(meta.get("candidatesTokenCount", 0)) + int(meta.get("thoughtsTokenCount", 0))
    p = PRICE["lite" if "lite" in model else "flash"]
    with _lock:
        USAGE["calls"] += 1
        USAGE["in_tokens"] += tin
        USAGE["out_tokens"] += tout
        USAGE["usd"] += tin / 1e6 * p[0] + tout / 1e6 * p[1]
        USAGE["models"][model] = USAGE["models"].get(model, 0) + 1


def call_json(system, prompt, tier="fast", max_tokens=2048, temperature=0.2, cache=True, timeout=None):
    """Returns parsed JSON (dict or list). Raises LLMError if every model in the chain fails."""
    chain = FAST_CHAIN if tier == "fast" else SMART_CHAIN
    h = hashlib.sha256(json.dumps([chain, system, prompt, max_tokens, temperature]).encode()).hexdigest()
    if cache:
        hit = _cache_get(h)
        if hit is not None:
            with _lock:
                USAGE["cache_hits"] += 1
            return hit
    if not available():
        raise LLMError("GEMINI_API_KEY is not set (add it to .env)")
    timeout = timeout or (25 if tier == "fast" else 60)
    gen = {
        "temperature": temperature,
        "maxOutputTokens": max_tokens,
        "responseMimeType": "application/json",
        "thinkingConfig": {"thinkingLevel": "minimal" if tier == "fast" else "low"},
    }
    last_err = "no model tried"
    transient = False
    # Two rounds over the whole chain: Gemini 503 "overloaded" spikes usually clear within a few seconds.
    for round_no in range(2):
        if round_no:
            if not transient:
                break
            time.sleep(4 + random.random() * 2)
        transient = False
        for model in chain:
            body = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": dict(gen),
            }
            for attempt in range(3):
                try:
                    with _gate:
                        r = _session.post(URL.format(model=model), params={"key": key()}, json=body, timeout=timeout)
                    if r.status_code == 400 and "thinkingConfig" in body["generationConfig"]:
                        body["generationConfig"].pop("thinkingConfig")
                        continue
                    if r.status_code in (404, 403):
                        last_err = f"{model}: {r.status_code}"
                        break
                    if r.status_code in (429, 500, 503):
                        last_err = f"{model}: {r.status_code}"
                        transient = True
                        time.sleep(1.5 * (2**attempt) + random.random())
                        continue
                    if r.status_code != 200:
                        last_err = f"{model}: {r.status_code} {r.text[:200]}"
                        break
                    data = r.json()
                    _count(model, data.get("usageMetadata", {}))
                    parts = data["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
                    out = _parse_json(text)
                    if cache:
                        _cache_put(h, out)
                    return out
                except (requests.RequestException, KeyError, IndexError, ValueError) as e:
                    last_err = f"{model}: {type(e).__name__}"
    raise LLMError(f"all Gemini models failed ({last_err})")


def usage():
    with _lock:
        return {**USAGE, "usd": round(USAGE["usd"], 4), "models": dict(USAGE["models"])}
