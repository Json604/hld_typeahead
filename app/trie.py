"""Prefix trie with cached top-K completions.

This is the in-memory index that makes suggestions fast. Each trie node caches
the top-K (highest count) queries that live in its subtree, so answering
`/suggest?q=<prefix>` is just: walk the prefix (O(len(prefix))) and read the
node's cached list. No scanning, no sorting at request time.

Design notes / trade-offs:
- Counts only ever go *up* (a search increments). That lets `update()` keep the
  cached lists exact by simply re-offering the query along its path: a rising
  query can only enter or climb a top-K list, never silently fall out except by
  being displaced, which the offer handles. So we never need a full rebuild.
- Cached lists are swapped copy-on-write. A reader grabs `node.top` (an atomic
  reference load) and iterates an immutable snapshot, so the batch-writer thread
  can update counts concurrently without locking the read path.
- Words/counts are interned into arrays and nodes store integer ids. That keeps
  the per-node memory to K small ints instead of K (str, int) tuples.
"""
from __future__ import annotations

from typing import Iterable

from app import config


class _Node:
    __slots__ = ("children", "top")

    def __init__(self) -> None:
        self.children: dict[str, _Node] = {}
        self.top: tuple[int, ...] = ()   # word ids, sorted best-first


class Trie:
    def __init__(self, k: int = None):
        self.k = k or config.MAX_SUGGESTIONS
        self._root = _Node()
        self.words: list[str] = []
        self.counts: list[int] = []
        self._ids: dict[str, int] = {}

    # ---- ranking key: higher count first, then alphabetical for stable ties -
    def _better(self, wid: int) -> tuple[int, str]:
        return (-self.counts[wid], self.words[wid])

    def _offer(self, node: _Node, wid: int) -> None:
        """Insert/refresh `wid` in this node's cached top-K (copy-on-write)."""
        current = [w for w in node.top if w != wid]
        current.append(wid)
        current.sort(key=self._better)
        node.top = tuple(current[: self.k])

    def _ensure_id(self, query: str) -> int:
        wid = self._ids.get(query)
        if wid is None:
            wid = len(self.words)
            self._ids[query] = wid
            self.words.append(query)
            self.counts.append(0)
        return wid

    def _walk_offer(self, query: str, wid: int) -> None:
        node = self._root
        self._offer(node, wid)  # root holds the global top-K (used for empty prefix)
        for ch in query:
            child = node.children.get(ch)
            if child is None:
                child = _Node()
                node.children[ch] = child
            node = child
            self._offer(node, wid)

    # ---- public API ---------------------------------------------------------
    def insert(self, query: str, count: int) -> None:
        """Set the absolute count for a query and refresh its path (build time)."""
        wid = self._ensure_id(query)
        self.counts[wid] = count
        self._walk_offer(query, wid)

    def update(self, query: str, new_count: int) -> None:
        """Apply a new (higher) absolute count after a batch flush."""
        wid = self._ensure_id(query)
        self.counts[wid] = new_count
        self._walk_offer(query, wid)

    def load(self, rows: Iterable[tuple[str, int]]) -> int:
        n = 0
        for query, count in rows:
            self.insert(query, count)
            n += 1
        return n

    def _node_for(self, prefix: str) -> _Node | None:
        node = self._root
        for ch in prefix:
            node = node.children.get(ch)
            if node is None:
                return None
        return node

    def suggest(self, prefix: str, limit: int = None) -> list[tuple[str, int]]:
        """Return up to `limit` (query, count) suggestions for the prefix.

        Empty/blank prefix returns the global most-popular queries (root cache),
        which is what the UI shows before the user types anything.
        """
        limit = limit or self.k
        prefix = (prefix or "").strip().lower()
        node = self._root if prefix == "" else self._node_for(prefix)
        if node is None:
            return []
        snapshot = node.top  # atomic ref load; immutable thereafter
        return [(self.words[w], self.counts[w]) for w in snapshot[:limit]]

    def count_of(self, query: str) -> int:
        wid = self._ids.get((query or "").strip().lower())
        return self.counts[wid] if wid is not None else 0

    def size(self) -> int:
        return len(self.words)
