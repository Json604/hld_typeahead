# Architecture & Design Notes

This is the design write-up behind the typeahead system: the components, the data
flow, and the reasoning + trade-offs for each graded area (basic implementation,
consistent hashing, trending, batch writes). It's written so I can defend every
choice.

## 1. Big picture

```
                              ┌─────────────────────────────────────────────┐
   browser (static/)          │                  FastAPI                     │
   ┌───────────────┐  GET /suggest   ┌──────────────────────────────────┐    │
   │ search box    │ ───────────────▶│ SuggestionService.suggest()      │    │
   │ dropdown      │                 │   1. cache.get(prefix)  ──────────┼──┐ │
   │ trending      │ ◀─ suggestions ─│   2. miss → trie.suggest(prefix)  │  │ │
   └───────────────┘                 │   3. cache.set(prefix, result)    │  │ │
          │                          └──────────────────────────────────┘  │ │
          │ POST /search                       │                            │ │
          ▼                                     ▼                           │ │
   ┌──────────────┐   add()    ┌──────────────────────┐  flush()  ┌─────────▼─▼──┐
   │ BatchWriter  │ ─────────▶ │ buffer {query:+N}    │ ────────▶ │ SQLite       │
   │ (aggregates) │            │ flush by size/interval│           │ (truth)      │
   └──────────────┘            └──────────────────────┘           └──────┬───────┘
          │ record()                                                     │ on flush
          ▼                                              trie.update() + cache.invalidate()
   ┌──────────────┐                                                       │
   │ Trending     │  recency-aware ranking (enhanced mode, /trending)     │
   └──────────────┘                                                       ▼
                              ┌───────────────── Distributed cache ──────────────┐
                              │ HashRing(vnodes) → cache-0 cache-1 cache-2 cache-3│
                              │ each node = LRU + TTL                             │
                              └──────────────────────────────────────────────────┘
```

Three layers, each with one job:

1. **SQLite — source of truth.** Boring on purpose: one table `queries(query PK,
   count)`. Everything fast sits in front of it. It also keeps read/write counters
   so the write-reduction claim is backed by real numbers.
2. **Trie — fast index.** Lives in memory, rebuilt from SQLite at startup. Answers
   prefix queries in O(len(prefix)).
3. **Distributed cache — rendered-result cache.** Caches the JSON suggestion list
   per prefix across N nodes selected by a consistent-hash ring.

Writes never touch SQLite synchronously — they go through the batch writer.

## 2. Data model and the suggestion path

`queries(query TEXT PRIMARY KEY, count INTEGER)` with an index on `count DESC`.
Query text is normalised once (`trim → collapse whitespace → lowercase`) so the
key space is consistent everywhere: ingestion, search, cache keys and trie all
agree on what a query string is.

**Why a trie with cached top-K (not `ORDER BY count LIMIT 10` per request):**
a SQL `LIKE 'pre%' ORDER BY count` works but scans + sorts on every keystroke.
Typeahead fires a request per character, so we want O(prefix) reads. Each trie
node caches the top-K (default 10) queries in its subtree, so `/suggest` is: walk
the prefix, read the cached list. Build cost on 200k terms is ~1.7 s / ~185 MB —
paid once at startup.

**Keeping the cache exact without rebuilds:** search counts only ever go *up*. A
rising query can only enter or climb a node's top-K, so on update we just re-offer
the query along its path (`Trie.update`). We never need to recompute a whole
subtree. Ties break alphabetically for stable output.

**Concurrency on the read path:** the batch-writer thread mutates trie nodes while
request threads read them. Cached lists are swapped **copy-on-write** — a reader
grabs `node.top` (an atomic reference load) and iterates an immutable tuple, so it
can't observe a half-updated list and no lock is needed on reads.

## 3. Distributed cache + consistent hashing

The cache stores the *rendered* suggestion list keyed by `s:<mode>:<prefix>`. On a
hit we skip the trie entirely. Each entry has a TTL (default 30 s) so nothing goes
stale indefinitely, and writes do targeted **invalidation** (below).

**Why consistent hashing.** With `hash(key) % N` sharding, changing N (a node dies
or you scale out) remaps almost every key and throws away the whole warm cache. A
consistent-hash ring places each node at many points (virtual nodes) around a
64-bit ring; a key is owned by the first node clockwise. Adding/removing a node
only moves the keys in the affected arc — on average **1/N** of them. Measured: on
a 4→5 node change, 149/702 sample keys moved (~21% ≈ 1/5); the other ~79% kept
their node and stayed warm. Virtual nodes (150/node) smooth the distribution so no
node gets a lopsided share (measured spread stays within ~±30% of even).

`GET /cache/route?q=` exposes the owning node and hit/miss; `POST/DELETE
/cache/nodes/{name}` add/remove a node and report the remap count, and the moves
are kept in a rebalance log surfaced under `/stats`.

> Local-run note: cache nodes are in-process `CacheNode` objects (LRU + TTL)
> rather than separate Redis processes, so the project runs with zero external
> services. They're addressed **only** through the ring, exactly as network nodes
> would be, so the distribution behaviour is real. Swapping each node for a Redis
> client is a drop-in change behind `CacheCluster`.

