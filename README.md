# Search Typeahead System

A search typeahead / autocomplete service like the suggestion feature on search
engines and e-commerce sites. As you type a prefix it returns the most popular
matching queries; submitting a search records it and feeds back into popularity
and trending.

This repo is the assignment submission. The focus is the backend data-system
design: how query-count data is stored, how suggestions are served with low
latency, how the cache is distributed with consistent hashing, and how write
pressure is reduced with batching.

> Setup, API docs, architecture and performance numbers are filled in as the
> features land. See `ARCHITECTURE.md` for the design write-up.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/ingest_dataset.py      # build data/typeahead.db
uvicorn app.main:app --reload
```

Then open http://localhost:8000.
