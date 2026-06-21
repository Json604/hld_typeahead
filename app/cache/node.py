"""A single cache node: bounded LRU with per-entry TTL.

In a real deployment each of these would be a separate Redis/Memcached process.
Here they're in-process objects so the project runs locally with no extra
services — but they're addressed only through the hash ring, exactly like
network nodes would be, so the distribution behaviour is the real thing.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from typing import Any

_MISS = object()


class CacheNode:
    def __init__(self, name: str, capacity: int = 5000, ttl: float = 30.0):
        self.name = name
        self.capacity = capacity
        self.ttl = ttl
        self._data: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.expirations = 0

    def get(self, key: str) -> Any:
        entry = self._data.get(key, _MISS)
        if entry is _MISS:
            self.misses += 1
            return _MISS
        expires_at, value = entry
        if expires_at < time.monotonic():
            del self._data[key]
            self.expirations += 1
            self.misses += 1
            return _MISS
        self._data.move_to_end(key)  # mark as recently used
        self.hits += 1
        return value

    def set(self, key: str, value: Any, ttl: float | None = None) -> None:
        ttl = self.ttl if ttl is None else ttl
        self._data[key] = (time.monotonic() + ttl, value)
        self._data.move_to_end(key)
        while len(self._data) > self.capacity:
            self._data.popitem(last=False)  # evict least-recently-used
            self.evictions += 1

    def invalidate(self, key: str) -> bool:
        return self._data.pop(key, None) is not None

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "node": self.name,
            "size": len(self._data),
            "hits": self.hits,
            "misses": self.misses,
            "evictions": self.evictions,
            "expirations": self.expirations,
            "hit_rate": (self.hits / total) if total else 0.0,
        }
