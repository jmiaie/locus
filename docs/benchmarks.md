# Benchmarks

Full benchmark results, method and caveats, and how to score Locus on your own questions. The short version is in the [README](../README.md#benchmarks). Moved here from the README. Back to the [README](../README.md).

## Benchmark Results

### Full LongMemEval-S (470 questions)

| System | R@5 [95% CI] | R_all@5 | MRR@10 [95% CI] | Query p50 | Ingest p50 per history | LLM calls |
|---|---|---|---|---|---|---|
| **Locus** (BM25, default) | **0.977** [0.962, 0.989] | 0.860 | **0.911** [0.889, 0.931] | **2.3 ms** | **0.22 s** | 0 |
| Locus + `DenseReranker` + `temporal=True` (opt-in) | 0.979 | 0.877 | **0.937** [0.919, 0.955] | 22 ms warm (see note) | same index | 0 |
| OMPA (hybrid BM25 + MiniLM) | 0.981 [0.968, 0.992] | 0.877 | 0.933 [0.913, 0.950] | 26 ms | 10.1 s | 0 |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/by-type-dark.svg">
  <img alt="MRR@10 by LongMemEval-S question type for Locus default, Locus with DenseReranker and temporal ranking, and OMPA." src="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/by-type-light.svg" width="100%">
</picture>

Session-level retrieval on the 470 non-abstention questions of `longmemeval_s_cleaned.json` (about 48 sessions per
history). R@5: an answer session is in the top 5. R_all@5: every answer session is in the top 5. 95% CIs are percentile
paired bootstrap, B=10,000, seed 20261020. Local `all-MiniLM-L6-v2` embeddings where used, CPU only, shared 8-vCPU VM,
so latencies are indicative. The opt-in dense re-rank embeds every candidate on the first query of a new history
(about 12 s on 2 CPU threads); later queries take about 20-60 ms. Results and scripts:
[`2026-11-12-lme500/`](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-11-12-lme500) and [`2026-11-12-ranking/`](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-11-12-ranking).

**Where Locus is weakest:** preference questions ("Can you suggest a hotel for my trip?") share few words with the
session where the preference was stated (MRR 0.572; the dense re-rank fixes most of it), and questions that need
several sessions at once (R_all@5 0.736 on multi-session).

### Cost and speed against LLM-memory libraries

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/headtohead-dark.svg">
  <img alt="MRR@10 with 95% CIs on the same 30 LongMemEval-S questions: OMPA 0.967, Letta archival API 0.957, Locus 0.917, Letta agent 0.800, mem0 0.722, LangMem 0.606, Graphiti 0.547 / 0.428." src="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/headtohead-light.svg" width="100%">
</picture>

<sub>30-question stratified LongMemEval-S subset (low power); open-source libraries with default settings, not the vendors' managed services. Per-question rows and harness: [`benchmarks/published/2026-10-24-headtohead/`](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-10-24-headtohead).</sub>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/efficiency-dark.svg">
  <img alt="LLM calls, LLM cost, ingest time and query latency per question on the same 30 LongMemEval-S questions, log scales. Locus and OMPA make 0 LLM calls." src="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/efficiency-light.svg" width="100%">
</picture>

Same 30-question subset and harness as the [summary](../README.md#benchmarks) and the chart above. mem0, LangMem and Graphiti call the LLM at ingest;
Letta's agent calls it at query time. Cost and call counts come from our gateway logs and include pilot runs, so they
are upper bounds.

### About vendors' published numbers

mem0 reports 94.4% on LongMemEval and Zep reports 90.2%. Those are **end-to-end answer accuracy**: a reader LLM
answers from the retrieved memories and a judge LLM grades the answer, with each vendor's own models and managed
service. The numbers on this page are **retrieval recall and ranking** with no reader and no judge. They measure
different things and **cannot be compared directly**: high recall is necessary for a correct answer but does not
guarantee one. Sources for every vendor number:
[`published_competitors.md`](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-11-12-lme500/published_competitors.md).


### At a glance

| What | Result | Data / n | Source |
|---|---|---|---|
| Default retrieval quality (BM25 + `porter+english`) | SciFact nDCG@10 **0.681**, NFCorpus **0.329**, LongMemEval-S R@5 **0.977** | BEIR test (300 / 323 q), LME-S (470 q) | [2026-10-21-analyzer](../benchmarks/published/2026-10-21-analyzer/README.md) |
| Search latency at 100k docs | p50 **93 ms** (was 19.0 s BM25-only / 54.6 s six-signal in 1.0.0) | synthetic Zipf corpus, 100 q | [2026-10-20](../benchmarks/published/2026-10-20/scaling_before_after.csv) |
| Index build / store at 100k docs | 34 s / 419 MB (was 21.7 min / 1,324 MB) | same | [2026-10-20](../benchmarks/published/2026-10-20/scaling_before_after.csv) |
| RM3 expansion (opt-in) | NFCorpus **+0.0136** (sig.), neutral elsewhere, 5-10× latency | BEIR test, LME-S, demo | [2026-10-23-ragpack](../benchmarks/published/2026-10-23-ragpack/summary.json) |
| Cross-encoder rerank (opt-in extra) | NFCorpus **+0.0179** (sig.), neutral elsewhere, ~400 ms/query | same | [2026-10-23-ragpack](../benchmarks/published/2026-10-23-ragpack/summary.json) |
| LLM HyDE (opt-in, `gpt-4o-mini`) | NFCorpus **0.359 (+0.030, sig.)**; SciFact +0.008 (ns) | BEIR test | [2026-10-23-llm](../benchmarks/published/2026-10-23-llm/README.md) |
| Construction demo (synthetic, workflow demo) | R@5 0.952 (1.000 on point-in-time questions with as-of) | 24 docs, 21 q | [examples/construction](../examples/construction/) |
| Head-to-head vs mem0 / LangMem (LLM memory, `gpt-4o-mini`) | LME-S session retrieval, same 30 q: Locus R@5 **1.000**, MRR **0.917**; mem0 R@5 0.933, MRR 0.722 (ΔMRR −0.19, sig.); LangMem R@5 0.767, MRR 0.606 (−0.31, sig.). Locus: no LLM, 3 ms/query; mem0/LangMem: ~4 min + 4-6¢ of LLM per 48-session haystack. Zep (Graphiti OSS, n=30): R@5 0.467, MRR 0.428 (−0.49, sig.; ~$0.39 + 7 min LLM per haystack); Letta 0.16.8 (n=30): agent R@5 0.800, MRR 0.800 (−0.12 vs Locus, ns); its direct archival-search API R@5 1.000, MRR 0.957 (+0.04, ns: tied). Graphiti on Gemini `gemini-3.5-flash-lite`, minimal reasoning (free tier, $0; different LLM, not directly comparable to the gpt-4o-mini rows): R@5 0.167, MRR 0.167 (−0.75 vs Locus, sig.). Separate high-reasoning re-ingest, gemini-3.5-flash-lite, reasoning high; different LLM setting, not directly comparable (scorecard v8; $0; n=30 unique final rows): default R@5 0.500, MRR 0.467, default search empty 1/30 (minimal was 19/30 empty; a nonempty search is not a correct answer); cosine floor removed R@5 0.633, MRR 0.539. MRR vs gpt-4o-mini p=0.7622 (default) and p=0.9324 (floor removed): no significant difference, which is not evidence of equivalence. MRR vs minimal Gemini p=0.0026 and p=0.0054 (significant). Paired bootstrap B=10,000, seed 20261020. | LME-S subset, n=30 (low power) | [2026-10-24-headtohead](../benchmarks/published/2026-10-24-headtohead/README.md) |

"sig." means the 95% paired-bootstrap CI of the difference excludes 0; "ns" means it does not. Latencies are from a
shared 8-vCPU VM and are indicative only.

### Details

Every number below is reproducible with the scripts in [`benchmarks/repro/`](../benchmarks/repro/);
methodology, data sources and caveats are in [`benchmarks/README.md`](../benchmarks/README.md).
Measured 2026-10-20 on a shared 8-vCPU / 16 GB Linux VM (Python 3.13, SQLite 3.46.1) - treat latencies as
indicative. 95% CIs are seeded bootstrap (B = 10,000) over queries.

### Public datasets - BEIR test splits, nDCG@10

| System | SciFact (300 q) | NFCorpus (323 q) | p50 latency (SciFact / NFCorpus) |
|---|---|---|---|
| **Locus default (`mode="bm25"`, FTS5, `porter+english` analyzer)** ¹ | **0.681** [0.638, 0.724] | **0.329** [0.294, 0.364] | 2.3 ms / 0.8 ms ² |
| Locus hybrid (`mode="hybrid"`, `porter+english`) ¹ | 0.678 [0.635, 0.721] | 0.328 [0.294, 0.363] | 7.2 ms / 4.1 ms |
| Locus BM25, `plain` analyzer (the 2026-10-20 default) | 0.668 [0.623, 0.713] | 0.306 [0.272, 0.341] | 2.7 ms / 1.2 ms |
| Locus hybrid, `plain` analyzer | 0.669 [0.624, 0.714] | 0.306 [0.272, 0.341] | 7.7 ms / 4.6 ms |
| LlamaIndex `BM25Retriever` (bm25s, stemmer + stop-words, defaults) ¹ | 0.687 [0.644, 0.730] | 0.323 [0.288, 0.358] | 0.5 ms / 0.4 ms |
| `rank_bm25` BM25Okapi (Locus `plain` tokens) | 0.664 [0.618, 0.709] | 0.308 [0.274, 0.343] | 7.2 ms / 1.6 ms |
| *Locus 1.0.0 six-signal pipeline (before)* | *0.581* [0.538, 0.624] | *0.284* [0.251, 0.318] | *878 ms / 404 ms* |

¹ Measured 2026-10-21 (analyzer change; artefacts in [`benchmarks/published/2026-10-21-analyzer/`](../benchmarks/published/2026-10-21-analyzer/)).
² Interleaved in-process measurement, same session as `plain`: 1.23× / 1.01× the `plain` p50 (SciFact / NFCorpus). Other rows' latencies are from separate sessions.

- **Stemming + stop-words (default since 2026-10-21):** vs the `plain` analyzer, +0.0129 [−0.0064, +0.0325] nDCG@10 on SciFact (not significant), **+0.0223 [+0.0119, +0.0335]** on NFCorpus and **+0.0128 [+0.0021, +0.0255]** LongMemEval-S R@5 (0.964 → 0.977, n = 470). The NFCorpus and LongMemEval-S gains are significant. The analyzer was chosen on the dev splits only; k1/b stay at FTS5's 1.2/0.75 (see below).
- **vs LlamaIndex BM25 (bm25s):** −0.0059 [−0.0159, +0.0043] on SciFact (not significant), **+0.0058 [+0.0010, +0.0115]** on NFCorpus (significant) and +0.0064 [−0.0064, +0.0213] on LongMemEval-S (not significant). bm25s is still faster per query.
- **vs `rank_bm25`:** +0.0174 [−0.0020, +0.0378] (SciFact), **+0.0206 [+0.0104, +0.0317]** (NFCorpus), +0.0043 [−0.0064, +0.0170] (LongMemEval-S).
- **Earlier comparison (`plain` analyzer) - parity with `rank_bm25`:** paired difference +0.0045 [−0.0015, +0.0111] on SciFact and −0.0017 [−0.0043, +0.0009] on NFCorpus - not significant either way.
- **Hybrid vs BM25:** +0.0007 [−0.0056, +0.0080] (SciFact) and −0.0001 [−0.0012, +0.0009] (NFCorpus) - no significant gain, so BM25 is the default.
  The re-rank weight and depth were chosen on the dev splits only (SciFact train, NFCorpus dev); no larger weight helped there.
- **vs Locus 1.0.0:** +0.0872 [+0.0636, +0.1111] (SciFact) and +0.0220 [+0.0138, +0.0305] (NFCorpus) nDCG@10 over the old six-signal default; +0.0278 / +0.0124 over the old BM25-only path (both significant).
- **Monte Carlo, 10 random 2,000-doc SciFact sub-corpora:** mean nDCG@10 BM25 0.742 · `rank_bm25` 0.742 · hybrid 0.736 (hybrid lower in 8 of 10 seeds).

### Scaling - synthetic corpus (Zipf vocabulary, known-item queries, 100 queries)

| Docs | Index build | Store size | Query p50 / p95 (default) | Before (1.0.0): build · size · p50 |
|---|---|---|---|---|
| 1,000 | 0.24 s | 4.4 MB | 1.5 ms / 2.2 ms | 6.0 s · 13 MB · 207 ms |
| 10,000 | 2.5 s | 43 MB | 10.5 ms / 16.3 ms | 85 s · 130 MB · 1.36 s |
| 100,000 | 34 s | 419 MB | 93 ms / 137 ms | 21.7 min · 1,324 MB · 19.0 s |

Query cost grows with the size of the matching posting lists: the synthetic queries include very common
words, so FTS5 still scores most of the corpus. p95 at 100k is above 100 ms on this machine.

### Determinism and the old wiki claims

The 1.0.0 README reported R@5 0.947 / MRR 0.633 for the six-signal pipeline on the bundled Engineering
Wiki benchmark. That did not reproduce (0.867 / 0.594 on `62156b5`), and simple-100 gave three different
answers across five runs. A 2026-10-20 check of five fresh processes with different `PYTHONHASHSEED`
values was deterministic. That check recorded Engineering Wiki default R@5 1.000 / MRR 0.727, hybrid
R@5 1.000 / MRR 0.743, and `rank_bm25` R@5 1.000 / MRR 0.760. Those wiki scores do not describe current main.

Re-run on 2026-12-01 with `python benchmarks/run.py --no-latency` (EngineeringWiki, seed 42, 113 queries, Python 3.12.3). Two runs agreed on every quality field:

| Benchmark (`benchmarks/run.py`) | System | R@5 | MRR |
|---|---|---|---|
| Engineering Wiki (113 queries, synthetic) | Locus default (BM25) | 0.9204 | 0.7233 |
| | Locus hybrid | 0.9823 | 0.7618 |

`rank_bm25` was not installed, so it was not re-scored. simple-100 was not re-run; the 2026-10-20 figures were R@5 0.600 / MRR 0.274 for Locus default and hybrid, and 0.590 / 0.271 for `rank_bm25`.

These corpora are generated by Locus's own code and are small, so treat them as smoke tests rather than evidence.
The BEIR and LongMemEval-S numbers above are the ones to quote. LongMemEval-S R@5 0.977 / MRR@10 0.911 / 2.3 ms is a different benchmark and was not part of this re-run.

## Benchmarking

Create a QA JSON file and run evaluation against your indexed corpus:

```json
[
  {"query": "how does JWT authentication work?",    "expected_docs": ["auth/jwt.md"]},
  {"query": "incident response runbook",            "expected_docs": ["ops/ir.md"]},
  {"query": "Q1 2025 architecture decisions",       "expected_docs": ["adrs/q1-2025.md"]}
]
```

```bash
locus benchmark qa.json --k 1,3,5
```

```
Locus Benchmark
========================================
Queries:  20

Recall@1: 0.650  (13/20)
Recall@3: 0.800  (16/20)
Recall@5: 0.850  (17/20)
MRR:      0.723

Misses (top 5):
  [MISS] "incident response process" expected=['ir.md'] got=['deploy.md', ...]
```
