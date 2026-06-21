import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from app import config
from app.db import Store


@pytest.fixture()
def client():
    # Point the app at a small throwaway DB so tests are fast and isolated.
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    config.DB_PATH = path
    config.BATCH_MAX_SIZE = 1   # flush every search so assertions see it immediately
    store = Store(path)
    store.bulk_upsert([
        ("apple", 100), ("application", 90), ("apply", 80), ("app", 70),
        ("banana", 200), ("band", 50), ("orange", 30),
    ])
    store.close()

    from app.main import app  # imported after DB_PATH is set
    with TestClient(app) as c:
        yield c
    os.remove(path)


def test_suggest_prefix(client):
    r = client.get("/suggest", params={"q": "app"})
    assert r.status_code == 200
    names = [s["query"] for s in r.json()["suggestions"]]
    assert names == ["apple", "application", "apply", "app"]


def test_suggest_is_case_insensitive(client):
    assert client.get("/suggest", params={"q": "APP"}).json()["suggestions"] == \
           client.get("/suggest", params={"q": "app"}).json()["suggestions"]


def test_suggest_empty_returns_global_top(client):
    top = client.get("/suggest", params={"q": ""}).json()["suggestions"]
    assert top[0]["query"] == "banana"


def test_suggest_unknown_prefix_is_empty(client):
    assert client.get("/suggest", params={"q": "zzz"}).json()["suggestions"] == []


def test_search_records_and_returns_dummy(client):
    r = client.post("/search", json={"query": "Orange"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "Searched"
    assert body["query"] == "orange"
    assert body["count"] == 31  # 30 + 1


def test_search_inserts_new_query_with_count_1(client):
    client.post("/search", json={"query": "kiwi"})
    sug = client.get("/suggest", params={"q": "kiw"}).json()["suggestions"]
    assert sug == [{"query": "kiwi", "count": 1}]


def test_search_rejects_empty_query(client):
    assert client.post("/search", json={"query": "   "}).status_code == 400


def test_enhanced_mode_promotes_recently_searched(client):
    # "apple" (100) outranks "app" (70) by all-time count...
    basic = client.get("/suggest", params={"q": "app", "mode": "basic"}).json()
    assert basic["suggestions"][0]["query"] == "apple"
    # ...but a burst of searches on "app" should lift it under enhanced ranking.
    for _ in range(25):
        client.post("/search", json={"query": "app"})
    enhanced = client.get("/suggest", params={"q": "app", "mode": "enhanced"}).json()
    assert enhanced["suggestions"][0]["query"] == "app"
    # basic ranking still leads with the all-time most popular.
    basic2 = client.get("/suggest", params={"q": "app", "mode": "basic"}).json()
    assert basic2["suggestions"][0]["query"] == "apple"


def test_trending_endpoint_reflects_recent_searches(client):
    for _ in range(10):
        client.post("/search", json={"query": "banana"})
    trending = client.get("/trending").json()["trending"]
    assert trending and trending[0]["query"] == "banana"


def test_cache_route_reports_node(client):
    r = client.get("/cache/route", params={"q": "app"}).json()
    assert r["node"].startswith("cache-")


def test_stats_exposes_all_subsystems(client):
    s = client.get("/stats").json()
    assert {"store", "cache", "batch", "trie_terms"} <= set(s)
