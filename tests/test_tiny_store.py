"""Tiny stores (fewer than 3 documents): sensible BM25 scores and composite provenance.

Regression for the 2026-12 audit: in a 1-document, 2-chunk store FTS5's IDF
``log((N - n + 0.5) / (n + 0.5))`` is zero or negative for every term, so it
was floored at 1e-6.  Hybrid fusion then kept the largest raw score across
signals, so the BM25 match came back as ``provenance="recency"`` with score
1.0 while the other matching chunk showed 4.3e-6.
"""
import math
import re

import pytest

from locus.core import LocusEngine, _recency_damping
from locus.dense import DenseReranker
from locus.memory.corpus import TINY_CORPUS_DOCS, bm25_idf
from locus.retrieval.bm25 import ScoredChunk
from locus.retrieval.fusion import rrf_fuse

NOTE = (
    "---\ndate: 2026-12-01\ntags: [cache]\n---\n"
    "# Production\n\nThe eviction policy uses LRU with a 512 MB cache ceiling.\n\n"
    "## Benchmarks\n\nThroughput reached 40k requests per second on a warm cache.\n"
)


@pytest.fixture(params=["fts5", "legacy"])
def one_doc(tmp_path, request):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "cache.md").write_text(NOTE)
    eng = LocusEngine(store_path=tmp_path / ".locus", index_backend=request.param)
    eng.index(d)
    assert eng.corpus.doc_count() == 1 and eng.corpus.chunk_count() == 2
    return eng


@pytest.mark.parametrize("mode", ["bm25", "hybrid"])
def test_exact_bm25_hits_keep_sensible_scores(one_doc, mode):
    res = one_doc.retrieve("eviction LRU cache", mode=mode, use_cache=False)
    assert len(res) == 2
    top, other = res
    assert "eviction" in top.content
    # Both chunks match "cache"; the top one also matches "eviction" and "LRU".
    assert top.score > other.score > 0.01
    assert top.score / other.score < 100  # no 1.0 vs 4.3e-6 cliff
    for r in res:
        assert r.provenance.split("+")[0] == "bm25"


def test_hybrid_reports_composite_provenance(one_doc):
    res = one_doc.retrieve("eviction LRU cache", mode="hybrid", use_cache=False)
    assert res[0].provenance == "bm25+recency"  # was "recency" alone
    bm25 = {c.chunk_id: c.score for c in one_doc.retrieve("eviction LRU cache", mode="bm25", use_cache=False)}
    for r in res:  # hybrid keeps the BM25 score instead of recency's 0..1 value
        assert r.score == pytest.approx(bm25[r.chunk_id])


def test_dense_rerank_on_tiny_store_keeps_bm25_in_provenance(one_doc):
    vocab = ["eviction", "lru", "cache", "throughput"]

    def enc(texts):
        return [[float(re.findall(r"\w+", t.lower()).count(w)) for w in vocab] + [0.01] for t in texts]

    one_doc.reranker = DenseReranker(encoder=enc)
    for mode in ("bm25", "hybrid"):
        res = one_doc.retrieve("eviction LRU cache", mode=mode, use_cache=False)
        assert res and all(r.provenance.startswith("bm25") and r.provenance.endswith("+dense") for r in res)
        assert all(r.score > 0 for r in res)
    hybrid = one_doc.retrieve("eviction LRU cache", mode="hybrid", use_cache=False)
    assert "recency" in hybrid[0].provenance.split("+")


def test_tiny_idf_is_positive_and_normal_idf_unchanged():
    assert bm25_idf(2, 1) == 1e-6  # FTS5 floor
    assert bm25_idf(2, 1, tiny=True) > 0.2
    assert bm25_idf(2, 2, tiny=True) > 0
    assert bm25_idf(1000, 10) == pytest.approx(math.log(990.5 / 10.5))


def test_three_documents_use_fts5_scores_unchanged(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    for i in range(TINY_CORPUS_DOCS):
        (d / f"n{i}.md").write_text(f"# Note {i}\n\nThe pump valve {i} was replaced.\n")
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(d)
    assert not eng.corpus.is_tiny()
    fts = eng.corpus._search_fts5(eng.corpus.analyze("valve"), 10)
    assert eng.corpus.search_bm25(eng.corpus.analyze("valve"), 10) == fts


def test_recency_damping():
    assert _recency_damping(1) == pytest.approx(1 / 3)
    assert _recency_damping(2) == pytest.approx(2 / 3)
    assert _recency_damping(3) == 1.0
    assert _recency_damping(0) == pytest.approx(1 / 3)


def test_rrf_fuse_default_behaviour_is_unchanged():
    a = ScoredChunk("c1", "d", 0.5, "", "bm25")
    b = ScoredChunk("c1", "d", 1.0, "", "recency")
    (only,) = rrf_fuse([[a], [b]])
    assert only.provenance == "recency" and only.score == 1.0  # old callers (cluster, agentic) keep this
    (only,) = rrf_fuse([[a], [b]], score_from=0, composite=True)
    assert only.provenance == "bm25+recency" and only.score == 0.5
    (only,) = rrf_fuse([[a], [b]], weights=[1.0, 0.0], score_from=0, composite=True)
    assert only.provenance == "bm25"  # a zero-weight list did not contribute


def test_repeated_query_terms_count_on_both_backends(tmp_path):
    scores = {}
    for backend in ("fts5", "legacy"):
        d = tmp_path / backend
        d.mkdir()
        (d / "cache.md").write_text(NOTE)
        eng = LocusEngine(store_path=d / ".locus", index_backend=backend)
        eng.index(d / "cache.md")
        once = eng.retrieve("cache eviction", mode="bm25", use_cache=False)[0].score
        twice = eng.retrieve("cache cache eviction", mode="bm25", use_cache=False)[0].score
        assert twice > once  # the repeated term counts again (Copilot review on #57)
        scores[backend] = twice
    assert scores["fts5"] == pytest.approx(scores["legacy"], rel=1e-6)
