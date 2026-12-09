import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from desk import data, portfolio

L = portfolio.LIMITS


def _check(p):
    assert p["cash_pct"] >= L["min_cash"] * 100 - 0.01
    assert all(h["weight"] <= L["max_position"] * 100 + 0.01 for h in p["holdings"])
    assert all(v <= L["max_sector"] * 100 + 0.05 for v in p["sector_weights"].values())
    assert p["max_drawdown_pct"] <= L["max_drawdown"] * 100 + 0.1
    assert all(s["pass"] for s in p["stress"].values())


def test_limits_hold_for_bullish_everything():
    f = {t: {"p": 0.75, "direction": "outperform"} for t in data.UNIVERSE}
    p = portfolio.build(f)
    _check(p)
    assert p["rule_log"], "limits should have been triggered and logged"


def test_limits_hold_for_random_forecasts():
    rnd = random.Random(7)
    for _ in range(4):
        f = {t: {"p": rnd.uniform(0.25, 0.75), "direction": "x"} for t in data.UNIVERSE}
        _check(portfolio.build(f))


def test_bearish_means_no_positions():
    f = {t: {"p": 0.35, "direction": "underperform"} for t in list(data.UNIVERSE)[:4]}
    p = portfolio.build(f)
    assert p["invested_pct"] == 0 and p["cash_pct"] == 100
