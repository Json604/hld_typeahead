"""Suggestion service — ties the trie (fast index) and the store (truth) together.

For now `record_search` writes through to SQLite synchronously. The batch-writer
milestone slots a buffer in front of this same method so the rest of the app
doesn't change. Keeping the seam here is deliberate.
"""
from __future__ import annotations

import threading

from app import config
from app.cache.cluster import CacheCluster
from app.cache.node import _MISS
from app.db import Store
from app.trie import Trie


def normalize(q: str) -> str:
    """One place that defines what a query *is*: trimmed, collapsed ws, lowercased."""
    return " ".join((q or "").split()).lower()


class SuggestionService:
    def __init__(self, store: Store, trie: Trie, cache: CacheCluster | None = None):
        self.store = store
        self.trie = trie
        self.cache = cache or CacheCluster()
        self._lock = threading.Lock()

    @classmethod
    def bootstrap(cls) -> "SuggestionService":
        store = Store()
        trie = Trie(config.MAX_SUGGESTIONS)
        trie.load(store.iter_all())
        return cls(store, trie, CacheCluster())

    @staticmethod
    def _cache_key(prefix: str, mode: str) -> str:
        return f"s:{mode}:{prefix}"

    def suggest(self, prefix: str, limit: int = None, mode: str = "basic") -> list[dict]:
        """Serve suggestions. Cache the rendered result per prefix so repeated
        prefixes (the common case while typing) skip the trie walk entirely."""
        limit = limit or config.MAX_SUGGESTIONS
        prefix = normalize(prefix)
        key = self._cache_key(prefix, mode)

        cached = self.cache.get(key)
        if cached is not _MISS:
            return cached[:limit]

        rows = self.trie.suggest(prefix, limit)
        result = [{"query": q, "count": c} for q, c in rows]
        self.cache.set(key, result)
        return result

    def _invalidate_prefixes(self, query: str) -> None:
        """A search for `query` changes suggestions for every prefix of it.
        Drop exactly those cache entries (both ranking modes) instead of waiting
        for TTL, so a freshly searched query shows up immediately."""
        for i in range(1, len(query) + 1):
            p = query[:i]
            self.cache.invalidate(self._cache_key(p, "basic"))
            self.cache.invalidate(self._cache_key(p, "enhanced"))
        # the empty-prefix (global top) view can change too
        self.cache.invalidate(self._cache_key("", "basic"))
        self.cache.invalidate(self._cache_key("", "enhanced"))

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
        self._invalidate_prefixes(q)
        new_count = self.trie.count_of(q)
        return {"status": "Searched", "query": q, "count": new_count}

    def stats(self) -> dict:
        return {
            "store": self.store.stats(),
            "trie_terms": self.trie.size(),
            "cache": self.cache.stats(),
        }
