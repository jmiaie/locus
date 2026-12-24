# Architecture and retrieval pipeline

How Locus is put together and how a query becomes ranked, explained results. Moved here from the README. Back to the [README](../README.md).

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/architecture-dark.svg">
  <img alt="Locus architecture: agent → interfaces (MCP, CLI, Python, HTTP) → BM25 stage 1 → optional re-rank → results with provenance; SQLite memory layer with temporal KG." src="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/architecture-light.svg" width="100%">
</picture>

Locus is three layers - memory, retrieval, and interface - with no layer depending upward:

```
┌─────────────────────────────────────────────────────────────────┐
│  Interface Layer                                                  │
│  ┌────────────────┐  ┌──────────────────┐  ┌─────────────────┐  │
│  │  CLI (locus)   │  │  MCP stdio server│  │  HTTP JSON-RPC  │  │
│  │  42 commands   │  │  48 tools        │  │  POST /rpc      │  │
│  │                │  │  4 prompts       │  │  Bearer token   │  │
│  │                │  │  resources       │  │  CORS opt-in    │  │
│  └────────────────┘  └──────────────────┘  └─────────────────┘  │
├─────────────────────────────────────────────────────────────────┤
│  Retrieval Layer                                                  │
│  BM25Retriever (+ close equivalents)  ·  KGRetriever  ·  LinkWalker │
│  StructuralRetriever  ·  RecencyRetriever  ·  LinkPopularity     │
│  ──────────────────────────────────────────────────────────────  │
│  RRF Fusion  ·  QueryClassifier  ·  ContextBulletin              │
│  TokenBudget  ·  LocusCluster (multi-node)                       │
├─────────────────────────────────────────────────────────────────┤
│  Memory Layer                                                     │
│  Corpus         SQLite FTS5 BM25 index, checksum dedup, SQLite   │
│  TemporalKG     Triples + validity windows, traversal, match     │
│  EntityResolver Alias table → canonical entity names            │
│  Chunker        Section-aware (heading boundaries) + word-count  │
└─────────────────────────────────────────────────────────────────┘
```

All storage is SQLite - no external databases, no servers, no configuration.

## Retrieval Pipeline

Locus retrieves in two stages. Stage 1 is always BM25 over a **SQLite FTS5** inverted index
(stdlib `sqlite3`, no extra packages). Stage 2 is an **optional** re-rank of the BM25 candidates
with five graph/metadata signals, fused with weighted Reciprocal Rank Fusion.

```
  Query ──► Stage 1: BM25 (SQLite FTS5)  ──► top-k chunks          mode="bm25"  (default)
                     │
                     └─► candidate pool (rerank_depth=100)
                           ├─ KG            entity expansion + one hop (honours as_of)
                           ├─ Link Walk     wikilinks from the top BM25 hits
                           ├─ Structural    frontmatter date / tag / type
                           ├─ Recency       frontmatter date, newest first
                           └─ Link Popularity  inbound wikilinks
                         weighted RRF (intent-aware, rerank_alpha=0.1) ─► top-k   mode="hybrid"
```

**Why BM25 is the default:** on the public BEIR SciFact and NFCorpus test sets the hybrid re-rank
did **not** beat plain BM25 (paired bootstrap, see [Benchmark Results](benchmarks.md#benchmark-results)), and every
larger re-rank weight we tried on the dev splits made nDCG@10 worse. The re-rank stays available for
link- and frontmatter-rich vaults: `engine.retrieve(q, mode="hybrid")`,
`LocusEngine(retrieval_mode="hybrid")`, `LOCUS_RETRIEVAL_MODE=hybrid`, `locus retrieve --mode hybrid`,
or `mode` on the `locus_retrieve` MCP tool. Passing `as_of` selects hybrid, since the temporal filter
acts on KG facts.

**Analyzer (how text becomes index terms).** The default is `porter+english`. It lower-cases text, drops
the Locus stop-words plus a larger English function-word list, and applies Porter stemming with a
pure-stdlib stemmer (`locus/memory/stemmer.py`). On every Porter-stemmable word in the BEIR corpora it
gives the same output as SQLite FTS5's `porter` tokenizer, apart from one degenerate word.
The other analyzers are `porter` (stemming only) and `plain` (the pre-2026-10-21 behaviour: no
stemming, small stop-word list).

How the analyzer is chosen:
- Set it with `LocusEngine(analyzer=...)`, `LOCUS_ANALYZER=...` or `locus reindex --analyzer ...`.
- A store remembers its analyzer.
- Asking for a different one re-indexes from the stored chunks; source files are not re-read.
- Stores created before analyzers existed are re-indexed with the default on first open.

Index-term APIs follow the analyzer:
- `top_terms()` and `inspect_doc()` report stems.
- `get_posting_list("running")` is the same as `get_posting_list("run")`.

Use `analyzer="plain"` to keep exact-token behaviour.

| Stage-2 signal | Weight (× `rerank_alpha`) | What it captures |
|:---|:---|:---|
| KG Entity | intent-weighted | Entities from the query linked to documents |
| Link Walk | intent-weighted | Candidates reachable via wikilinks from the top hits |
| Structural | 1.0 | Frontmatter date ranges, tags, doc types |
| Recency | 0.3 | Newer frontmatter `date` first |
| Link Popularity | 0.2 | Hub documents cited by many others |

Retrieval is **read-only**: it never writes to the store unless you pass `track=True`, which records
hits in the hot-context bulletin and token budget (the `locus_retrieve` MCP tool does this by default
so `locus_hot_context` keeps working; pass `track: false` for a pure read).
