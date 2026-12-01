"""BRIGHT pony split, lexical only.

Not part of the default harness and not a package dependency. Needs the
public BRIGHT parquet files and ``pyarrow`` (to read them). Nothing here is
imported by Locus.

    pip install pyarrow
    # documents/pony-*.parquet and examples/pony-*.parquet from
    # https://huggingface.co/datasets/xlangai/BRIGHT
    python benchmarks/bright_pony.py --documents pony-docs.parquet --examples pony-examples.parquet

Each BRIGHT document becomes one markdown file whose path is the document id
with a ``.md`` suffix. The contextual prefix therefore includes that file
stem, and the id already contains the section name. Queries are the pony
examples. ``excluded_ids`` are dropped from the ranked list. Relevance is
binary. R@5 is 1 when any gold id is in the top 5. nDCG@10 uses binary gains.
The query cache is cleared between queries.

This is not the official BRIGHT leaderboard. That leaderboard scores a
reasoning model. This script scores Locus BM25 and the opt-in structure flags.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _as_md(doc_id: str) -> str:
    if doc_id.endswith(".txt"):
        return doc_id[:-4] + ".md"
    return doc_id + ".md"


def _ndcg(ranked: list[str], gold: set[str], k: int = 10) -> float:
    rels = [1.0 if d in gold else 0.0 for d in ranked[:k]]
    dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rels))
    ideal = sum(1.0 / math.log2(i + 2) for i in range(min(k, len(gold))))
    return dcg / ideal if ideal else 0.0


def _score(engine, examples, retrieve) -> dict:
    hit = mrr = nd = 0.0
    n = 0
    elapsed = []
    for ex in examples:
        gold = {_as_md(g) for g in ex["gold_ids"] if g and g != "N/A"}
        if not gold:
            continue
        excluded = {_as_md(g) for g in (ex["excluded_ids"] or []) if g and g != "N/A"}
        engine._query_cache.clear()
        t0 = time.perf_counter()
        hits = retrieve(ex["query"])
        elapsed.append((time.perf_counter() - t0) * 1000)
        ranked: list[str] = []
        for hit_row in hits:
            if hit_row.doc_path in excluded or hit_row.doc_path in ranked:
                continue
            ranked.append(hit_row.doc_path)
        n += 1
        if gold.intersection(ranked[:5]):
            hit += 1
        for rank, doc in enumerate(ranked[:10], start=1):
            if doc in gold:
                mrr += 1.0 / rank
                break
        nd += _ndcg(ranked, gold, 10)
    return {
        "n": n,
        "R@5": round(hit / n, 4),
        "MRR@10": round(mrr / n, 4),
        "nDCG@10": round(nd / n, 4),
        "ms_per_query": round(sum(elapsed) / n, 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", required=True)
    parser.add_argument("--examples", required=True)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    try:
        import pyarrow.parquet as pq
    except ImportError:
        raise SystemExit("pyarrow is required to read BRIGHT parquet (pip install pyarrow). It is not a Locus dependency.")

    from locus.core import LocusEngine

    documents = pq.read_table(args.documents).to_pylist()
    examples = pq.read_table(args.examples).to_pylist()
    report: dict = {
        "split": "BRIGHT pony",
        "documents_in_parquet": len(documents),
        "queries": len(examples),
        "configs": {},
    }
    with tempfile.TemporaryDirectory(prefix="locus_bright_") as tmp_name:
        tmp = Path(tmp_name)
        docs = tmp / "docs"
        for row in documents:
            path = docs / _as_md(row["id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(row["content"] or "", encoding="utf-8")

        def add(name, kwargs, retrieve):
            engine = LocusEngine(store_path=tmp / name, **kwargs)
            info = engine.index(docs)
            metrics = _score(engine, examples, retrieve(engine))
            report["configs"][name] = {
                "indexed_docs": engine.corpus.doc_count(),
                "chunks_added": info["chunks"],
                **metrics,
            }

        add("default", {}, lambda e: (lambda q: e.retrieve(q, limit=10)))
        add("contextual", {"contextual": True}, lambda e: (lambda q: e.retrieve(q, limit=10)))
        add("toc", {"toc": True}, lambda e: (lambda q: e.retrieve(q, limit=10, toc=True)))
        # Same default index as `default`; a second store keeps the runs independent.
        add("retrieve_read", {}, lambda e: (lambda q: e.retrieve_read(q, limit=10, max_steps=2).chunks))

    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
