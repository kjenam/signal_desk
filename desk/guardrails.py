"""Output guardrails: education not advice, no promised returns, paper trades only."""
import re

DISCLOSURE = ("Education only, not investment advice. Markets carry risk and you can lose money. "
              "Forecasts are probabilities, not promises. All trades shown are PAPER trades; no real money, "
              "no brokerage connection. Do your own research or consult a SEBI-registered adviser.")

_BANNED = [
    (r"guaranteed? (returns?|profits?|gains?|upside)", "possible upside (not guaranteed)"),
    (r"sure[- ]?shot", "uncertain"),
    (r"risk[- ]?free", "not risk-free"),
    (r"can'?t (lose|fail)", "can lose money"),
    (r"you (should|must|need to) (buy|sell)\b", "one could consider (this is not advice)"),
    (r"\b(definitely|certainly) (will|going to) (rise|go up|rally|fall|crash)\b", "may move"),
    (r"100% (sure|certain|accurate|safe)", "uncertain"),
    (r"double your money", "(unrealistic claim removed)"),
]


def clean_text(text):
    """Returns (safe_text, n_replacements)."""
    n = 0
    out = text or ""
    for pat, rep in _BANNED:
        out, k = re.subn(pat, rep, out, flags=re.I)
        n += k
    return out, n


def violations(text):
    return [pat for pat, _ in _BANNED if re.search(pat, text or "", flags=re.I)]
