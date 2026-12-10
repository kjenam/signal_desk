"""A live-feed event may move the forecast only if its citation verifies AND it points at a live-feed document."""

import pytest

from desk import feed, pipeline

RBI = "The Monetary Policy Committee voted to raise the policy repo rate by 25 basis points to 6.75 percent."


@pytest.fixture(autouse=True)
def docs():
    feed.add_doc(feed.MARKET, "Reserve Bank of India", "high", "macro", "RBI", RBI, doc_id="rbi", status="clean")
    feed.add_doc(
        "INFY.NS", "yfinance", "tool", "market_data", "px", "Infosys closed at INR 1500 on 2026-12-08.", doc_id="px", status="clean"
    )
    feed.add_doc("INFY.NS", "@x", "low", "user", "rumour", "Infosys fraud claimed by an unknown handle.", doc_id="held", status="held")


def ev(cite, quote, pp=3):
    return {
        "event": "rate hike",
        "effect_on_this_stock": "negative",
        "pp_adjustment": pp,
        "why": "funding costs",
        "cite": cite,
        "quote": quote,
    }


def test_verified_live_event_is_applied():
    events, adj = pipeline.event_adjustment([ev("rbi#p1", "raise the policy repo rate by 25 basis points", -3)])
    assert events[0]["applied"] and adj == pytest.approx(-0.03)


def test_fabricated_quote_is_not_applied():
    events, adj = pipeline.event_adjustment([ev("rbi#p1", "the RBI cut rates by 100 basis points", 5)])
    assert not events[0]["applied"] and adj == 0


def test_non_live_document_cannot_move_the_forecast():
    events, adj = pipeline.event_adjustment([ev("px#p1", "Infosys closed at INR 1500", 5)])
    assert not events[0]["applied"] and events[0]["reason"] == "not a live-feed item" and adj == 0


def test_held_item_cannot_move_the_forecast():
    events, adj = pipeline.event_adjustment([ev("held#p1", "Infosys fraud claimed by an unknown handle", -6)])
    assert not events[0]["applied"] and adj == 0


def test_single_event_is_capped():
    events, adj = pipeline.event_adjustment([ev("rbi#p1", "raise the policy repo rate by 25 basis points", 50)])
    assert events[0]["pp"] == pipeline.EVENT_PP_CAP and adj == pytest.approx(pipeline.EVENT_PP_CAP / 100)


def test_garbage_events_are_ignored():
    assert pipeline.event_adjustment(["nope", None, 3]) == ([], 0.0)
