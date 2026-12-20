"""
Heading-tree (table of contents) constrained retrieval.

Opt-in. When a store was indexed with ``toc=True``, ``retrieve(..., toc=True)``
scores heading paths against the query, keeps the sections that the path
actually distinguishes, and runs BM25 inside those sections (and their
descendants). If no heading is discriminative, or the constrained search
returns nothing, the caller falls back to flat BM25.

No learned scorer. Heading IDF is computed over the heading paths of the
candidate documents, so a title shared by every section ("Installation")
does not outrank the one path that contains the query's distinctive word.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

__all__ = [
    "TocNode", "choose_section_ids", "matching_sections", "constrained_bm25",
    "TOC_K", "TOC_DOC_CAP", "TOC_SECTION_CAP",
]

TOC_K = 4
TOC_DOC_CAP = 50
TOC_SECTION_CAP = 64
#: Below this, the best heading matched only as shared boilerplate.
#: A term in 1 of 2 headings has IDF 0 under the BM25 IDF formula, so the
#: 0.1 overlap credit is the whole score. 0.05 keeps that case and still
#: rejects a heading that matched nothing.
_MIN_SCORE = 0.05


@dataclass(frozen=True)
class TocNode:
    section_id: str
    doc_path: str
    ordinal: int
    level: int
    heading: str
    path: str
    parent_id: str
    terms: frozenset


def choose_section_ids(
    nodes: list[TocNode], query_terms: list[str], k: int = TOC_K,
    df: dict[str, int] | None = None, n_nodes: int | None = None,
) -> list[str] | None:
    """Section ids to search inside, or None when the tree does not discriminate.

    None means the caller should run flat BM25. The result includes the
    chosen nodes and their descendants, capped at ``TOC_SECTION_CAP``.

    *df* / *n_nodes* are heading-term document frequencies over the whole
    tree. When omitted, frequencies are taken from *nodes* only.
    """
    q = set(query_terms)
    if not q or not nodes or k < 1:
        return None
    if df is None:
        counted: Counter[str] = Counter()
        for n in nodes:
            counted.update(n.terms)
        df = dict(counted)
        n_nodes = len(nodes)
    n_docs = n_nodes or len(nodes)
    scored: list[tuple[float, int, int, str, TocNode]] = []
    for n in nodes:
        score = 0.0
        for t in q:
            if t not in n.terms:
                continue
            n_t = df.get(t, 0)
            idf = math.log((n_docs - n_t + 0.5) / (n_t + 0.5)) if n_docs else 0.0
            if idf < 0:
                idf = 0.0
            score += idf + 0.1
        scored.append((score, -n.level, n.ordinal, n.section_id, n))
    scored.sort(key=lambda x: (-x[0], x[1], x[2], x[3]))
    best = scored[0][0]
    if best < _MIN_SCORE:
        return None
    # The top headings scored the same: the tree does not separate them.
    if len(scored) > 1 and best <= scored[1][0] + 1e-12:
        return None
    floor = max(_MIN_SCORE, best * 0.5)
    keep: list[TocNode] = []
    for score, _level, _ord, _sid, node in scored:
        if score < floor:
            break
        keep.append(node)
        if len(keep) >= k:
            break
    if not keep:
        return None
    return _expand(keep, nodes)[:TOC_SECTION_CAP]


def _expand(selected: list[TocNode], nodes: list[TocNode]) -> list[str]:
    children: dict[str, list[TocNode]] = {}
    for n in nodes:
        children.setdefault(n.parent_id, []).append(n)
    for kids in children.values():
        kids.sort(key=lambda n: (n.ordinal, n.section_id))
    out: list[str] = []
    seen: set[str] = set()
    queue = list(selected)
    while queue and len(out) < TOC_SECTION_CAP:
        n = queue.pop(0)
        if n.section_id in seen:
            continue
        seen.add(n.section_id)
        out.append(n.section_id)
        queue.extend(children.get(n.section_id, []))
    return out


def matching_sections(corpus, query: str, k: int = TOC_K) -> list[str] | None:
    """Section ids for *query*, or None when the tree should not constrain BM25."""
    from .synonyms import query_terms
    terms = query_terms(corpus, query)
    if not terms:
        return None
    rows = corpus.toc_scope(terms, doc_cap=TOC_DOC_CAP)
    if not rows:
        return None
    nodes = [TocNode(*row) for row in rows]
    df, total = corpus.toc_term_stats(terms)
    return choose_section_ids(nodes, terms, k=k, df=df, n_nodes=total)


def constrained_bm25(engine, query: str, limit: int, k: int = TOC_K):
    """BM25 inside the sections :func:`matching_sections` picks.

    Returns None when the caller should use flat BM25 (no discriminative
    heading, or the constrained search matched nothing). A short constrained
    list is padded with flat BM25 hits so ``limit`` results still come back.
    Constrained hits are tagged ``provenance="toc"``; padded hits keep
    ``bm25``.
    """
    if limit <= 0:
        return []
    from .synonyms import query_terms
    terms = query_terms(engine.corpus, query)
    chosen = matching_sections(engine.corpus, query, k=k)
    if not chosen:
        return None
    ranked = engine.corpus.search_bm25(terms, limit=limit, section_ids=chosen)
    hits = engine._bm25.materialize(ranked, provenance="toc")
    if not hits:
        return None
    if len(hits) >= limit:
        return hits[:limit]
    seen = {h.chunk_id for h in hits}
    for h in engine._bm25.search(query, limit=limit):
        if h.chunk_id not in seen:
            hits.append(h)
            seen.add(h.chunk_id)
        if len(hits) >= limit:
            break
    return hits
