"""Shared fixtures: every test runs on a throw-away database, with no Gemini key and no live headline search,
so the suite is fast, free and deterministic (it only reads the committed price cache)."""

import pytest

import app as app_module
from desk import data, feed, llm


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(feed, "DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(llm, "key", lambda: "")
    monkeypatch.setattr(llm, "CACHE_DB", str(tmp_path / "llm_cache.db"))
    monkeypatch.setattr(data, "search_headlines", lambda query, limit=8: [])
    app_module._hits.clear()


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    return app_module.app.test_client()
