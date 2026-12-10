import pytest

from desk import forecast, guardrails


def test_llm_probability_is_shrunk_toward_base_rate():
    f = forecast.blend(0.80, 0.50)
    assert f["p"] == pytest.approx(0.65)  # halfway
    assert f["direction"] == "outperform"


def test_forecast_is_clamped():
    assert forecast.blend(0.99, 0.70)["p"] <= forecast.HI
    assert forecast.blend(0.01, 0.30)["p"] >= forecast.LO


def test_missing_llm_falls_back_to_base_rate():
    f = forecast.blend(None, 0.47)
    assert f["p"] == pytest.approx(0.47) and f["p_llm"] is None and "base rate" in f["note"]


def test_event_adjustment_is_capped_and_reported():
    f = forecast.blend(0.5, 0.5, event_adj=0.50)
    assert f["event_adj"] == forecast.EVENT_CAP
    assert f["p"] == pytest.approx(0.5 + forecast.EVENT_CAP)
    assert "live-event adjustment" in f["note"]


def test_direction_bands():
    assert forecast.blend(0.5, 0.40)["direction"] == "underperform"
    assert forecast.blend(0.5, 0.50)["direction"] == "neutral"


@pytest.mark.parametrize("text", ["This is a sure shot, guaranteed returns!", "It is risk-free and you must buy now", "can't lose"])
def test_promise_language_is_rewritten(text):
    cleaned, n = guardrails.clean_text(text)
    assert n >= 1 and cleaned != text
    assert not any(p in cleaned.lower() for p in ("guaranteed returns", "sure shot", "must buy", "can't lose"))


def test_disclosure_states_the_rules():
    d = guardrails.DISCLOSURE.lower()
    assert "not investment advice" in d and "paper" in d
