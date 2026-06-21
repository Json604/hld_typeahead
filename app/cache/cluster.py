"""Distributed cache cluster: hash ring in front of N cache nodes.

The service talks only to this class. It hashes each key onto the ring, routes
to the owning node, and aggregates stats across the cluster. Adding or removing
a node rebalances only the keys owned by the affected ring segment, which we log
so the report can show consistent hashing actually doing its job.
"""
from __future__ import annotations

import threading

from app import config
from app.cache.consistent_hash import HashRing
from app.cache.node import CacheNode, _MISS


class CacheCluster:
    def __init__(self, n_nodes: int = None, vnodes: int = None,
                 capacity: int = None, ttl: float = None):
        n_nodes = n_nodes or config.CACHE_NODES
        self.vnodes = vnodes or config.CACHE_VNODES
        self.capacity = capacity or config.CACHE_CAPACITY
        self.ttl = ttl if ttl is not None else config.CACHE_TTL_SECONDS
        self._lock = threading.Lock()
        self.nodes: dict[str, CacheNode] = {}
        node_names = [f"cache-{i}" for i in range(n_nodes)]
        self.ring = HashRing(node_names, vnodes=self.vnodes)
        for name in node_names:
            self.nodes[name] = CacheNode(name, self.capacity, self.ttl)
        self.rebalance_log: list[str] = []

    # ---- routing ------------------------------------------------------------
    def node_for(self, key: str) -> CacheNode | None:
        name = self.ring.get_node(key)
        return self.nodes.get(name) if name else None

    def get(self, key: str):
        node = self.node_for(key)
        if node is None:
            return _MISS
        return node.get(key)

    def set(self, key: str, value, ttl: float | None = None) -> None:
        node = self.node_for(key)
        if node is not None:
            node.set(key, value, ttl)

    def invalidate(self, key: str) -> None:
        node = self.node_for(key)
        if node is not None:
            node.invalidate(key)

    # ---- debug / observability ---------------------------------------------
    def route(self, key: str) -> dict:
        """For GET /cache/route — which node owns the key, and is it a hit?"""
        name = self.ring.get_node(key)
        node = self.nodes.get(name) if name else None
        present = node is not None and node.get(key) is not _MISS
        # node.get() above counts as a real lookup; that's fine for a debug probe.
        return {"key": key, "node": name, "hit": present}

    # ---- elasticity (consistent hashing pay-off) ---------------------------
    def add_node(self, name: str, sample_keys: list[str] | None = None) -> dict:
        """Add a node, optionally reporting how many sample keys moved."""
        with self._lock:
            before = self._mapping(sample_keys) if sample_keys else None
            self.ring.add_node(name)
            self.nodes[name] = CacheNode(name, self.capacity, self.ttl)
            moved = self._moved(before, sample_keys) if sample_keys else None
        msg = f"added {name}; nodes={len(self.ring)}"
        if moved is not None:
            msg += f"; {moved}/{len(sample_keys)} sample keys remapped"
        self.rebalance_log.append(msg)
        return {"nodes": self.ring.nodes, "moved": moved}

    def remove_node(self, name: str, sample_keys: list[str] | None = None) -> dict:
        with self._lock:
            before = self._mapping(sample_keys) if sample_keys else None
            self.ring.remove_node(name)
            self.nodes.pop(name, None)
            moved = self._moved(before, sample_keys) if sample_keys else None
        msg = f"removed {name}; nodes={len(self.ring)}"
        if moved is not None:
            msg += f"; {moved}/{len(sample_keys)} sample keys remapped"
        self.rebalance_log.append(msg)
        return {"nodes": self.ring.nodes, "moved": moved}

    def _mapping(self, keys: list[str]) -> dict[str, str]:
        return {k: self.ring.get_node(k) for k in keys}

    def _moved(self, before: dict[str, str], keys: list[str]) -> int:
        return sum(1 for k in keys if before.get(k) != self.ring.get_node(k))

    # ---- stats --------------------------------------------------------------
    def stats(self) -> dict:
        per_node = [n.stats() for n in self.nodes.values()]
        hits = sum(s["hits"] for s in per_node)
        misses = sum(s["misses"] for s in per_node)
        total = hits + misses
        return {
            "nodes": len(self.nodes),
            "vnodes_per_node": self.vnodes,
            "hits": hits,
            "misses": misses,
            "hit_rate": (hits / total) if total else 0.0,
            "per_node": per_node,
            "rebalance_log": self.rebalance_log[-10:],
        }
