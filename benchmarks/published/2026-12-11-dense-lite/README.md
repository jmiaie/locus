# Dense re-rank without PyTorch: fastembed vs model2vec (LongMemEval-S, n=470)

Measured 2026-12-11 on a 4 vCPU Linux x86_64 container (Intel Xeon @ 2.30 GHz, 15 GB RAM,
Python 3.12), CPU only, no LLM calls. 470 non-abstention questions, session-level retrieval,
paired percentile bootstrap (B=10,000, seed 20261020). Dataset: `longmemeval_s_cleaned.json` from
https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned.

Setup (`run.py`) is the one in [`../2026-11-12-ranking/remeasure.py`](../2026-11-12-ranking/): one
document per session with its date in YAML frontmatter, `retrieve(limit=100, use_cache=False,
mode="bm25")`, deduplicated to the top 10 sessions. The BM25 rows reproduce that run's baseline
on 470/470 questions. Every candidate is plugged into `DenseReranker` unchanged (300-chunk pool,
~200-word windows, RRF k=60), so only the embedding model and runtime differ.

**Recommendation: ship fastembed with `all-MiniLM-L6-v2` as `locus-rag[dense-lite]`
(`locus.dense_lite.LiteDenseReranker`).** Its top-10 lists are identical to the PyTorch
`DenseReranker` on 470/470 questions, so every metric is the same, and it installs 188 MB
instead of 5,586 MB. It is not faster: the first query on a new corpus still embeds every
candidate document (about 7 s here).

## Candidates

| Candidate | Version / model | License | Imports torch |
|---|---|---|---|
| fastembed | fastembed 0.9.1, `sentence-transformers/all-MiniLM-L6-v2` (ONNX export `Qdrant/all-MiniLM-L6-v2-onnx`) | Apache-2.0 (library and model) | no |
| model2vec | model2vec 0.12.1, `minishlab/potion-retrieval-32M` | MIT (library and model) | no |
| model2vec | model2vec 0.12.1, `minishlab/potion-base-8M` | MIT (library and model) | no |
| reference | `DenseReranker()` (sentence-transformers + PyTorch, `all-MiniLM-L6-v2`): the published 2026-11-12 rows, variant `dense` | Apache-2.0 | yes |

The reference rows were not re-run here; `rows__dense_pytorch_2026-11-12.jsonl` is the `dense`
variant extracted from `../2026-11-12-ranking/rows__locus.jsonl` (another machine). The shipped
`LiteDenseReranker` class, run separately, reproduced the fastembed rows on the first 12 questions.

## Retrieval

| Re-rank (n=470) | R@5 | MRR@10 | R_all@5 | nDCG@10 | preference MRR (n=30) |
|---|---|---|---|---|---|
| none (BM25, default) | 0.9766 [0.9617, 0.9894] | 0.9107 [0.8891, 0.9310] | 0.8596 [0.8255, 0.8915] | 0.9043 [0.8855, 0.9221] | 0.572 |
| `DenseReranker()` PyTorch MiniLM (reference) | 0.9787 [0.9659, 0.9915] | 0.9343 [0.9161, 0.9517] | 0.8872 [0.8574, 0.9149] | 0.9305 [0.9153, 0.9447] | 0.793 |
| `LiteDenseReranker()` fastembed MiniLM (**shipped**) | 0.9787 [0.9659, 0.9915] | 0.9343 [0.9161, 0.9517] | 0.8872 [0.8574, 0.9149] | 0.9305 [0.9153, 0.9447] | 0.793 |
| model2vec potion-retrieval-32M | 0.9809 [0.9681, 0.9915] | 0.9268 [0.9070, 0.9454] | 0.8851 [0.8553, 0.9128] | 0.9261 [0.9097, 0.9413] | 0.654 |
| model2vec potion-base-8M | 0.9787 [0.9660, 0.9915] | 0.9127 [0.8919, 0.9324] | 0.8702 [0.8383, 0.9000] | 0.9135 [0.8962, 0.9297] | 0.615 |

Paired against BM25:

