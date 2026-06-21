"""Consistent hash ring with virtual nodes.

Why consistent hashing: with plain `hash(key) % N` sharding, changing N remaps
almost every key, so adding/removing a cache node would blow away the whole
cache. A consistent hash ring only moves the keys that sat between the changed
node and its predecessor — on average 1/N of the keys — so the rest of the
cache stays warm.

Virtual nodes (each physical node placed at many points on the ring) smooth out
the otherwise lumpy key distribution you get from a handful of random positions.
"""
from __future__ import annotations

import bisect
import hashlib


def _hash(key: str) -> int:
    # blake2b digest -> 64-bit int. Stable across runs (unlike Python's hash()).
    return int.from_bytes(hashlib.blake2b(key.encode("utf-8"), digest_size=8).digest(), "big")


class HashRing:
    def __init__(self, nodes: list[str] | None = None, vnodes: int = 150):
        self.vnodes = vnodes
        self._ring: dict[int, str] = {}      # ring position -> node name
        self._sorted: list[int] = []         # sorted ring positions for bisect
        self._nodes: set[str] = set()
        for n in nodes or []:
            self.add_node(n)

    def _vnode_key(self, node: str, i: int) -> str:
        return f"{node}#vn{i}"

    def add_node(self, node: str) -> None:
        if node in self._nodes:
            return
        self._nodes.add(node)
        for i in range(self.vnodes):
            pos = _hash(self._vnode_key(node, i))
            # On the rare collision, nudge deterministically so we keep vnodes count.
            while pos in self._ring:
                pos = (pos + 1) % (1 << 64)
            self._ring[pos] = node
            bisect.insort(self._sorted, pos)

    def remove_node(self, node: str) -> None:
        if node not in self._nodes:
            return
        self._nodes.discard(node)
        positions = [p for p, n in self._ring.items() if n == node]
        for p in positions:
            del self._ring[p]
            idx = bisect.bisect_left(self._sorted, p)
            if idx < len(self._sorted) and self._sorted[idx] == p:
                self._sorted.pop(idx)

    def get_node(self, key: str) -> str | None:
        """Return the node that owns this key (first node clockwise on the ring)."""
        if not self._sorted:
            return None
        h = _hash(key)
        idx = bisect.bisect(self._sorted, h)
        if idx == len(self._sorted):  # wrapped past the end -> first node
            idx = 0
        return self._ring[self._sorted[idx]]

    @property
    def nodes(self) -> list[str]:
        return sorted(self._nodes)

    def __len__(self) -> int:
        return len(self._nodes)
