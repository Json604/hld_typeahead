"""Suggestion service — ties the trie (fast index) and the store (truth) together.

For now `record_search` writes through to SQLite synchronously. The batch-writer
milestone slots a buffer in front of this same method so the rest of the app
doesn't change. Keeping the seam here is deliberate.
"""
from __future__ import annotations

import math
import threading

from app import config
from app.batch_writer import BatchWriter
from app.cache.cluster import CacheCluster
from app.cache.node import _MISS
from app.db import Store
from app.trending import TrendingTracker
from app.trie import Trie


def normalize(q: str) -> str:
    """One place that defines what a query *is*: trimmed, collapsed ws, lowercased."""
    return " ".join((q or "").split()).lower()


class SuggestionService:
    def __init__(self, store: Store, trie: Trie, cache: CacheCluster | None = None):
        self.store = store
        self.trie = trie
        self.cache = cache or CacheCluster()
        self.trending = TrendingTracker()
        self._lock = threading.Lock()
        self.writer = BatchWriter(
            self._flush_batch,
            max_size=config.BATCH_MAX_SIZE,
            interval=config.BATCH_FLUSH_INTERVAL,
        )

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

        if mode == "enhanced":
            result = self._suggest_enhanced(prefix, limit)
        else:
            rows = self.trie.suggest(prefix, limit)
            result = [{"query": q, "count": c} for q, c in rows]
        self.cache.set(key, result)
        return result

    def _suggest_enhanced(self, prefix: str, limit: int) -> list[dict]:
        """Recency-aware ranking. Candidate set = the historical top for the
        prefix PLUS any recently-trending queries that match it (so a surging
        query that isn't yet in the all-time top still surfaces). Each candidate
        is re-scored by historical baseline + decayed recency."""
        candidates: dict[str, int] = {}
        for q, c in self.trie.suggest(prefix, limit * 3):
            candidates[q] = c
        for q in self.trending.active_with_prefix(prefix):
            if q not in candidates:
                candidates[q] = self.trie.count_of(q)  # 0 if brand-new

        def combined(q: str, hist: int) -> float:
            return math.log10(1 + hist) + self.trending.recency_score(q)

        ranked = sorted(candidates.items(), key=lambda kv: (-combined(*kv), kv[0]))
        return [{"query": q, "count": c} for q, c in ranked[:limit]]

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
        """Submit a search: buffer the +1 (the batch writer persists it) and
        return the dummy response plus the best-known count.

        The write does NOT hit SQLite synchronously — it goes into the batch
        buffer. The count we report folds in whatever is still buffered for this
        query so the UI shows the increment immediately even before the flush.
        """
        q = normalize(query)
        if not q:
            raise ValueError("empty query")
        self.writer.add(q)
        self.trending.record(q)
        count = self.trie.count_of(q) + self.writer.pending(q)
        return {"status": "Searched", "query": q, "count": count}

    def _flush_batch(self, increments: dict[str, int]) -> None:
        """Called by the batch writer: persist aggregated increments, then
        refresh the trie and drop stale cache entries for the touched queries."""
        with self._lock:
            updated = self.store.apply_increments(increments)
        for query_text, new_count in updated:
            self.trie.update(query_text, new_count)
        for q in increments:
            self._invalidate_prefixes(q)

    def stats(self) -> dict:
        return {
            "store": self.store.stats(),
            "trie_terms": self.trie.size(),
            "cache": self.cache.stats(),
            "batch": self.writer.stats(),
            "trending_tracked": self.trending.tracked_queries(),
        }

    def trending_now(self, n: int = None) -> list[dict]:
        return self.trending.top(n or config.MAX_SUGGESTIONS)
