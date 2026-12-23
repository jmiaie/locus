"""
BM25 retriever — first-stage lexical retrieval.

Scoring is delegated to the corpus index backend:

* ``fts5``   — SQLite FTS5 ``bm25()`` (C implementation, inverted index)
* ``legacy`` — pure-Python BM25 over the ``term_index`` table

Both use Okapi BM25 with k1=1.2, b=0.75 and FTS5's IDF
(``log((N - n + 0.5) / (n + 0.5))``, floored at 1e-6), computed per chunk.
Results are ordered by score descending, then index order (chunk rowid), so
the output is fully deterministic.  Searching never writes to the store.
"""

import logging
from dataclasses import dataclass, field

from ..memory.corpus import BM25_B, BM25_K1, Corpus, tokenize  # noqa: F401  (re-export)

logger = logging.getLogger(__name__)

# Kept for backwards compatibility with code that imported these names.
K1 = BM25_K1
B = BM25_B
DELTA = 0.0


@dataclass
class ScoredChunk:
    chunk_id: str
    doc_path: str
    score: float
    content: str
    provenance: str
    entities: list[str] = field(default_factory=list)
    #: Parent retrieval only: the matched child passages inside ``content``,
    #: best first: ``[{"chunk_id", "start", "end", "score"}]`` (character offsets).
    spans: list[dict] = field(default_factory=list)
    #: Where the text came from, set by :meth:`LocusEngine.retrieve`: path, line
    #: range and SHA-256 of the *indexed version* of the source file (see
    #: :meth:`locus.memory.corpus.Corpus.citations`).  Not part of equality.
    citation: dict | None = field(default=None, compare=False)


class BM25Retriever:
    def __init__(self, corpus: Corpus):
        self.corpus = corpus

    def search(
        self, query: str, limit: int = 10, expansion: str | None = None, rm3=None,
        section_ids: list[str] | None = None,
    ) -> list[ScoredChunk]:
        """Top *limit* chunks for *query*.

        expansion: ``None`` (plain BM25) or ``"rm3"`` (pseudo-relevance
        feedback, see :mod:`locus.retrieval.prf`; *rm3* holds its options).

        section_ids: restrict plain BM25 to those parent sections (ToC).
        Ignored for RM3, which builds its own candidate pool. ``None`` is
        the whole index.
        """
        if limit <= 0:
            return []
        if expansion is None:
            from .synonyms import tiered_bm25
            terms = self.corpus.analyze(query)
            # Synonyms of query words the corpus never uses; None when none apply.
            ranked = tiered_bm25(self.corpus, query, limit, section_ids)
            if ranked is None:
                if not terms:
                    return []
                ranked = self.corpus.search_bm25(terms, limit=limit, section_ids=section_ids)
            provenance = "toc" if section_ids is not None else "bm25"
        elif expansion == "rm3":
            from .prf import rm3_search
            ranked = rm3_search(self.corpus, query, limit, rm3)
            provenance = "bm25+rm3"
        else:
            raise ValueError(f"Unknown expansion {expansion!r}; use None or 'rm3'")
        return self.materialize(ranked, provenance)

    def materialize(self, ranked: list[tuple[str, float]], provenance: str = "bm25") -> list[ScoredChunk]:
        if not ranked:
            return []
        chunks_map = self.corpus.get_chunks_batch([cid for cid, _ in ranked])
        results: list[ScoredChunk] = []
        for chunk_id, score in ranked:
            chunk = chunks_map.get(chunk_id)
            if chunk:
                results.append(
                    ScoredChunk(
                        chunk_id=chunk_id,
                        doc_path=chunk.doc_path,
                        score=score,
                        content=chunk.content,
                        provenance=provenance,
                        entities=chunk.metadata.get("entities", []),
                    )
                )
        return results