| Re-rank | ΔMRR@10 | ΔR@5 | ΔR_all@5 | ΔnDCG@10 |
|---|---|---|---|---|
| fastembed MiniLM (= PyTorch MiniLM) | **+0.0236 [+0.0080, +0.0397]** | +0.0021 [-0.0106, +0.0149] | **+0.0277 [+0.0064, +0.0511]** | **+0.0262 [+0.0141, +0.0384]** |
| potion-retrieval-32M | **+0.0161 [+0.0025, +0.0294]** | +0.0043 [-0.0085, +0.0170] | **+0.0255 [+0.0043, +0.0468]** | **+0.0219 [+0.0117, +0.0321]** |
| potion-base-8M | +0.0020 [-0.0116, +0.0154] | +0.0021 [-0.0106, +0.0149] | +0.0106 [-0.0085, +0.0319] | +0.0092 [-0.0010, +0.0194] |

Bold = the 95% CI excludes 0.

potion-retrieval-32M against the MiniLM reference: ΔMRR@10 -0.0075 [-0.0218, +0.0061], not
significant overall, but on single-session-preference questions (n=30), where dense re-ranking
helps most, it is significantly worse: ΔMRR -0.139 [-0.229, -0.060], 1 question better and 10
worse. That is why it is not the shipped default despite being about 170 times faster on a new
corpus (below).

## Latency

`latency.py`, the first 20 questions, a fresh ~50-session corpus per question, model files
already cached, default threads (4). "First query" embeds every candidate document; "warm" is a
second query on the same corpus (embedding cache hit). Raw output: `latency.jsonl`.

| Re-rank | Model load | First query p50 / p95 | Warm query p50 / p95 | Imports torch |
|---|---|---|---|---|
| none (BM25) | n/a | 1.7 / 4.9 ms | 1.5 / 4.3 ms | no |
| `LiteDenseReranker()` fastembed MiniLM | 0.60 s | 6,940 / 10,684 ms | 11.6 / 24.6 ms | no |
| `DenseReranker()` PyTorch MiniLM | 13.71 s | 7,148 / 10,420 ms | 17.3 / 49.9 ms | yes |
| model2vec potion-retrieval-32M | 0.37 s | 40.0 / 72.3 ms | 9.2 / 14.9 ms | no |

One run each on a shared container; the PyTorch model load includes importing torch.

## Install size and model download

Fresh venv, Python 3.12, `uv pip install --no-cache`, size of `site-packages`:

| Install | Packages | site-packages | Model download on first use |
|---|---|---|---|
| `locus-rag` (no extra) | 1 | 1 MB | none |
| `locus-rag[dense-lite]` (fastembed 0.9.1, onnxruntime) | 29 | 188 MB | 87 MB |
| `locus-rag` + `model2vec` (not shipped) | 23 | 103 MB | 125 MB (potion-retrieval-32M), 30 MB (potion-base-8M) |
| `locus-rag[dense]` (default PyPI resolution, CUDA torch) | 67 | 5,586 MB | 88 MB |

## Commands

```bash
pip install "locus-rag[dense-lite]" ijson
cd benchmarks/published/2026-12-11-dense-lite
python run.py baseline longmemeval_s_cleaned.json rows__bm25.jsonl
python run.py lite longmemeval_s_cleaned.json rows__dense_lite.jsonl
python run.py m2v:minishlab/potion-retrieval-32M longmemeval_s_cleaned.json rows__model2vec_potion_retrieval_32m.jsonl  # needs model2vec
python analyze.py bm25=rows__bm25.jsonl dense_lite=rows__dense_lite.jsonl dense_pytorch=rows__dense_pytorch_2026-11-12.jsonl \
    potion_retrieval_32m=rows__model2vec_potion_retrieval_32m.jsonl potion_base_8m=rows__model2vec_potion_base_8m.jsonl
python latency.py lite longmemeval_s_cleaned.json 20
```

`rows__dense_lite.jsonl` was produced with `run.py fe:sentence-transformers/all-MiniLM-L6-v2`,
which passes fastembed's `embed` to `DenseReranker(encoder=...)`; `LiteDenseReranker` makes the
same call.

## Files

- `rows__*.jsonl`: top-10 sessions per question.
- `summary__*.json`: `analyze.py` output (overall, per question type, paired tests against BM25).
- `latency.jsonl`, `latency.py`: model load and query latency.
- `run.py`, `analyze.py`: harness and analysis.
