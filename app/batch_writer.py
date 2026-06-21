"""Batch writer for search-count updates.

Goal: stop hitting the primary store once per search. Submissions land in an
in-memory buffer keyed by query, so repeated searches for the same term collapse
into a single `+N` before anything is written. The buffer is flushed either when
it reaches BATCH_MAX_SIZE distinct queries or every BATCH_FLUSH_INTERVAL seconds,
whichever comes first.

Write reduction = submissions_in / rows_flushed_out. Under a hot-query workload
(which search traffic always is — Zipf) the aggregation alone removes most of the
writes; the size/interval flush bounds latency and memory.

Failure trade-off (documented, deliberate): anything still in the buffer when the
process dies is lost — those few seconds of counts never reach SQLite. That's an
acceptable trade for a popularity counter (approximate by nature). If exactness
were required, the buffer would be fronted by an append-only WAL that's replayed
on restart; see ARCHITECTURE.md. We flush on graceful shutdown to shrink the
window for the common case.
"""
from __future__ import annotations

import threading
from collections import defaultdict
from typing import Callable


class BatchWriter:
    def __init__(self, flush_callback: Callable[[dict[str, int]], None],
                 max_size: int, interval: float):
        self._flush_cb = flush_callback
        self.max_size = max_size
        self.interval = interval
        self._buffer: dict[str, int] = defaultdict(int)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # metrics for the write-reduction report
        self.submissions = 0     # individual searches accepted
        self.flushes = 0         # number of buffer flushes
        self.rows_written = 0    # distinct rows actually sent to the store

    def add(self, query: str) -> None:
        """Buffer one search. Triggers a flush if the buffer is full."""
        with self._lock:
            self._buffer[query] += 1
            self.submissions += 1
            full = len(self._buffer) >= self.max_size
        if full:
            self.flush()

    def pending(self, query: str) -> int:
        with self._lock:
            return self._buffer.get(query, 0)

    def flush(self) -> int:
        """Drain the buffer and persist it. Returns rows written this flush."""
        with self._lock:
            if not self._buffer:
                return 0
            batch = dict(self._buffer)
            self._buffer.clear()
        self._flush_cb(batch)            # do the slow work outside the lock
        self.flushes += 1
        self.rows_written += len(batch)
        return len(batch)

    # ---- background timer ---------------------------------------------------
    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.flush()
            except Exception as exc:  # noqa: BLE001 - never let the thread die
                print(f"[batch] flush error: {exc}")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="batch-writer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.interval + 1)
        self.flush()  # best-effort drain on shutdown

    def stats(self) -> dict:
        with self._lock:
            buffered = len(self._buffer)
        reduction = (1 - self.rows_written / self.submissions) if self.submissions else 0.0
        return {
            "submissions": self.submissions,
            "flushes": self.flushes,
            "rows_written": self.rows_written,
            "buffered_now": buffered,
            "write_reduction": round(reduction, 4),
        }
