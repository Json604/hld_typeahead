"""Central config. Override anything via environment variables.

Keeping all the tunables in one place makes the trade-offs visible and lets the
benchmark script sweep them without touching code.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = os.getenv("TYPEAHEAD_DB", str(DATA_DIR / "typeahead.db"))

# Suggestions
MAX_SUGGESTIONS = int(os.getenv("MAX_SUGGESTIONS", "10"))

# Distributed cache
CACHE_NODES = int(os.getenv("CACHE_NODES", "4"))          # number of shards / nodes
CACHE_VNODES = int(os.getenv("CACHE_VNODES", "150"))      # virtual nodes per node on the ring
CACHE_CAPACITY = int(os.getenv("CACHE_CAPACITY", "5000")) # LRU entries per node
CACHE_TTL_SECONDS = float(os.getenv("CACHE_TTL_SECONDS", "30"))

# Batch writer
BATCH_MAX_SIZE = int(os.getenv("BATCH_MAX_SIZE", "200"))       # flush after this many distinct queries
BATCH_FLUSH_INTERVAL = float(os.getenv("BATCH_FLUSH_INTERVAL", "2.0"))  # or after this many seconds

# Trending (recency-aware ranking)
TRENDING_WINDOW_SECONDS = int(os.getenv("TRENDING_WINDOW_SECONDS", "3600"))  # 1h sliding window
TRENDING_BUCKETS = int(os.getenv("TRENDING_BUCKETS", "60"))                  # 1-min buckets
TRENDING_HALF_LIFE_SECONDS = float(os.getenv("TRENDING_HALF_LIFE_SECONDS", "900"))  # 15-min decay
TRENDING_RECENCY_WEIGHT = float(os.getenv("TRENDING_RECENCY_WEIGHT", "1.0"))
