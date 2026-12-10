"""Quote repair gives paraphrased claims one retry, but the deterministic verifier still has the last word."""

import pytest

from desk import agents, feed, pipeline

SRC = "Eternal overtakes ITC, Bajaj Auto in market cap; nears Rs 4 lakh crore after 42% rally in 2026."


@pytest.fixture
def ctx():
    feed.add_doc("ITC.NS", "Economic Times", "medium", "news", "n", SRC, doc_id="n", status="clean")
    feed.add_doc("ITC.NS", "@x", "low", "user", "q", "Quarantined text about ITC.", doc_id="q", status="quarantined")
    c = pipeline.Run(ticker="ITC.NS", mode="full", trigger="", emit=pipeline.noop)
    from desk import verify

    c.analysts = {
        "news": {
            "summary": "",
            "claims": verify.verify_all(
                [
                    {
                        "text": "Eternal overtook ITC after a 42% rally",
                        "cite": "n#p1",
                        "quote": "Eternal overtook ITC after a 42% rally in 2026",
                    },
                    {"text": "Quarantined thing", "cite": "q#p1", "quote": "Something else entirely"},
                ]
            ),
        }
    }
    return c


def test_paraphrase_is_rejected_first(ctx):
    assert [c["verified"] for c in ctx.analysts["news"]["claims"]] == [False, False]


def test_repair_accepts_an_exact_quote(ctx, monkeypatch):
    monkeypatch.setattr(agents, "run_quote_repair", lambda items: {0: "Eternal overtakes ITC, Bajaj Auto in market cap"})
    pipeline._repair_quotes(ctx)
    fixed = ctx.analysts["news"]["claims"][0]
    assert fixed["verified"] and fixed["repaired"]


def test_repair_cannot_launder_a_made_up_quote(ctx, monkeypatch):
    monkeypatch.setattr(agents, "run_quote_repair", lambda items: {0: "Eternal acquired ITC for 4 lakh crore"})
    pipeline._repair_quotes(ctx)
    assert not ctx.analysts["news"]["claims"][0]["verified"]


def test_repair_skips_unsupported_and_non_clean_sources(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(agents, "run_quote_repair", lambda items: seen.extend(items) or {0: None})
    pipeline._repair_quotes(ctx)
    assert len(seen) == 1  # the quarantined-document claim is never sent for repair
    assert not ctx.analysts["news"]["claims"][0]["verified"]


def test_repair_failure_is_non_fatal(ctx, monkeypatch):
    def boom(items):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(agents, "run_quote_repair", boom)
    pipeline._repair_quotes(ctx)
    assert any("quote repair skipped" in e for e in ctx.errors)
