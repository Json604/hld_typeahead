"""Benchmark + evidence collector.

Run the server first:
    uvicorn app.main:app --port 8000

Then:
    python scripts/benchmark.py

Reports the numbers the assignment asks for:
  * /suggest latency p50/p95/p99, cold (cache-miss) vs warm (cache-hit)
  * cache hit rate
  * batch write reduction (submissions vs primary-store row writes)
  * consistent-hashing rebalance (keys moved when a node is added/removed)
Writes everything to bench_results.json too.
"""
import argparse
import json
import random
import string
import time

import httpx

PREFIXES = None


def gen_prefixes(n: int) -> list[str]:
    letters = string.ascii_lowercase
    out = []
    for _ in range(n):
        ln = random.choice([1, 2, 2, 3, 3, 4])
        out.append("".join(random.choice(letters) for _ in range(ln)))
    return out


def percentiles(samples_ms: list[float]) -> dict:
    s = sorted(samples_ms)
    def pct(p):
        if not s:
            return 0.0
        i = min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))
        return round(s[i], 3)
    return {"p50": pct(50), "p95": pct(95), "p99": pct(99),
            "max": round(s[-1], 3), "n": len(s)}


def time_suggest(client: httpx.Client, prefixes: list[str]) -> list[float]:
    out = []
    for p in prefixes:
        t0 = time.perf_counter()
        client.get("/suggest", params={"q": p})
        out.append((time.perf_counter() - t0) * 1000)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--n", type=int, default=5000, help="suggest requests per pass")
    ap.add_argument("--searches", type=int, default=2000, help="search submissions")
    args = ap.parse_args()

    client = httpx.Client(base_url=args.base, timeout=10.0)
    client.get("/healthz").raise_for_status()

    # ---- latency: cold pass (unique prefixes -> mostly cache misses) --------
    cold_prefixes = gen_prefixes(args.n)
    cold = time_suggest(client, cold_prefixes)

    # ---- latency: warm pass (small repeated set -> cache hits) --------------
    hot = gen_prefixes(50)
    warm_prefixes = [random.choice(hot) for _ in range(args.n)]
    time_suggest(client, warm_prefixes)            # prime the cache
    warm = time_suggest(client, warm_prefixes)

    # ---- write reduction ----------------------------------------------------
    hot_queries = ["iphone", "ipad", "macbook", "airpods", "pixel", "laptop",
                   "headphones", "keyboard", "monitor", "charger"]
    for _ in range(args.searches):
        client.post("/search", json={"query": random.choice(hot_queries)})
    client.post("/flush")

    # ---- consistent hashing rebalance --------------------------------------
    add = client.post("/cache/nodes/cache-extra").json()
    remove = client.delete("/cache/nodes/cache-extra").json()

    stats = client.get("/stats").json()

    report = {
        "suggest_latency_ms": {
            "cold_cache_miss": percentiles(cold),
            "warm_cache_hit": percentiles(warm),
        },
        "cache": {
            "hit_rate": round(stats["cache"]["hit_rate"], 4),
            "nodes": stats["cache"]["nodes"],
            "vnodes_per_node": stats["cache"]["vnodes_per_node"],
        },
        "batch_writes": stats["batch"],
        "primary_store": stats["store"],
        "consistent_hashing": {
            "on_add_node": add.get("moved"),
            "on_remove_node": remove.get("moved"),
            "note": "sample = 702 keys (all 1- and 2-char prefixes)",
        },
    }

    print(json.dumps(report, indent=2))
    with open("bench_results.json", "w") as f:
        json.dump(report, f, indent=2)
    print("\n[bench] wrote bench_results.json")


if __name__ == "__main__":
    main()
