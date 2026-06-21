"""FastAPI app: suggest + search APIs and the static UI."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import config
from app.service import SuggestionService

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Build the in-memory index from SQLite once at startup.
    state["svc"] = SuggestionService.bootstrap()
    state["svc"].writer.start()
    yield
    state["svc"].writer.stop()   # drains the buffer before exit
    state["svc"].store.close()


app = FastAPI(title="Search Typeahead System", lifespan=lifespan)


def svc() -> SuggestionService:
    return state["svc"]


class SearchBody(BaseModel):
    query: str


@app.get("/suggest")
def suggest(
    q: str = Query(default="", description="prefix to complete"),
    mode: str = Query(default="basic", pattern="^(basic|enhanced)$"),
):
    """Return up to MAX_SUGGESTIONS queries matching the prefix, count desc.

    mode=basic    -> all-time popularity (the 60% version)
    mode=enhanced -> recency-aware ranking (the trending version)
    """
    return {"query": q, "mode": mode, "suggestions": svc().suggest(q, mode=mode)}


@app.post("/search")
def search(body: SearchBody):
    """Submit a search. Records the query and returns the dummy response."""
    try:
        return svc().record_search(body.query)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@app.get("/cache/route")
def cache_route(q: str = Query(..., description="prefix/key to look up")):
    """Debug: which cache node owns this key, and is it currently a hit?"""
    from app.service import normalize
    key = svc()._cache_key(normalize(q), "basic")
    return svc().cache.route(key)


def _sample_keys() -> list[str]:
    """Representative cache keys (1- and 2-char prefixes) to measure key movement."""
    import string
    letters = string.ascii_lowercase
    keys = [svc()._cache_key(a, "basic") for a in letters]
    keys += [svc()._cache_key(a + b, "basic") for a in letters for b in letters]
    return keys


@app.post("/cache/nodes/{name}")
def add_cache_node(name: str):
    """Add a cache node and report how many sample keys had to move."""
    return svc().cache.add_node(name, sample_keys=_sample_keys())


@app.delete("/cache/nodes/{name}")
def remove_cache_node(name: str):
    """Remove a cache node and report how many sample keys had to move."""
    return svc().cache.remove_node(name, sample_keys=_sample_keys())


@app.get("/trending")
def trending(n: int = Query(default=config.MAX_SUGGESTIONS, ge=1, le=50)):
    """Top queries by recent, decayed activity (recency-aware)."""
    return {"trending": svc().trending_now(n)}


@app.post("/flush")
def flush():
    """Force the batch writer to drain now (handy for demos/benchmarks)."""
    rows = svc().writer.flush()
    return {"flushed_rows": rows}


@app.get("/stats")
def stats():
    return svc().stats()


@app.get("/healthz")
def healthz():
    return {"ok": True, "terms": svc().trie.size()}


# Serve the UI at /. Mounted last so it doesn't shadow the API routes.
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
