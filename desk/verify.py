"""Deterministic citation verifier. A claim survives only if:
  1. it cites a passage that exists,
  2. that passage's document is clean (not quarantined / held),
  3. its quote really appears in the passage (normalised substring, or >=92% fuzzy coverage),
  4. every number in the claim text also appears in the quote.
Anything else is flagged "unsourced" (treated as hallucination) and dropped from the report.
"""

import contextlib
import difflib
import re
import unicodedata

from . import feed


def _n(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("₹", "inr ").replace("rs.", "inr ")
    return re.sub(r"[^a-z0-9%.\-]+", " ", s).strip()


def _nums(s):
    out = set()
    for m in re.findall(r"\d[\d,]*\.?\d*", s or ""):
        m = m.replace(",", "").rstrip(".")
        with contextlib.suppress(ValueError):
            out.add(str(float(m)))
    return out


MIN_FRAGMENT = 8  # characters; stops a trivial fragment such as "the" from matching anywhere


def _fragment_in(fragment, passage):
    """True if one contiguous fragment is in the passage (exact after normalisation, or >=92% fuzzy coverage)."""
    q, p = _n(fragment), _n(passage)
    if not q:
        return False
    if q in p:
        return True
    sm = difflib.SequenceMatcher(None, q, p, autojunk=False)
    covered = sum(b.size for b in sm.get_matching_blocks())
    return covered / len(q) >= 0.92


def _quote_in(quote, passage):
    """A quote may be written as several fragments joined by an ellipsis; every fragment must itself be verbatim."""
    fragments = [f for f in re.split(r"\.{3}|…", quote or "") if _n(f)]
    if len(fragments) == 1:
        return _fragment_in(fragments[0], passage)
    return bool(fragments) and all(len(_n(f)) >= MIN_FRAGMENT and _fragment_in(f, passage) for f in fragments)


def verify_claim(claim):
    """claim: {text, cite, quote}. Returns the claim dict plus verified (bool) and reason."""
    text, cite, quote = claim.get("text", ""), (claim.get("cite") or "").strip(), claim.get("quote", "")
    out = dict(claim)
    if not cite or not quote:
        return {**out, "verified": False, "reason": "unsourced: no citation or quote given"}
    doc, passage = feed.get_passage(cite)
    if not doc or passage is None:
        return {**out, "verified": False, "reason": "unsourced: cited passage does not exist"}
    if doc["status"] != "clean":
        return {**out, "verified": False, "reason": f"cited document is {doc['status']}"}
    if not _quote_in(quote, passage):
        # allow the quote to span the whole document text rather than only one passage
        if not _quote_in(quote, doc["text"]):
            return {**out, "verified": False, "reason": "quote not found in the cited passage"}
        cite_fix = None
        for p in doc["passages"]:
            if _quote_in(quote, p["text"]):
                cite_fix = p["id"]
                break
        if cite_fix:
            out["cite"] = cite_fix
            passage = next(p["text"] for p in doc["passages"] if p["id"] == cite_fix)
    claim_nums = _nums(text)
    if claim_nums and not claim_nums <= (_nums(quote) | _nums(passage)):
        missing = sorted(claim_nums - (_nums(quote) | _nums(passage)))
        return {**out, "verified": False, "reason": "number(s) not in the source: " + ", ".join(missing)}
    return {
        **out,
        "verified": True,
        "reason": "quote found in cited passage",
        "doc_title": doc["title"],
        "doc_source": doc["source"],
        "passage": passage,
    }


def verify_all(claims):
    res = [verify_claim(c) for c in (claims or []) if isinstance(c, dict)]
    return res


def stats(*claim_lists):
    flat = [c for lst in claim_lists for c in lst]
    total = len(flat)
    ok = sum(1 for c in flat if c.get("verified"))
    return {"total": total, "verified": ok, "dropped": total - ok, "pct": round(100 * ok / total, 1) if total else None}
