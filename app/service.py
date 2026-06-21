"""Suggestion service — ties the trie (fast index) and the store (truth) together.

For now `record_search` writes through to SQLite synchronously. The batch-writer
milestone slots a buffer in front of this same method so the rest of the app
doesn't change. Keeping the seam here is deliberate.
"""
from __future__ import annotations

import threading

from app import config
from app.db import Store
from app.trie import Trie


def normalize(q: str) -> str:
    """One place that defines what a query *is*: trimmed, collapsed ws, lowercased."""
    return " ".join((q or "").split()).lower()


class SuggestionService:
    def __init__(self, store: Store, trie: Trie):
        self.store = store
        self.trie = trie
        self._lock = threading.Lock()

    @classmethod
    def bootstrap(cls) -> "SuggestionService":
        store = Store()
        trie = Trie(config.MAX_SUGGESTIONS)
        trie.load(store.iter_all())
        return cls(store, trie)

    def suggest(self, prefix: str, limit: int = None) -> list[dict]:
        limit = limit or config.MAX_SUGGESTIONS
        rows = self.trie.suggest(normalize(prefix), limit)
        return [{"query": q, "count": c} for q, c in rows]

    def record_search(self, query: str) -> dict:
        """Submit a search: persist the +1 and refresh the index.

        Returns the dummy response the assignment asks for plus the new count.
        If the query is new it is inserted with a starting count of 1.
        """
        q = normalize(query)
        if not q:
            raise ValueError("empty query")
        with self._lock:
            updated = self.store.apply_increments({q: 1})
        for query_text, new_count in updated:
            self.trie.update(query_text, new_count)
        new_count = self.trie.count_of(q)
        return {"status": "Searched", "query": q, "count": new_count}

    def stats(self) -> dict:
        return {"store": self.store.stats(), "trie_terms": self.trie.size()}
