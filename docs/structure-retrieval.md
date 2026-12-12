# Opt-in structure retrieval

Three retrieval options for queries where flat BM25 is weak: a chunk that does not repeat its own heading, a section that looks like its neighbours, or a follow-up fact that shares an identifier with the first hit rather than the question's words. All three are off unless you turn them on. The default index and the default `retrieve()` path are the ones behind the published LongMemEval-S numbers (R@5 0.977, MRR@10 0.911, 2.3 ms/query). Those headline numbers were not re-measured here. LongMemEval-S is not in this repository, and the default path was not modified.

Measured on this VM on 2026-12-01 (Python 3.12.3). Latencies are from that machine and are only a rough guide. Quality figures below are the script output, not rounded marketing numbers.

## What they do

**Contextual BM25** (`LocusEngine(contextual=True)`, `locus index --contextual`). At index time each chunk gets a short extractive line — document title (frontmatter `title`, otherwise the file stem), heading path, and an ISO date from frontmatter — prepended to the text that BM25 indexes. The chunk text returned to you is still the original passage. The line is deterministic. Pass `context_hook` (or `locus index --context-llm`) to append one extra sentence from a caller-provided OpenAI-compatible client. The hook is not called unless you pass it, and a hook that raises keeps the extractive line. Turning the flag on clears checksums so the next `index()` rebuilds.

**Heading-tree retrieval** (`locus index --toc`, then `retrieve(..., toc=True)` or `locus retrieve --toc`). Indexing stores each heading path. At query time the paths are scored with heading-level IDF, so a title that every section shares ("Installation") does not beat the one path that contains the query's distinctive word. BM25 then runs inside the chosen sections and their descendants. If no heading separates the sections, or the constrained search returns nothing, the result is flat BM25. `LocusEngine(toc=True)` both builds the tree and makes `retrieve` use it; `toc=False` on a call forces the flat path. Building the tree does not by itself change flat BM25. There is no trained scorer.

**Retrieve-then-read** (`engine.retrieve_read`, MCP tool `locus_retrieve_read`, `locus retrieve --read`). Calls `retrieve` up to `max_steps` times (clamped to 8) and fuses the lists with RRF, so the original query is never dropped. With no model, the only refinement is an identifier-like token found in the passages and absent from the question (`AB-41`, `ZX-9`). Pass `llm(question, hits) -> str | None` to replace that heuristic. The MCP tool's `llm: true` uses `OPENROUTER_API_KEY` or `OPENAI_API_KEY` and returns an error if neither is set. It does not call a model when `llm` is omitted.

```python
engine = LocusEngine(".locus", contextual=True)   # index-time prefix
engine.index("docs/")
engine = LocusEngine(".locus")
engine.set_index_options(toc=True)                # build the tree; retrieve stays flat
engine.index("docs/")
engine.retrieve("linux license key", toc=True)    # BM25 inside the Linux section
engine.retrieve_read("What protocol does Project Orion use now?", max_steps=3)
```

```bash
locus index docs/ --contextual --toc
locus retrieve "linux license key" --toc
locus retrieve "What protocol does Project Orion use now?" --read --read-steps 3
```

## Default harness, before and after

`python benchmarks/run.py --no-latency` on the engineering wiki (113 queries, seed 42). Every ablation and baseline quality field matched the pre-change run exactly. `bm25_only` (the default) was R@1 0.5841, R@3 0.8319, R@5 0.9204, MRR 0.7233. Average query time was 0.37 ms before and 0.41 ms after, which is run-to-run noise on a sub-millisecond measurement. The same default row from `benchmarks/structure_eval.py` is R@5 0.9204, MRR 0.7233, 0.39 ms/query.

The benchmarks README and the README smoke-test table used to report default wiki R@5 1.000. That figure is the 2026-10-20 run. It does not reproduce; both tables now use this remeasurement (default R@5 0.9204). `benchmarks/published/2026-10-20/repeat_summary.json` still stores that day's R@5 1.0 as an archive of the run, not as the current score.

Same wiki, same 113 queries, with each option turned on (`benchmarks/structure_eval.py`):

| Config | R@1 | R@3 | R@5 | MRR | ms/query |
|---|---|---|---|---|---|
| default | 0.5841 | 0.8319 | 0.9204 | 0.7233 | 0.44 |
| `contextual=True` | 0.5841 | 0.8319 | 0.9027 | 0.7193 | 0.39 |
| `toc=True` | 0.5841 | 0.823 | 0.9115 | 0.7204 | 0.98 |
| `retrieve_read` (max_steps 3) | 0.5841 | 0.8319 | 0.9204 | 0.7233 | 0.40 |

