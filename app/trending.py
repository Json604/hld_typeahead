"""Recency-aware trending.

The basic ranking sorts purely by all-time count, so a query that just started
surging is invisible until its lifetime total catches up. This module tracks
*recent* activity and lets it influence ranking.

How recent searches are tracked
    Each query keeps a sparse map of {time-bucket -> count}. Buckets are
    `window / buckets` seconds wide (default 1-minute buckets over a 1-hour
    window). Recording is O(1); buckets older than the window are pruned lazily.

How recent activity affects ranking
    A query's recency score weights each bucket by exponential decay on its age
    (a configurable half-life), so a search 1 minute ago counts far more than one
    50 minutes ago. For enhanced suggestions we combine that with the historical
    baseline: `log10(1 + all_time_count) + recency_weight * recency_score`. The
    log keeps a hugely popular evergreen query from being swamped by a small
    burst, while still letting a real surge climb.

Avoiding stale rankings
    The sliding window drops old buckets and the decay shrinks old activity, so a
    query that was hot for five minutes an hour ago falls back out on its own —
    no manual expiry needed.

Anti-gaming (no single spike can dominate)
    Two dampers: (1) the raw decayed score is passed through sqrt, so volume has
    sublinear payoff — 10,000 searches from a bot is worth ~100, not 10,000; and
    (2) a consistency factor rewards activity spread across multiple buckets, so
    one giant spike in a single minute scores well below the same volume sustained
    over many minutes. Together, briefly gaming the counter is expensive and fades.

Trade-offs (freshness vs latency vs complexity)
    Buckets + decay are cheap (O(buckets) per query scored) and need no
    background job, but recency is approximate at bucket granularity. Tighter
    freshness = more, smaller buckets = more memory/CPU. We chose minute buckets
    as a sane middle ground; everything is configurable in app/config.py.
"""
from __future__ import annotations

import math
import threading
import time

from app import config


class TrendingTracker:
    def __init__(self, window_seconds: int = None, buckets: int = None,
                 half_life: float = None, recency_weight: float = None,
                 clock=time.time):
        self.window = window_seconds or config.TRENDING_WINDOW_SECONDS
        self.buckets = buckets or config.TRENDING_BUCKETS
        self.half_life = half_life or config.TRENDING_HALF_LIFE_SECONDS
        self.recency_weight = (config.TRENDING_RECENCY_WEIGHT
                               if recency_weight is None else recency_weight)
        self.bucket_seconds = self.window / self.buckets
        self._clock = clock
        self._events: dict[str, dict[int, int]] = {}
        self._lock = threading.Lock()

    def _cur_bucket(self) -> int:
        return int(self._clock() // self.bucket_seconds)

    # ---- ingest -------------------------------------------------------------
    def record(self, query: str) -> None:
        b = self._cur_bucket()
        cutoff = b - self.buckets
        with self._lock:
            d = self._events.setdefault(query, {})
            d[b] = d.get(b, 0) + 1
            for old in [k for k in d if k <= cutoff]:
                del d[old]
            if not d:
                self._events.pop(query, None)

    # ---- scoring ------------------------------------------------------------
    def _score_from(self, d: dict[int, int], cur: int) -> float:
        decayed = 0.0
        active = 0
        for b, c in d.items():
            age = cur - b
            if age < 0 or age >= self.buckets:
                continue
            decay = 0.5 ** ((age * self.bucket_seconds) / self.half_life)
            decayed += c * decay
            active += 1
        if decayed <= 0:
            return 0.0
        damped = math.sqrt(decayed)                       # sublinear: kill spikes
        consistency = active / self.buckets               # reward sustained interest
        return damped * (0.5 + 0.5 * consistency)

    def recency_score(self, query: str) -> float:
        cur = self._cur_bucket()
        with self._lock:
            d = self._events.get(query)
            if not d:
                return 0.0
            return self._score_from(dict(d), cur) * self.recency_weight

    def recent_count(self, query: str) -> int:
        cur = self._cur_bucket()
        with self._lock:
            d = self._events.get(query)
            if not d:
                return 0
            return sum(c for b, c in d.items() if 0 <= cur - b < self.buckets)

    def active_with_prefix(self, prefix: str) -> list[str]:
        with self._lock:
            return [q for q in self._events if q.startswith(prefix)]

    def top(self, n: int) -> list[dict]:
        cur = self._cur_bucket()
        with self._lock:
            scored = []
            for q, d in self._events.items():
                s = self._score_from(d, cur)
                if s > 0:
                    recent = sum(c for b, c in d.items() if 0 <= cur - b < self.buckets)
                    scored.append((q, s, recent))
        scored.sort(key=lambda x: (-x[1], x[0]))
        return [{"query": q, "recent": recent} for q, _, recent in scored[:n]]

    def tracked_queries(self) -> int:
        with self._lock:
            return len(self._events)
