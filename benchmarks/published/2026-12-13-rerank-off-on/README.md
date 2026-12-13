# `--rerank off` vs `--rerank dense` through the MCP server (LongMemEval-S, n=470)

Measured 2026-12-13 on branch `feat/mcp-dense-rerank` (PR 54, commit ee4dadb, locus-rag 1.5.0
plus the re-rank option) on a 4 vCPU Linux x86_64 container (Intel Xeon @ 2.10 GHz, 15 GB RAM,
Python 3.13, fastembed 0.9.1, onnxruntime 1.32.0), CPU only, no LLM calls. All 470
non-abstention questions of `longmemeval_s_cleaned.json` from
https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned, paired percentile bootstrap
(B=10,000, seed 20261020).

The maintainer asked on 2026-12-12 to rerun the benchmarks with the re-rank off and then on, on
the code that ships the option. `run.py` builds the same documents and makes the same
`retrieve()` call as [`../2026-12-11-dense-lite/run.py`](../2026-12-11-dense-lite/) (one
session per document, its date in YAML frontmatter, `retrieve(limit=100, use_cache=False,
mode="bm25")`, top 10 sessions), but every engine comes from the server's own factory,
`locus.mcp.server._get_engine` after `rerank.set_mode("off")` or `set_mode("dense")`, the path
`locus mcp --rerank` takes. Both modes search the same store, indexed once per question.

## Retrieval

| Mode (n=470) | R@5 | R@10 | MRR@10 | R_all@5 | nDCG@10 |
|---|---|---|---|---|---|
| `--rerank off` (default) | 0.9766 [0.9617, 0.9894] | 0.9894 | 0.9107 [0.8893, 0.9313] | 0.8596 [0.8277, 0.8894] | 0.9043 [0.8857, 0.9218] |
| `--rerank dense` | 0.9787 [0.9660, 0.9915] | 0.9957 | 0.9343 [0.9157, 0.9514] | 0.8872 [0.8574, 0.9149] | 0.9305 [0.9151, 0.9448] |

Paired, dense minus off:

| | ΔR@5 | ΔR@10 | ΔMRR@10 | ΔR_all@5 | ΔnDCG@10 |
|---|---|---|---|---|---|
| diff [95% CI] | +0.0021 [-0.0106, +0.0149] | +0.0064 [-0.0021, +0.0170] | **+0.0236 [+0.0078, +0.0396]** | **+0.0277 [+0.0064, +0.0511]** | **+0.0262 [+0.0144, +0.0383]** |
| questions better / worse | 5 / 4 | 4 / 1 | 44 / 17 | 21 / 8 | 94 / 32 |

Bold = the 95% CI excludes 0. The re-rank changed the top-10 list on 467 of the 470 questions.

MRR@10 by question type:

| Type | n | off | dense |
|---|---|---|---|
| single-session-preference | 30 | 0.5717 | 0.7929 |
| temporal-reasoning | 127 | 0.8717 | 0.8993 |
| multi-session | 121 | 0.9264 | 0.9408 |
| single-session-assistant | 56 | 1.0000 | 1.0000 |
| knowledge-update | 72 | 0.9826 | 0.9792 |
| single-session-user | 64 | 0.9585 | 0.9497 |

Preference questions gain most. Knowledge-update and single-session-user questions lose a
little.

**Same as the published run.** Every metric above equals the 2026-12-11 value to four decimals;
some confidence limits differ in the last digit, because the rows are resampled in another order. The `dense` top-10 lists match `../2026-12-11-dense-lite/rows__dense_lite.jsonl` on 470
of 470 questions, and the `off` lists match `rows__bm25.jsonl` on 468 of 470; in the other two
(6222b6eb, gpt4_c27434e8) two sessions that are not answers swapped places at ranks 8 to 10.

## Latency (not comparable to the published latency)

| | p50 | p95 |
|---|---|---|
| off, first search | 5.9 ms | 15.8 ms |
| off, same search again | 2.6 ms | 8.5 ms |
| dense, first search on the question's corpus | 22.2 s | 27.3 s |
| dense, same search again | 39.8 ms | 65.3 ms |

Two processes ran at once (two shards, `OMP_NUM_THREADS=2` each), so the first dense search per
corpus, which embeds every candidate document, took about three times the 7 s measured alone on 4
threads in `../2026-12-11-dense-lite/`. Repeat searches use the embedding cache. The first ever
search also downloads the 87 MB model; that is not in these timings, as the model was cached.

## Other checks run off and on the same day

Both on the same branch, through `locus mcp --store ... --profile core` over stdio, once with
`LOCUS_MCP_RERANK=off` and once with `LOCUS_MCP_RERANK=dense`:

- **A synthetic regression corpus** (smoke suite of 3 notes, regression suite of 8, written for
  this project outside the repository): the same 38 of 38 required checks and 7 of 11 diagnostic
  checks pass in both modes; no check changed. Re-ranking changed the scores (BM25 scores become
  fusion scores) but not the top results. The 3 Locus paraphrase checks that fail with re-rank
  off still fail with it on: the re-rank orders the notes BM25 already found and cannot add a
  note that shares no word with the query.
- **The 2026-12-11 MCP smoke test's Locus calls** (index one runbook, then exact, paraphrase,
  negative and filtered searches): identical results in both modes. With one note there is
  nothing to reorder; `locus_status` reports `{"mode": "off"}` and
  `{"mode": "dense", "backend": "fastembed", "model": "sentence-transformers/all-MiniLM-L6-v2"}`.

## Reproduce

```bash
pip install -e ".[dense-lite]" ijson numpy
python benchmarks/published/2026-12-13-rerank-off-on/run.py longmemeval_s_cleaned.json rows_0.jsonl 0 2 &
python benchmarks/published/2026-12-13-rerank-off-on/run.py longmemeval_s_cleaned.json rows_1.jsonl 1 2 &
wait   # both shards must finish; analyze.py stops if it has fewer than 470 questions
cat rows_0.jsonl rows_1.jsonl > rows.jsonl
python benchmarks/published/2026-12-13-rerank-off-on/analyze.py rows.jsonl > summary.json
```

## Files

- `rows__off_dense.jsonl`: one row per question, top 10 sessions for each mode, timings.
- `summary.json`: `analyze.py` output.
