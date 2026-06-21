"""Dataset ingestion.

Primary dataset: Peter Norvig's `count_1w.txt` — 333,333 English words with
real corpus frequencies (https://norvig.com/ngrams/). It's open, needs no auth,
and comfortably clears the 100k-query floor with genuine `query | count` data,
which is exactly the format the assignment asks for.

Offline fallback: a deterministic Zipfian generator so the project still runs
end-to-end without network access (counts follow a 1/rank law, like real query
popularity). Use --synthetic to force it.

Usage:
    python scripts/ingest_dataset.py                # download + load
    python scripts/ingest_dataset.py --synthetic    # generated data only
    python scripts/ingest_dataset.py --limit 150000 # cap rows
"""
import argparse
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config
from app.db import Store

DATASET_URL = "https://norvig.com/ngrams/count_1w.txt"
RAW_PATH = config.DATA_DIR / "count_1w.txt"


def download(url: str, dest: Path) -> bool:
    if dest.exists() and dest.stat().st_size > 0:
        print(f"[ingest] using cached {dest.name}")
        return True
    try:
        print(f"[ingest] downloading {url} ...")
        req = urllib.request.Request(url, headers={"User-Agent": "typeahead-ingest/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as f:
            f.write(resp.read())
        print(f"[ingest] saved {dest} ({dest.stat().st_size // 1024} KB)")
        return True
    except Exception as exc:  # noqa: BLE001 - any network/IO failure -> fallback
        print(f"[ingest] download failed ({exc}); falling back to synthetic data")
        return False


def read_norvig(path: Path, limit: int):
    """count_1w.txt is `word<TAB>count`, already sorted by count desc."""
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f):
            if limit and i >= limit:
                break
            parts = line.split("\t")
            if len(parts) != 2:
                continue
            word = parts[0].strip().lower()
            try:
                count = int(parts[1])
            except ValueError:
                continue
            if word:
                yield word, count


def synthetic(limit: int):
    """Deterministic Zipfian fake queries. Real enough to demo prefix search."""
    import random

    rng = random.Random(42)
    heads = ["apple", "samsung", "iphone", "android", "laptop", "headphone",
             "running", "office", "garden", "kitchen", "winter", "summer",
             "wireless", "gaming", "vintage", "organic", "cheap", "best",
             "leather", "cotton", "stainless", "ceramic", "bluetooth", "smart"]
    tails = ["phone", "charger", "case", "stand", "shoes", "chair", "table",
             "bottle", "watch", "mouse", "keyboard", "monitor", "cable",
             "speaker", "lamp", "backpack", "jacket", "mug", "knife", "pan",
             "13", "14", "pro", "max", "mini", "plus", "deals", "near me",
             "for sale", "online", "review", "price"]
    seen = set()
    rank = 1
    while len(seen) < (limit or 120_000):
        q = f"{rng.choice(heads)} {rng.choice(tails)}"
        if q in seen:
            continue
        seen.add(q)
        # Zipf-ish: popularity falls off with rank
        count = max(1, int(1_000_000 / rank))
        rank += 1
        yield q, count


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--synthetic", action="store_true", help="skip download, generate data")
    ap.add_argument("--limit", type=int, default=0, help="max rows to load (0 = all)")
    ap.add_argument("--reset", action="store_true", help="drop the db before loading")
    args = ap.parse_args()

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if args.reset and os.path.exists(config.DB_PATH):
        os.remove(config.DB_PATH)
        print(f"[ingest] removed {config.DB_PATH}")

    use_synthetic = args.synthetic or not download(DATASET_URL, RAW_PATH)
    rows = synthetic(args.limit) if use_synthetic else read_norvig(RAW_PATH, args.limit)

    store = Store()
    loaded = store.bulk_upsert(rows)
    total = store.size()
    store.close()
    print(f"[ingest] loaded {loaded} rows; table now has {total} distinct queries")
    if total < 100_000:
        print("[ingest] WARNING: fewer than 100k queries — assignment expects >= 100k")


if __name__ == "__main__":
    main()