## 4. Search writes and batching

`POST /search` does **not** write to SQLite. It:

1. `BatchWriter.add(query)` — increments an in-memory buffer keyed by query.
2. `TrendingTracker.record(query)` — bumps the recency window.
3. returns the dummy `"Searched"` response with a best-known count
   (`trie count + still-buffered count`) so the UI shows the increment instantly.

The buffer aggregates: 50 searches for `iphone` become a single `{"iphone": 50}`.
It flushes when it reaches `BATCH_MAX_SIZE` distinct queries **or** every
`BATCH_FLUSH_INTERVAL` seconds, whichever comes first. A flush applies all
increments in one SQLite transaction, then refreshes the trie counts and
invalidates the touched prefixes in the cache.

**Write reduction (measured):** 2,000 searches across 10 hot queries → 20 row
writes = **99% fewer primary writes**. Search traffic is Zipfian, so aggregation
alone removes most writes; the size/interval bound caps latency and memory.

**Concurrency.** Many request threads call `add()` concurrently; the buffer is
guarded by a lock and `defaultdict(int)` increments are done under it. The slow
work (SQLite + trie refresh) happens **outside** the lock on a snapshot of the
buffer, so request threads aren't blocked during a flush.

**Failure trade-off (deliberate).** Anything still in the buffer when the process
crashes is lost — at most a few seconds of counts. For a popularity counter (which
is approximate by nature) that's an acceptable trade for the huge write reduction.
We flush on graceful shutdown to shrink the window. If exactness were required,
the buffer would be fronted by an append-only **write-ahead log**: append each
submission to a file/Kafka first, ack, then aggregate; on restart, replay the log
tail that wasn't yet flushed. That buys durability at the cost of one sequential
disk write per search and replay complexity — not worth it for this workload, but
it's the clear upgrade path.

## 5. Trending (recency-aware ranking)

The basic ranking (60% version) sorts purely by all-time count, so a query that
just started surging stays invisible until its lifetime total catches up. The
enhanced version mixes in recency. The same `GET /suggest` API serves both via
`mode=basic|enhanced`; `/trending` exposes the pure recency ranking.

- **How recent searches are tracked.** Each query keeps a sparse map of
  `{time-bucket → count}`. Buckets are `window/buckets` wide (default 60 one-minute
  buckets over a 1-hour window). Recording is O(1); buckets older than the window
  are pruned lazily, so memory is bounded by *recently active* queries.
- **How recency affects ranking.** A query's recency score weights each bucket by
  exponential decay on its age (configurable half-life, default 15 min), so a
  search a minute ago counts far more than one an hour ago. Enhanced suggestions
  rank candidates by `log10(1 + all_time_count) + recency_weight * recency_score`.
  The `log10` keeps a hugely popular evergreen query from being swamped by a small
  burst, while still letting a genuine surge climb. Candidates = the historical
  top for the prefix **plus** any currently-trending query that matches the
  prefix, so a surging query that isn't yet in the all-time top still surfaces.
- **How stale rankings are avoided.** The sliding window drops old buckets and the
  decay shrinks old activity, so a query that was hot an hour ago falls back out on
  its own — no manual expiry.
- **How a single spike is prevented from dominating (anti-gaming).** Two dampers:
  (1) the decayed score is passed through `sqrt`, making volume *sublinear* — 1,000
  bot searches are worth ~32, not 1,000 (tests assert <20× payoff for 100× volume);
  and (2) a **consistency factor** rewards activity spread across many buckets, so
  one giant single-minute spike scores well below the same volume sustained over
  time. Briefly gaming the counter is expensive and fades.
- **Trade-offs (freshness vs latency vs complexity).** Buckets + decay are cheap
  (O(buckets) to score a query) and need no background job, but recency is
  approximate at bucket granularity. Tighter freshness = smaller buckets = more
  memory/CPU. Minute buckets are the chosen middle ground; all of it is in
  `app/config.py`.

**Demonstrated difference:** surge an obscure term `sequoia` under prefix `se` —
`mode=basic` is unchanged (it's nowhere near the all-time top), while
`mode=enhanced` ranks it **#1** and it tops `/trending`. (Reproduced live; see the
demo in the commit that added trending.)

## 6. Edge cases handled

- empty / missing prefix → global most-popular (root cache)
- mixed case / surrounding whitespace → normalised before lookup
- very long or unknown prefix → empty list, no scan
- empty/whitespace search submission → `400`
- brand-new query → inserted with count 1, immediately suggestible after flush

## 7. What I'd do next (scaling beyond one box)

- Replace in-process cache nodes with real Redis instances behind the same ring.
- Move the batch buffer behind an append-only log (Kafka) for durable writes and
  multi-instance aggregation.
- Shard the trie by first character / build per-shard so multiple app instances can
  each own part of the keyspace, fronted by the same consistent-hash idea.
- Persist trending buckets to a fast store so it survives restarts.
