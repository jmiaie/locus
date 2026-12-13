"""
Reciprocal Rank Fusion — combines multiple ranked lists deterministically.
Cormack et al. 2009: score = sum(weight_i / (k + rank)) across all lists.

Weights default to 1.0 (standard RRF). Pass per-list weights to favour
one retrieval signal over another (e.g. KG-first vs BM25-first routing).
"""

from dataclasses import replace
from typing import Optional
from .bm25 import ScoredChunk

RRF_K = 60


def rrf_fuse(
    ranked_lists: list[list[ScoredChunk]],
    weights: Optional[list[float]] = None,
    k: int = RRF_K,
    limit: int = 10,
    score_from: Optional[int] = None,
    composite: bool = False,
) -> list[ScoredChunk]:
    """
    Fuse ranked lists via weighted RRF. Deduplicates by chunk_id.
    The highest-scoring original ScoredChunk is kept for each id.

    Args:
        ranked_lists: One list per retrieval signal.
        weights:      Per-list multipliers (default 1.0 each).
        k:            RRF constant (default 60).
        limit:        Max results to return.
        score_from:   Index of the list whose score each result keeps when
                      it appears there (e.g. 0 for the BM25 pool).  Signals
                      score on different scales (BM25 is unbounded, recency
                      is 0..1), so the largest raw score is not comparable
                      across lists.  ``None`` keeps the old rule: the
                      highest raw score wins.
        composite:    Label each result with every list that ranked it, in
                      list order, joined by ``+`` (e.g. ``bm25+recency``),
                      instead of the provenance of the kept chunk only.
    """
    if weights is None:
        weights = [1.0] * len(ranked_lists)

    best: dict[str, ScoredChunk] = {}
    rrf: dict[str, float] = {}

    for ranked, weight in zip(ranked_lists, weights):
        for rank, chunk in enumerate(ranked):
            cid = chunk.chunk_id
            rrf[cid] = rrf.get(cid, 0.0) + weight / (k + rank + 1)
            if cid not in best or chunk.score > best[cid].score:
                best[cid] = chunk

    # Ties broken by chunk_id so the order never depends on input/hash order.
    if score_from is not None and 0 <= score_from < len(ranked_lists):
        for chunk in ranked_lists[score_from]:
            best[chunk.chunk_id] = chunk
    labels: dict[str, list[str]] = {}
    if composite:
        for ranked, weight in zip(ranked_lists, weights):
            if weight <= 0:
                continue
            for chunk in ranked:
                tags = labels.setdefault(chunk.chunk_id, [])
                for part in chunk.provenance.split("+"):
                    if part and part not in tags:
                        tags.append(part)

    # Ties broken by chunk_id so the order never depends on input/hash order.
    fused = sorted(rrf.items(), key=lambda x: (-x[1], x[0]))[:limit]
    out = []
    for cid, _ in fused:
        if cid not in best:
            continue
        chunk = best[cid]
        if composite and labels.get(cid):
            label = "+".join(labels[cid])
            if label != chunk.provenance:
                chunk = replace(chunk, provenance=label)
        out.append(chunk)
    return out