On this wiki the contextual prefix and the heading constraint are slightly worse, and the read loop matches the default because those questions do not contain the identifier pattern the heuristic follows. That is why none of the three is the default.

## Look-alike sections

Eight product manuals. Each product name appears only in an ancestor heading (`## Linux` then `### Installation`). The Installation chunk's own text does not contain the product, and the file stem (`part-09.md`) does not either. Eight distractor sections are indexed first, so a tie on "license" / "key" returns those and not the target. Eight queries, one per target product (`linux license key`, …). Script: `benchmarks/structure_eval.py`.

| Config | R@1 | R@5 | MRR | ms/query |
|---|---|---|---|---|
| default | 1.0 | 1.0 | 1.0 | 0.36 |
| `contextual=True` | 1.0 | 1.0 | 1.0 | 0.48 |
| `retrieve(..., toc=True)` | 1.0 | 1.0 | 1.0 | 1.28 |

Flat `retrieve()` on the store that had the heading tree indexed matched the default ranking on all 8 queries. n=8, one synthetic generator, no confidence interval.

The default row was 0.0 on all three measures until 2026-12-12. In this set `# Catalog` and `## Linux` have no text of their own, and since then a heading with no text is joined to the section under it instead of becoming a chunk of its own, so the product name is in the Installation chunk (see the changelog). A manual whose product heading has an intro paragraph still needs `contextual=True` or `toc=True` for this kind of question.

## Identifier hop

Five questions of the form "What authentication protocol does Project Orion use now?". The project page names the old code (`AB-41`). A separate catalogue page says that code was retired and names the replacement (`Q-41`). Ten distractor pages share "authentication protocol" with the question and do not mention the code. The catalogue page is the expected document. `benchmarks/structure_eval.py`, `max_steps=3`, no LLM.

| Config | R@1 | R@3 | R@5 | MRR | ms/query |
|---|---|---|---|---|---|
| default | 0.0 | 0.0 | 0.0 | 0.0 | 0.36 |
| `retrieve_read` | 0.0 | 0.2 | 1.0 | 0.2367 | 0.56 |

The replacement page is in the top 5 for all 5 questions. It is not rank 1. RRF keeps the original query's hits, and the project page also matches the follow-up code, so the catalogue page does not overtake it. n=5, synthetic, no confidence interval. The heuristic does not paraphrase. A question whose answer uses different words and no shared identifier still needs the optional `llm` callable, which was not run here.

## BRIGHT pony

[BRIGHT](https://huggingface.co/datasets/xlangai/BRIGHT) pony split: 7,894 document rows, 112 queries. 7,839 documents were indexed, as 7,840 chunks (55 source rows were shorter than the chunker's minimum). Documents were written to markdown paths derived from their ids, so a contextual prefix contains the section name that is already in the id. 380 heading nodes were stored. Relevance is binary. R@5 means any gold id in the top 5. nDCG@10 uses binary gains. `excluded_ids` are removed from the list. Cache cleared between queries. Script: `benchmarks/bright_pony.py` (needs `pyarrow` only to read the parquet; not a Locus dependency).

| Config | R@5 | MRR@10 | nDCG@10 | ms/query |
|---|---|---|---|---|
| default | 0.0982 | 0.0594 | 0.0222 | 7.81 |
| `contextual=True` | 0.0982 | 0.0555 | 0.0206 | 8.21 |
| `toc=True` | 0.0268 | 0.0191 | 0.0105 | 17.74 |
| `retrieve_read` (max_steps 2) | 0.0893 | 0.0568 | 0.0213 | 7.58 |

Query time above is one run; a second run on the same machine kept the quality figures and moved the milliseconds by a few tenths. Flat BM25 is already weak here: about 11 of 112 queries have any gold document in the top 5. The contextual prefix does not change R@5 and trims MRR a little. The heading constraint makes it worse, because most of these documents are short code fragments and a heading match throws away the rest of the corpus. The read loop also does not help: the questions are programming problems, not identifier hops, and a second query fused by RRF slightly lowers R@5. None of the options is a BRIGHT result, and none of them is turned on by default.

The other BRIGHT domains were not run. Leetcode documents alone are about 210 MB of parquet; pony is the split that fits a short offline run.
