"""SQLite primary data store for query counts.

SQLite is the source of truth. It is intentionally boring: a single table
keyed by the (normalised) query text with its all-time search count. Everything
fast lives in front of it (the trie + the distributed cache); this is what we
fall back to and what the batch writer persists into.

We keep cheap counters for reads and writes so the report can show, with real
numbers, how much the batch writer reduces primary-store writes.
"""
import sqlite3
import threading
from typing import Iterable, Iterator

from app import config


class Store:
    def __init__(self, path: str = None):
        self.path = path or config.DB_PATH
        # check_same_thread=False because FastAPI serves from a threadpool and the
        # batch writer flushes from its own thread. We guard writes with a lock.
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self.read_count = 0
        self.write_count = 0   # number of physical row upserts
        self.flush_count = 0   # number of batch flushes
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS queries (
                    query TEXT PRIMARY KEY,
                    count INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_queries_count ON queries(count DESC);
                """
            )
            self._conn.commit()

    # ---- bulk load (dataset ingestion) -------------------------------------
    def bulk_upsert(self, rows: Iterable[tuple[str, int]], chunk: int = 10_000) -> int:
        """Load the dataset. Adds to existing counts so re-ingesting is additive."""
        n = 0
        buf: list[tuple[str, int]] = []
        with self._lock:
            cur = self._conn.cursor()
            for query, count in rows:
                buf.append((query, count))
                if len(buf) >= chunk:
                    cur.executemany(
                        "INSERT INTO queries(query, count) VALUES(?, ?) "
                        "ON CONFLICT(query) DO UPDATE SET count = count + excluded.count",
                        buf,
                    )
                    n += len(buf)
                    buf.clear()
            if buf:
                cur.executemany(
                    "INSERT INTO queries(query, count) VALUES(?, ?) "
                    "ON CONFLICT(query) DO UPDATE SET count = count + excluded.count",
                    buf,
                )
                n += len(buf)
            self._conn.commit()
        return n

    # ---- batch flush from the write buffer ---------------------------------
    def apply_increments(self, increments: dict[str, int]) -> list[tuple[str, int]]:
        """Apply aggregated increments in one transaction.

        Returns the new (query, count) for every touched row so the caller can
        refresh the in-memory trie without re-reading the whole table.
        """
        if not increments:
            return []
        items = list(increments.items())
        with self._lock:
            cur = self._conn.cursor()
            cur.executemany(
                "INSERT INTO queries(query, count) VALUES(?, ?) "
                "ON CONFLICT(query) DO UPDATE SET count = count + excluded.count",
                items,
            )
            self._conn.commit()
            self.write_count += len(items)
            self.flush_count += 1
            placeholders = ",".join("?" for _ in items)
            cur.execute(
                f"SELECT query, count FROM queries WHERE query IN ({placeholders})",
                [q for q, _ in items],
            )
            return [(r["query"], r["count"]) for r in cur.fetchall()]

    # ---- reads (fallback path) ---------------------------------------------
    def get_count(self, query: str) -> int:
        with self._lock:
            self.read_count += 1
            row = self._conn.execute(
                "SELECT count FROM queries WHERE query = ?", (query,)
            ).fetchone()
        return row["count"] if row else 0

    def top_for_prefix(self, prefix: str, limit: int) -> list[tuple[str, int]]:
        """Primary-store fallback when the trie is unavailable (used in tests)."""
        with self._lock:
            self.read_count += 1
            rows = self._conn.execute(
                "SELECT query, count FROM queries WHERE query LIKE ? "
                "ORDER BY count DESC, query ASC LIMIT ?",
                (prefix + "%", limit),
            ).fetchall()
        return [(r["query"], r["count"]) for r in rows]

    def iter_all(self) -> Iterator[tuple[str, int]]:
        """Stream the whole table to build the trie at startup."""
        cur = self._conn.execute("SELECT query, count FROM queries")
        while True:
            rows = cur.fetchmany(10_000)
            if not rows:
                break
            for r in rows:
                yield r["query"], r["count"]

    def size(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) AS c FROM queries").fetchone()["c"]

    def stats(self) -> dict:
        return {
            "rows": self.size(),
            "primary_reads": self.read_count,
            "primary_writes": self.write_count,
            "flushes": self.flush_count,
        }

    def close(self) -> None:
        self._conn.close()
