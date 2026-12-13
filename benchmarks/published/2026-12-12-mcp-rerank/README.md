# The MCP server's `--rerank dense` ranks like the published dense re-rank

Checked 2026-12-12 on the first 60 non-abstention questions of LongMemEval-S
(`longmemeval_s_cleaned.json`, file order), CPU only, Python 3.13, fastembed 0.9.1.

The ranking numbers for `--rerank off` and `--rerank dense` come from the full
470-question run in [`../2026-12-11-dense-lite/`](../2026-12-11-dense-lite/):

| (n=470) | R@5 | MRR@10 | R_all@5 | nDCG@10 |
|---|---|---|---|---|
| `--rerank off` (default, BM25) | 0.9766 | 0.9107 | 0.8596 | 0.9043 |
| `--rerank dense` (`LiteDenseReranker`) | 0.9787 | 0.9343 | 0.8872 | 0.9305 |

This check does not measure ranking again. It shows that the engines the server
opens rank exactly as that run did. `check.py` builds the same documents and makes
the same `retrieve()` call as `../2026-12-11-dense-lite/run.py`, but takes the
engine from `locus.mcp.server._get_engine` after `rerank.set_mode("off")` or
`rerank.set_mode("dense")`, the code path `--rerank` uses.

Result: on all 60 questions the top-10 session lists match the published rows,
`rows__bm25.jsonl` for `off` and `rows__dense_lite.jsonl` for `dense` (60 of 60
each). The two modes give different lists on 57 of the 60 questions.

All 60 are single-session-user questions (the file is grouped by type), a type
where dense re-rank does not help on average (MRR@10 0.9585 off, 0.9497 on, over
all 64 of them), so their averages say nothing about
the full set; use the table above.

```bash
pip install -e ".[dense-lite]" ijson
python benchmarks/published/2026-12-12-mcp-rerank/check.py longmemeval_s_cleaned.json rows.jsonl 60
```

`rows__off_dense_first60.jsonl`: one row per question with the top-10 sessions
for each mode and the answer sessions.
