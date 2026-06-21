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
    yield
    state["svc"].store.close()


app = FastAPI(title="Search Typeahead System", lifespan=lifespan)


def svc() -> SuggestionService:
    return state["svc"]


class SearchBody(BaseModel):
    query: str


@app.get("/suggest")
def suggest(q: str = Query(default="", description="prefix to complete")):
    """Return up to MAX_SUGGESTIONS queries matching the prefix, count desc."""
    return {"query": q, "suggestions": svc().suggest(q)}


@app.post("/search")
def search(body: SearchBody):
    """Submit a search. Records the query and returns the dummy response."""
    try:
        return svc().record_search(body.query)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@app.get("/stats")
def stats():
    return svc().stats()


@app.get("/healthz")
def healthz():
    return {"ok": True, "terms": svc().trie.size()}


# Serve the UI at /. Mounted last so it doesn't shadow the API routes.
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
