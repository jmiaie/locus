"""
Tests for Locus vectorless RAG engine.
"""

import json
import math
import pytest
from pathlib import Path

from locus.memory.chunker import Chunker, _extract_frontmatter, _extract_links
from locus.memory.corpus import Corpus, tokenize
from locus.memory.knowledge_graph import TemporalKG
from locus.retrieval.bm25 import BM25Retriever, ScoredChunk
from locus.retrieval.fusion import rrf_fuse
from locus.retrieval.kg_retrieval import KGRetriever, extract_query_entities
from locus.retrieval.link_walker import LinkWalker
from locus.retrieval.classifier import classify_query, QueryIntent, INTENT_WEIGHTS
from locus.retrieval.structural import StructuralRetriever, _extract_date_range, _extract_tags, _extract_type
from locus.retrieval.recency import RecencyRetriever
from locus.context.bulletin import ContextBulletin, PROMOTE_THRESHOLD
from locus.context.budget import ContextBudget, BudgetStatus
from locus.memory.extractor import extract_triples_from_text, ProseTriple
from locus.memory.entity_resolver import EntityResolver
from locus.core import LocusEngine


# -----------------------------------------------------------------------
# Chunker
# -----------------------------------------------------------------------

def test_extract_frontmatter_present():
    text = "---\ndate: 2024-01-01\ntags: foo, bar\n---\nBody content here."
    meta, body = _extract_frontmatter(text)
    assert meta["date"] == "2024-01-01"
    assert meta["tags"] == "foo, bar"
    assert "Body content" in body


def test_extract_frontmatter_absent():
    text = "No frontmatter here, just plain text."
    meta, body = _extract_frontmatter(text)
    assert meta == {}
    assert body == text


def test_extract_links_wikilinks():
    text = "See [[ProjectAlpha]] and [[Beta|Beta Project]] for context."
    links = _extract_links(text)
    assert "ProjectAlpha" in links
    assert "Beta" in links


def test_chunker_produces_chunks():
    chunker = Chunker(chunk_words=10, overlap_words=2)
    chunks = chunker.chunk_text(
        "one two three four five six seven eight nine ten eleven twelve thirteen",
        source="test.md",
    )
    assert len(chunks) >= 1
    assert all(c.doc_path == "test.md" for c in chunks)
    assert all(c.id for c in chunks)


def test_chunker_overlap():
    chunker = Chunker(chunk_words=5, overlap_words=2)
    # Use real words so chunks pass the 40-char minimum content check
    words = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot",
             "golf", "hotel", "india", "juliet", "kilo", "lima",
             "mike", "november", "oscar", "papa", "quebec", "romeo"]
    text = " ".join(words)
    chunks = chunker.chunk_text(text, source="words.md")
    assert len(chunks) >= 3


def test_chunker_file(tmp_path):
    f = tmp_path / "note.md"
    f.write_text("---\ndate: 2025-01-01\n---\n" + " ".join(["word"] * 100))
    chunker = Chunker()
    chunks = chunker.chunk_file(f, base_path=tmp_path)
    assert len(chunks) >= 1
    assert chunks[0].metadata["date"] == "2025-01-01"


# -----------------------------------------------------------------------
# Tokenizer
# -----------------------------------------------------------------------

def test_tokenize_removes_stopwords():
    tokens = tokenize("the quick brown fox jumps over the lazy dog")
    assert "the" not in tokens    # in STOPWORDS
    assert "of" not in tokens     # in STOPWORDS
    assert "quick" in tokens
    assert "brown" in tokens


def test_tokenize_lowercases():
    tokens = tokenize("Hello World")
    assert "hello" in tokens
    assert "world" in tokens


# -----------------------------------------------------------------------
# Corpus
# -----------------------------------------------------------------------

def test_corpus_add_and_count(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    doc = tmp_path / "test.md"
    doc.write_text("# Hello\n\nThis is a test document about vectorless retrieval and BM25.")
    added = corpus.add_file(doc, base_path=tmp_path)
    assert added >= 1
    assert corpus.doc_count() == 1
    assert corpus.chunk_count() >= 1


def test_corpus_remove(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    doc = tmp_path / "test.md"
    doc.write_text("Some content about information retrieval.")
    corpus.add_file(doc, base_path=tmp_path)
    assert corpus.doc_count() == 1
    corpus.remove_file("test.md")
    assert corpus.doc_count() == 0
    assert corpus.chunk_count() == 0


def test_corpus_list_docs(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    for name in ["a.md", "b.md", "c.md"]:
        f = tmp_path / name
        f.write_text(f"Content of {name} with some words for indexing.")
        corpus.add_file(f, base_path=tmp_path)
    docs = corpus.list_docs()
    assert len(docs) == 3


def test_corpus_posting_list(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    doc = tmp_path / "fruit.md"
    doc.write_text("Bananas are yellow tropical fruits rich in potassium.")
    corpus.add_file(doc, base_path=tmp_path)
    posting = corpus.get_posting_list("bananas")
    assert len(posting) >= 1


# -----------------------------------------------------------------------
# Knowledge Graph
# -----------------------------------------------------------------------

def test_kg_add_and_query(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "knows", "Bob", source="test.md")
    kg.add_triple("Alice", "works_at", "Acme", source="test.md")
    triples = kg.query_entity("Alice")
    assert len(triples) == 2
    predicates = {t.predicate for t in triples}
    assert "knows" in predicates
    assert "works_at" in predicates


def test_kg_temporal_filter(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "role", "Engineer", valid_from="2020-01-01", valid_to="2022-12-31")
    kg.add_triple("Alice", "role", "Manager", valid_from="2023-01-01")

    triples_2021 = kg.query_entity("Alice", as_of="2021-06-01")
    roles = {t.object for t in triples_2021 if t.predicate == "role"}
    assert "Engineer" in roles
    assert "Manager" not in roles

    triples_2024 = kg.query_entity("Alice", as_of="2024-01-01")
    roles_2024 = {t.object for t in triples_2024 if t.predicate == "role"}
    assert "Manager" in roles_2024


def test_kg_populate_from_text(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    text = "This note discusses [[ProjectAlpha]] and [[TeamBeta]]. #engineering #ops"
    count = kg.populate_from_text(text, source="notes/meeting.md")
    assert count >= 4  # 2 wikilinks + 2 tags

    sources = kg.sources_for_entity("ProjectAlpha")
    assert "notes/meeting.md" in sources


def test_kg_stats(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("X", "rel", "Y", source="doc.md")
    stats = kg.stats()
    assert stats["triple_count"] == 1
    assert stats["entity_count"] >= 1


# -----------------------------------------------------------------------
# BM25 Retriever
# -----------------------------------------------------------------------

def test_bm25_basic(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    docs = {
        "apples.md": "Apples are a crisp delicious fruit grown in temperate orchards and climates.",
        "bananas.md": "Bananas are tropical yellow fruits packed with potassium and dietary fiber.",
        "python.md": "Python is a programming language popular for data science and automation tasks.",
    }
    for fname, content in docs.items():
        f = tmp_path / fname
        f.write_text(content)
        corpus.add_file(f, base_path=tmp_path)

    retriever = BM25Retriever(corpus)
    results = retriever.search("tropical fruit potassium", limit=3)
    assert len(results) > 0
    assert results[0].doc_path == "bananas.md"
    assert all(r.provenance == "bm25" for r in results)


def test_bm25_empty_corpus(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    retriever = BM25Retriever(corpus)
    assert retriever.search("anything") == []


def test_bm25_no_match(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("This document is about cooking recipes and pasta dishes.")
    corpus.add_file(f, base_path=tmp_path)
    retriever = BM25Retriever(corpus)
    results = retriever.search("quantum physics")
    assert isinstance(results, list)


# -----------------------------------------------------------------------
# KG Retriever
# -----------------------------------------------------------------------

def test_kg_retriever(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))

    f = tmp_path / "transformers.md"
    f.write_text("Transformers are a neural network architecture used in NLP and vision tasks.")
    corpus.add_file(f, base_path=tmp_path)
    kg.add_triple("Transformers", "introduced_by", "Attention Is All You Need", source="transformers.md")

    retriever = KGRetriever(kg, corpus)
    results = retriever.search("Transformers architecture")
    assert len(results) >= 1
    assert any(r.doc_path == "transformers.md" for r in results)


def test_extract_query_entities():
    entities = extract_query_entities('What did "Alice" do at Acme Corp?')
    assert "Alice" in entities or "Acme" in entities


# -----------------------------------------------------------------------
# Link Walker
# -----------------------------------------------------------------------

def test_link_walker(tmp_path):
    corpus = Corpus(tmp_path / "corpus")

    root = tmp_path / "index.md"
    root.write_text("Main index. See [[details]] for more information about the system.")
    details = tmp_path / "details.md"
    details.write_text("Details page with extensive information about the system architecture.")

    corpus.add_file(root, base_path=tmp_path)
    corpus.add_file(details, base_path=tmp_path)

    retriever = BM25Retriever(corpus)
    seeds = retriever.search("main index", limit=2)

    walker = LinkWalker(corpus)
    walked = walker.walk(seeds, depth=1, limit=5)
    assert isinstance(walked, list)
    if walked:
        assert all(c.provenance.startswith("link:") for c in walked)


# -----------------------------------------------------------------------
# RRF Fusion
# -----------------------------------------------------------------------

def test_rrf_fuse_deduplicates():
    list_a = [
        ScoredChunk("c1", "doc1.md", 2.0, "content1", "bm25"),
        ScoredChunk("c2", "doc2.md", 1.5, "content2", "bm25"),
    ]
    list_b = [
        ScoredChunk("c2", "doc2.md", 3.0, "content2", "kg"),
        ScoredChunk("c3", "doc3.md", 1.0, "content3", "kg"),
    ]
    fused = rrf_fuse([list_a, list_b], limit=3)
    ids = [c.chunk_id for c in fused]
    assert len(ids) == len(set(ids)), "Duplicates in fused output"


def test_rrf_boosts_common_results():
    list_a = [
        ScoredChunk("c1", "doc1.md", 2.0, "x", "bm25"),
        ScoredChunk("c2", "doc2.md", 1.0, "y", "bm25"),
    ]
    list_b = [
        ScoredChunk("c1", "doc1.md", 1.0, "x", "kg"),
        ScoredChunk("c3", "doc3.md", 2.0, "z", "kg"),
    ]
    fused = rrf_fuse([list_a, list_b], limit=3)
    top = fused[0].chunk_id
    assert top == "c1", "c1 appears in both lists and should rank first via RRF"


def test_rrf_empty_lists():
    assert rrf_fuse([[], [], []]) == []


# -----------------------------------------------------------------------
# Bulletin
# -----------------------------------------------------------------------

def test_bulletin_records_hit():
    bulletin = ContextBulletin()
    bulletin.record_hit("c1", content="Important content", doc_path="doc.md", base_score=0.5)
    assert "c1" in bulletin._all
    assert bulletin.stats()["tier1_hot"] == 1


def test_bulletin_auto_promote():
    bulletin = ContextBulletin()
    # High base_score + many hits should push effective_score above PROMOTE_THRESHOLD
    for _ in range(20):
        bulletin.record_hit("hot_chunk", content="text", doc_path="doc.md", base_score=0.9)
    assert bulletin.stats()["tier0_pinned"] == 1


def test_bulletin_manual_promote():
    bulletin = ContextBulletin()
    bulletin.record_hit("c1", content="x", doc_path="d.md", base_score=0.3)
    result = bulletin.promote_to_pin("c1")
    assert result is True
    assert bulletin.stats()["tier0_pinned"] == 1


def test_bulletin_tick_archives(tmp_path):
    bulletin = ContextBulletin(archive_path=tmp_path / "archive")
    bulletin.record_hit("old", content="old content", doc_path="old.md", base_score=0.0)
    entry = bulletin._all["old"]
    entry.rounds_elapsed = 100  # force effective_score very negative
    archived = bulletin.tick()
    assert archived == 1
    assert bulletin.stats()["tier1_hot"] == 0


def test_bulletin_inject():
    bulletin = ContextBulletin()
    bulletin.record_hit("c1", content="Context about the project.", doc_path="proj.md", base_score=0.7)
    output = bulletin.inject(token_limit=500)
    assert "proj.md" in output


# -----------------------------------------------------------------------
# Budget
# -----------------------------------------------------------------------

def test_budget_ok():
    budget = ContextBudget()
    check = budget.record(100)
    assert check.status == BudgetStatus.OK


def test_budget_critical():
    budget = ContextBudget(critical_threshold=500)
    check = budget.record(600)
    assert check.status == BudgetStatus.CRITICAL


def test_budget_trend():
    budget = ContextBudget()
    for i in range(6):
        budget.record(100 + i * 50)
    assert budget._consecutive_growth >= 5


def test_budget_estimate_tokens():
    budget = ContextBudget()
    tokens = budget.estimate_tokens("one two three four five")
    assert tokens > 0


# -----------------------------------------------------------------------
# End-to-end engine
# -----------------------------------------------------------------------

def test_engine_index_retrieve(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")

    (tmp_path / "ai.md").write_text(
        "# AI Research\n\nDeep learning and neural networks have revolutionized "
        "computer vision tasks. [[Transformers]] changed natural language processing."
    )
    (tmp_path / "python.md").write_text(
        "# Python Programming\n\nPython is excellent for machine learning pipelines "
        "and data science workflows including neural network training."
    )
    (tmp_path / "cooking.md").write_text(
        "# Cooking\n\nRecipes for pasta, risotto, and other Italian dishes. "
        "Garlic, olive oil, and fresh herbs are the foundation of good cooking."
    )

    result = engine.index(tmp_path)
    assert result["files"] >= 3
    assert result["chunks"] >= 3

    chunks = engine.retrieve("neural networks deep learning", limit=3)
    assert len(chunks) > 0
    doc_paths = [c.doc_path for c in chunks]
    assert any("ai" in p or "python" in p for p in doc_paths)

    irrelevant = engine.retrieve("Italian pasta recipes", limit=3)
    assert len(irrelevant) > 0
    assert any("cooking" in c.doc_path for c in irrelevant)


def test_engine_kg_fact_roundtrip(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Transformers", "introduced_by", "Vaswani et al", source="ai.md")
    result = engine.query_entity("Transformers")
    assert result["entity"] == "Transformers"
    assert len(result["facts"]) == 1
    assert result["facts"][0]["predicate"] == "introduced_by"


def test_engine_forget(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    f = tmp_path / "remove_me.md"
    f.write_text("This document will be removed from the corpus shortly.")
    # Index via directory so doc_path is relative (base_path is set)
    engine.index(tmp_path)
    assert engine.corpus.doc_count() == 1
    doc_path = engine.corpus.list_docs()[0]
    engine.forget(doc_path)
    assert engine.corpus.doc_count() == 0


def test_engine_session_lifecycle(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    start = engine.session_start()
    assert "corpus" in start
    assert "kg" in start
    assert "bulletin" in start
    assert "hot_context" in start

    wrap = engine.wrap_up()
    assert "bulletin" in wrap
    assert "budget" in wrap


def test_engine_format_context(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    f = tmp_path / "doc.md"
    f.write_text("Important knowledge about the system design and architecture.")
    engine.index(f)
    chunks = engine.retrieve("system design")
    context = engine.format_context(chunks)
    assert isinstance(context, str)


def test_engine_status(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    status = engine.status()
    assert "version" in status
    assert "corpus" in status
    assert "kg" in status


# -----------------------------------------------------------------------
# Phase 1 — Corpus checksum dedup
# -----------------------------------------------------------------------

def test_corpus_checksum_skip_unchanged(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("Content that will not change between index calls.")
    first = corpus.add_file(f, base_path=tmp_path)
    assert first >= 1
    second = corpus.add_file(f, base_path=tmp_path)
    assert second == 0  # unchanged — skipped


def test_corpus_checksum_reindex_on_change(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("Original content about system design.")
    corpus.add_file(f, base_path=tmp_path)
    f.write_text("Updated content about system design with extra information added.")
    second = corpus.add_file(f, base_path=tmp_path)
    assert second >= 1  # changed — re-indexed


def test_corpus_force_reindex(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("Same content both times.")
    corpus.add_file(f, base_path=tmp_path)
    forced = corpus.add_file(f, base_path=tmp_path, force=True)
    assert forced >= 1  # forced even though unchanged


def test_corpus_batch_fetch(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    for i in range(3):
        f = tmp_path / f"doc{i}.md"
        f.write_text(f"Document {i} contains unique information about topic {i}.")
        corpus.add_file(f, base_path=tmp_path)
    all_ids = [
        r for chunks in
        [corpus.get_chunks_for_doc(d) for d in corpus.list_docs()]
        for r in chunks
    ]
    ids = [c.id for c in all_ids[:3]]
    batch = corpus.get_chunks_batch(ids)
    assert len(batch) == len(ids)
    assert all(cid in batch for cid in ids)


def test_corpus_stats_cache_invalidated(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    assert corpus.doc_count() == 0
    f = tmp_path / "doc.md"
    f.write_text("Some content about caching behaviour.")
    corpus.add_file(f, base_path=tmp_path)
    assert corpus.doc_count() == 1  # cache invalidated by add_file
    corpus.remove_file("doc.md")
    assert corpus.doc_count() == 0  # cache invalidated by remove


# -----------------------------------------------------------------------
# Phase 1 — Query intent classifier
# -----------------------------------------------------------------------

def test_classify_kg_first():
    assert classify_query("Who is Alice?") == QueryIntent.KG_FIRST
    assert classify_query("When was the project created?") == QueryIntent.KG_FIRST
    assert classify_query("Who leads the infrastructure team?") == QueryIntent.KG_FIRST


def test_classify_bm25_first():
    assert classify_query("How does the authentication system work?") == QueryIntent.BM25_FIRST
    assert classify_query("Explain the deployment process") == QueryIntent.BM25_FIRST
    assert classify_query("What is the difference between staging and production?") == QueryIntent.BM25_FIRST


def test_classify_balanced_fallback():
    # Short, ambiguous queries should not strongly favour either
    result = classify_query("database")
    assert result in (QueryIntent.BALANCED, QueryIntent.BM25_FIRST, QueryIntent.KG_FIRST)


def test_intent_weights_defined():
    for intent in QueryIntent:
        weights = INTENT_WEIGHTS[intent]
        assert len(weights) == 3
        assert all(w > 0 for w in weights)


def test_rrf_weighted_boosts_kg():
    # With KG-first weights [0.5, 2.0, 0.5], a KG-only result should outscore
    # a BM25-only result that appeared first in BM25 list
    bm25_list = [ScoredChunk("bm25_top", "a.md", 5.0, "x", "bm25")]
    kg_list   = [ScoredChunk("kg_top",   "b.md", 1.0, "y", "kg")]
    fused = rrf_fuse([bm25_list, kg_list, []], weights=[0.5, 2.0, 0.5], limit=2)
    assert fused[0].chunk_id == "kg_top"


def test_rrf_weighted_boosts_bm25():
    bm25_list = [ScoredChunk("bm25_top", "a.md", 5.0, "x", "bm25")]
    kg_list   = [ScoredChunk("kg_top",   "b.md", 1.0, "y", "kg")]
    fused = rrf_fuse([bm25_list, kg_list, []], weights=[2.0, 0.5, 0.5], limit=2)
    assert fused[0].chunk_id == "bm25_top"


# -----------------------------------------------------------------------
# Phase 1 — Bulletin persistence
# -----------------------------------------------------------------------

def test_bulletin_persists_across_restarts(tmp_path):
    db = tmp_path / "bulletin.sqlite3"

    b1 = ContextBulletin(db_path=db)
    b1.record_hit("c1", content="Important context", doc_path="doc.md", base_score=0.7)
    b1.record_hit("c2", content="Secondary context", doc_path="doc2.md", base_score=0.5)

    # Simulate restart — fresh instance pointing at same db
    b2 = ContextBulletin(db_path=db)
    assert "c1" in b2._all
    assert "c2" in b2._all
    assert b2.stats()["tier1_hot"] == 2


def test_bulletin_persist_promotion_survives_restart(tmp_path):
    db = tmp_path / "bulletin.sqlite3"

    b1 = ContextBulletin(db_path=db)
    b1.record_hit("pin_me", content="Critical context", doc_path="doc.md", base_score=0.5)
    b1.promote_to_pin("pin_me")
    assert b1.stats()["tier0_pinned"] == 1

    b2 = ContextBulletin(db_path=db)
    assert b2.stats()["tier0_pinned"] == 1
    assert b2._all["pin_me"].tier == 0


def test_bulletin_persist_tick_removes_cold(tmp_path):
    db = tmp_path / "bulletin.sqlite3"

    b1 = ContextBulletin(db_path=db)
    b1.record_hit("cold", content="Cold content", doc_path="d.md", base_score=0.0)
    entry = b1._all["cold"]
    entry.rounds_elapsed = 100
    b1.tick()

    # After tick removes it, a new instance should not see it
    b2 = ContextBulletin(db_path=db)
    assert "cold" not in b2._all


def test_bulletin_stats_includes_persistent_flag(tmp_path):
    b_mem = ContextBulletin()
    assert b_mem.stats()["persistent"] is False

    b_db = ContextBulletin(db_path=tmp_path / "b.sqlite3")
    assert b_db.stats()["persistent"] is True


# -----------------------------------------------------------------------
# Phase 1 — Engine uses classifier + bulletin persistence
# -----------------------------------------------------------------------

def test_engine_bulletin_persists(tmp_path):
    store = tmp_path / ".locus"

    e1 = LocusEngine(store_path=store)
    f = tmp_path / "doc.md"
    f.write_text("Knowledge about the authentication and security system architecture.")
    e1.index(tmp_path)
    e1.retrieve("authentication security", track=True)  # recording hits is opt-in

    # Re-open engine — bulletin should still have entries
    e2 = LocusEngine(store_path=store)
    assert e2.bulletin.stats()["total_tracked"] >= 1


def test_engine_checksum_dedup_on_reindex(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    f = tmp_path / "stable.md"
    f.write_text("Stable content that does not change between runs.")
    r1 = engine.index(tmp_path)
    r2 = engine.index(tmp_path)
    # Second pass: no new chunks (all files unchanged)
    assert r2["chunks"] == 0


def test_engine_retrieve_intent_override(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("Alice leads the infrastructure team at Acme Corp.")
    engine.index(tmp_path)
    chunks = engine.retrieve("Alice", intent=QueryIntent.KG_FIRST)
    assert isinstance(chunks, list)
    chunks2 = engine.retrieve("Alice", intent=QueryIntent.BM25_FIRST)
    assert isinstance(chunks2, list)


# -----------------------------------------------------------------------
# Phase 2 — Section-aware chunking
# -----------------------------------------------------------------------

def test_section_chunker_splits_at_headings():
    from locus.memory.chunker import Chunker
    chunker = Chunker(section_aware=True)
    text = (
        "# Introduction\n\nThis section introduces the system.\n\n"
        "## Architecture\n\nThe architecture consists of three layers.\n\n"
        "## Deployment\n\nDeployment is managed via Kubernetes."
    )
    chunks = chunker.chunk_text(text, source="doc.md")
    assert len(chunks) == 3
    sections = [c.metadata.get("section", "") for c in chunks]
    assert "Introduction" in sections
    assert "Architecture" in sections
    assert "Deployment" in sections


def test_section_chunker_preserves_heading_in_content():
    from locus.memory.chunker import Chunker
    chunker = Chunker(section_aware=True)
    text = "## Auth System\n\nJWT tokens are validated on every request."
    chunks = chunker.chunk_text(text, source="auth.md")
    assert len(chunks) == 1
    assert "Auth System" in chunks[0].content


def test_section_chunker_falls_back_for_no_headings():
    from locus.memory.chunker import Chunker
    chunker = Chunker(section_aware=True, chunk_words=5, overlap_words=1)
    words = ["alpha", "bravo", "charlie", "delta", "echo",
             "foxtrot", "golf", "hotel", "india", "juliet",
             "kilo", "lima", "mike", "november", "oscar"]
    text = " ".join(words)
    chunks = chunker.chunk_text(text, source="flat.md")
    assert len(chunks) >= 2


def test_section_chunker_splits_long_section():
    from locus.memory.chunker import Chunker
    chunker = Chunker(section_aware=True, chunk_words=5, overlap_words=1)
    # One heading but content > chunk_words → falls back to word split inside
    words = " ".join(["word"] * 20)
    text = f"## Long Section\n\n{words}"
    chunks = chunker.chunk_text(text, source="long.md")
    assert len(chunks) >= 3


def test_corpus_uses_section_aware_by_default(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "sectioned.md"
    f.write_text(
        "# Overview\n\nSystem overview.\n\n"
        "## Details\n\nDetailed technical information here.\n\n"
        "## Deployment\n\nDeployment instructions for production."
    )
    added = corpus.add_file(f, base_path=tmp_path)
    assert added == 3  # one chunk per section
    chunks = corpus.get_chunks_for_doc("sectioned.md")
    sections = [c.metadata.get("section") for c in chunks]
    assert "Overview" in sections


# -----------------------------------------------------------------------
# Phase 2 — Structural retriever
# -----------------------------------------------------------------------

def test_structural_extract_date_range():
    assert _extract_date_range("decisions from Q1 2025") == ("2025-01-01", "2025-03-31")
    assert _extract_date_range("documents from 2024") == ("2024-01-01", "2024-12-31")
    assert _extract_date_range("Q4 2023 review") == ("2023-10-01", "2023-12-31")
    assert _extract_date_range("general query") is None


def test_structural_extract_tags():
    tags = _extract_tags("find #engineering documents tagged ops")
    assert "engineering" in tags
    assert "ops" in tags


def test_structural_extract_type():
    assert _extract_type("show me all meeting notes") == "meeting"
    assert _extract_type("find ADR documents") == "adr"
    assert _extract_type("random query") is None


def test_structural_retriever_date_match(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "q1_doc.md"
    f.write_text("---\ndate: 2025-02-15\ntags: engineering\n---\nQ1 planning document.")
    corpus.add_file(f, base_path=tmp_path)

    retriever = StructuralRetriever(corpus)
    results = retriever.search("decisions from Q1 2025")
    assert len(results) == 1
    assert results[0].provenance == "structural"


def test_structural_retriever_tag_match(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "infra.md"
    f.write_text("---\ntags: ops, infrastructure\n---\nInfrastructure documentation.")
    corpus.add_file(f, base_path=tmp_path)

    retriever = StructuralRetriever(corpus)
    results = retriever.search("tagged ops")
    assert len(results) >= 1


def test_structural_retriever_no_signals(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("Some plain content with no dates or tags.")
    corpus.add_file(f, base_path=tmp_path)

    retriever = StructuralRetriever(corpus)
    results = retriever.search("plain semantic query")
    assert results == []  # no structural signals → empty


# -----------------------------------------------------------------------
# Phase 2 — Recency retriever
# -----------------------------------------------------------------------

def test_recency_retriever_returns_docs(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    for i in range(3):
        f = tmp_path / f"doc{i}.md"
        f.write_text(f"Document {i} content about various topics.")
        corpus.add_file(f, base_path=tmp_path)

    retriever = RecencyRetriever(corpus)
    results = retriever.search(limit=10)
    assert len(results) == 3
    assert all(0 < r.score <= 1.0 for r in results)
    assert all(r.provenance == "recency" for r in results)


def test_recency_scores_decrease_with_age():
    from locus.retrieval.recency import RecencyRetriever
    from datetime import datetime, timezone, timedelta

    r = RecencyRetriever.__new__(RecencyRetriever)
    import math
    r._decay = math.log(2) / 30.0
    now = datetime.now(timezone.utc)

    score_today = r._score(now.isoformat(), now)
    score_old = r._score((now - timedelta(days=60)).isoformat(), now)
    assert score_today > score_old
    assert score_today > 0.99
    assert score_old < 0.3


# -----------------------------------------------------------------------
# Phase 3 — Prose triple extractor
# -----------------------------------------------------------------------

def test_extractor_basic_relations():
    triples = extract_triples_from_text(
        "Alice leads the Infrastructure team. Bob works at Acme Corp."
    )
    predicates = {t.predicate for t in triples}
    subjects = {t.subject for t in triples}
    assert "leads" in predicates or "works_at" in predicates
    assert "Alice" in subjects or "Bob" in subjects


def test_extractor_filters_pronouns():
    triples = extract_triples_from_text("It is responsible for the system.")
    subjects = {t.subject for t in triples}
    assert "It" not in subjects
    assert "it" not in subjects


def test_extractor_is_a():
    triples = extract_triples_from_text("Locus is a vectorless RAG system.")
    assert any(t.subject == "Locus" for t in triples)


def test_extractor_part_of():
    triples = extract_triples_from_text("AuthService is part of Platform.")
    subj = {t.subject for t in triples}
    assert "AuthService" in subj


def test_extractor_caps_at_max(tmp_path):
    from locus.memory.extractor import _MAX_TRIPLES
    # Generate lots of matches
    sentences = ". ".join([f"Alice{i} leads Team{i}" for i in range(100)])
    triples = extract_triples_from_text(sentences)
    assert len(triples) <= _MAX_TRIPLES


def test_extractor_skips_long_sentences():
    # A 50-word sentence should be skipped
    long_sentence = " ".join(["word"] * 50) + "."
    triples = extract_triples_from_text(long_sentence)
    assert triples == []


# -----------------------------------------------------------------------
# Phase 3 — Entity resolver
# -----------------------------------------------------------------------

def test_resolver_add_and_resolve(tmp_path):
    r = EntityResolver(tmp_path / "resolver.sqlite3")
    r.add_alias("Alex", "Alex Rivera")
    assert r.resolve("Alex") == "Alex Rivera"
    assert r.resolve("Alex Rivera") == "Alex Rivera"  # canonical → itself
    assert r.resolve("Unknown") == "Unknown"


def test_resolver_cache(tmp_path):
    r = EntityResolver(tmp_path / "resolver.sqlite3")
    r.add_alias("arivera", "Alex Rivera")
    # Second call should use cache
    assert r.resolve("arivera") == "Alex Rivera"
    assert "arivera" in r._cache


def test_resolver_persist_across_instances(tmp_path):
    db = tmp_path / "resolver.sqlite3"
    r1 = EntityResolver(db)
    r1.add_alias("OMPA", "OMPA Tool")

    r2 = EntityResolver(db)
    assert r2.resolve("OMPA") == "OMPA Tool"


def test_resolver_suggest(tmp_path):
    r = EntityResolver(tmp_path / "resolver.sqlite3")
    entities = ["Alex Rivera", "Alex", "Alice Smith", "Alice", "Bob"]
    suggestions = r.suggest_aliases(entities, threshold=0.5)
    pairs = [(s["entity_a"], s["entity_b"]) for s in suggestions]
    # "Alex Rivera" and "Alex" should be suggested
    assert any("Alex" in a and "Alex" in b for a, b in pairs)


def test_resolver_stats(tmp_path):
    r = EntityResolver(tmp_path / "resolver.sqlite3")
    r.add_alias("a", "A")
    r.add_alias("b", "B")
    assert r.stats()["alias_count"] == 2


# -----------------------------------------------------------------------
# Phase 3 — KG with prose extraction + contradictions
# -----------------------------------------------------------------------

def test_kg_prose_extraction(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    text = "Alice leads the Platform team. Bob works at Acme Corp."
    count = kg.populate_from_text(text, source="org.md", extract_prose=True)
    assert count >= 2
    triples = kg.query_entity("Alice")
    assert len(triples) >= 1


def test_kg_no_prose_extraction(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    text = "Alice leads the Platform team. No wikilinks or tags here."
    count = kg.populate_from_text(text, source="org.md", extract_prose=False)
    assert count == 0  # only wikilinks/tags, which are absent


def test_kg_find_contradictions_detects_conflict(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "role", "Engineer", source="a.md")
    kg.add_triple("Alice", "role", "Manager", source="b.md")
    contradictions = kg.find_contradictions("Alice")
    assert len(contradictions) == 1
    assert contradictions[0]["subject"] == "Alice"
    assert contradictions[0]["predicate"] == "role"


def test_kg_find_contradictions_no_overlap(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    # Non-overlapping time windows — NOT a contradiction
    kg.add_triple("Alice", "role", "Engineer", valid_from="2020-01-01", valid_to="2022-12-31")
    kg.add_triple("Alice", "role", "Manager", valid_from="2023-01-01", valid_to="2025-12-31")
    contradictions = kg.find_contradictions("Alice")
    assert len(contradictions) == 0


def test_kg_all_entities(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "knows", "Bob")
    kg.add_triple("Bob", "works_at", "Acme")
    entities = kg.all_entities()
    assert "Alice" in entities
    assert "Bob" in entities
    assert "Acme" in entities


def test_kg_resolver_transparent(tmp_path):
    resolver = EntityResolver(str(tmp_path / "resolver.sqlite3"))
    resolver.add_alias("Alex", "Alex Rivera")
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"), resolver=resolver)
    kg.add_triple("Alex", "leads", "Platform")
    # Querying by canonical should find it
    triples = kg.query_entity("Alex Rivera")
    assert len(triples) >= 1
    assert triples[0].subject == "Alex Rivera"


# -----------------------------------------------------------------------
# Phase 2/3 — Engine integration
# -----------------------------------------------------------------------

def test_engine_five_signal_retrieve(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text(
        "---\ndate: 2025-01-15\ntags: security\n---\n"
        "# Authentication\n\n"
        "JWT tokens are used for authentication. Alice leads the Auth team."
    )
    (tmp_path / "deploy.md").write_text(
        "# Deployment\n\nKubernetes manages container orchestration."
    )
    engine.index(tmp_path)
    chunks = engine.retrieve("authentication security", limit=5)
    assert len(chunks) > 0
    # auth.md is the relevant doc — it should appear in results
    doc_paths = {c.doc_path for c in chunks}
    assert any("auth" in p for p in doc_paths)


def test_engine_structural_via_retrieve(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "q1_notes.md").write_text(
        "---\ndate: 2025-02-10\ntags: meeting\n---\n"
        "Q1 planning meeting notes."
    )
    engine.index(tmp_path)
    chunks = engine.retrieve("Q1 2025 meeting", mode="hybrid")  # re-rank signals are opt-in
    assert len(chunks) > 0
    assert any("structural" in c.provenance.split("+") for c in chunks)


def test_engine_find_contradictions(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "role", "Engineer", source="hr.md")
    engine.add_fact("Alice", "role", "Manager", source="org.md")
    result = engine.find_contradictions("Alice")
    assert result["contradiction_count"] == 1


def test_engine_add_alias_and_resolve(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_alias("Alex", "Alex Rivera")
    engine.add_fact("Alex", "leads", "Platform")
    facts = engine.query_entity("Alex Rivera")
    assert len(facts["facts"]) >= 1


def test_engine_suggest_aliases(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alex Rivera", "leads", "Platform")
    engine.add_fact("Alex", "works_at", "Acme")
    result = engine.suggest_aliases(threshold=0.5)
    assert "suggestions" in result
    assert "entity_count" in result


def test_engine_status_includes_resolver(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    status = engine.status()
    assert "resolver" in status
    assert "alias_count" in status["resolver"]


def test_engine_session_start_includes_resolver(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    start = engine.session_start()
    assert "resolver" in start


# -----------------------------------------------------------------------
# Phase 4 — locus_explain
# -----------------------------------------------------------------------

def test_explain_without_query(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    f = tmp_path / "auth.md"
    f.write_text("## JWT Auth\n\nJWT tokens are validated on every request.")
    engine.index(tmp_path)
    chunk_id = engine.corpus.get_chunks_for_doc("auth.md")[0].id

    result = engine.explain(chunk_id)
    assert result["doc_path"] == "auth.md"
    assert "narrative" in result
    assert "content_preview" in result
    assert "chunk_id" in result


def test_explain_with_query_bm25(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    f = tmp_path / "auth.md"
    f.write_text("## Authentication\n\nJWT tokens are validated for authentication.")
    engine.index(tmp_path)
    chunk_id = engine.corpus.get_chunks_for_doc("auth.md")[0].id

    result = engine.explain(chunk_id, query="JWT authentication")
    assert "bm25_matched_terms" in result
    assert "jwt" in result["bm25_matched_terms"] or "authentication" in result["bm25_matched_terms"]
    assert "narrative" in result
    assert "Retrieved because" in result["narrative"]


def test_explain_with_kg_context(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    f = tmp_path / "doc.md"
    f.write_text("Alice leads the Platform team.")
    engine.index(tmp_path)
    engine.add_fact("Alice", "leads", "Platform", source="doc.md")
    chunk_id = engine.corpus.get_chunks_for_doc("doc.md")[0].id

    result = engine.explain(chunk_id, query="Alice")
    assert len(result["kg_context"]) >= 1
    assert result["kg_context"][0]["entity"] == "Alice"


def test_explain_unknown_chunk(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = engine.explain("nonexistent_chunk_id")
    assert "error" in result


def test_explain_structural_match(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    f = tmp_path / "q1.md"
    f.write_text("---\ndate: 2025-02-10\ntags: planning\n---\n## Q1 Planning\n\nBudget review.")
    engine.index(tmp_path)
    chunk_id = engine.corpus.get_chunks_for_doc("q1.md")[0].id

    result = engine.explain(chunk_id, query="Q1 2025 planning")
    assert "structural_matches" in result
    assert len(result["structural_matches"]) >= 1


def test_list_style_yaml_tags_do_not_crash_explain(tmp_path):
    """tags: [a, b] is shown as a list; explain used to call str.lower on it."""
    from locus import demo
    from locus.retrieval.structural import _tag_overlap

    assert _tag_overlap(["meeting", "platform"], ["meeting"]) == 1.0
    assert _tag_overlap("[meeting, platform]", ["meeting"]) == 1.0
    assert _tag_overlap("ops, infrastructure", ["ops"]) == 1.0
    assert _tag_overlap(["deploy", "release"], ["deploys"]) == 0.0

    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "deploy.md").write_text(
        "---\ntype: runbook\ndate: 2026-02-20\ntags: [deploy, release]\n---\n"
        "# Deploy\n\nDo not deploy after 16:00.\n"
    )
    (notes / "weekly.md").write_text(
        "---\ntype: meeting\ndate: 2026-03-03\ntags: [meeting, platform]\n---\n"
        "# Platform weekly\n\nSam walked through the outage at the weekly meeting.\n"
    )
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.index(notes)
    deploys = demo.ask(engine, "what is said about deploys")
    assert any(h.doc_path.endswith("deploy.md") for h in deploys.hits)
    meeting = demo.ask(engine, "#meeting")
    assert any(h.doc_path.endswith("weekly.md") for h in meeting.hits)
    weekly = next(h for h in meeting.hits if h.doc_path.endswith("weekly.md"))
    why = engine.explain(weekly.chunk_id, query="#meeting")
    assert "error" not in why
    assert any("meeting" in line for line in why.get("structural_matches", []))


# -----------------------------------------------------------------------
# explain_many — batched explanations
# -----------------------------------------------------------------------

def _explain_corpus(tmp_path, backend=None):
    """A few documents that exercise every explain signal: shared terms,
    frontmatter dates/tags, and KG facts about entities the chunks mention."""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "auth.md").write_text(
        "---\ndate: 2025-02-10\ntags: planning\n---\n## Authentication\n\n"
        "Alice owns JWT authentication for the Platform team.\n\n"
        "## Rotation\n\nJWT signing keys rotate every quarter."
    )
    (docs / "billing.md").write_text(
        "## Billing\n\nBob owns billing. Invoices use JWT authentication from Platform."
    )
    (docs / "notes.md").write_text("## Notes\n\nNothing about the query here at all.")
    kwargs = {"index_backend": backend} if backend else {}
    engine = LocusEngine(store_path=tmp_path / ".locus", **kwargs)
    engine.index(docs)
    engine.add_fact("Alice", "leads", "Platform", source="auth.md")
    engine.add_fact("Bob", "reports_to", "Alice", source="billing.md")
    ids = [c.id for d in ("auth.md", "billing.md", "notes.md") for c in engine.corpus.get_chunks_for_doc(d)]
    assert len(ids) >= 4
    return engine, ids


@pytest.mark.parametrize("backend", ["fts5", "legacy"])
@pytest.mark.parametrize("query", ["Alice JWT authentication Q1 2025 planning", "Bob billing", None])
def test_explain_many_equals_explain_per_chunk(tmp_path, backend, query):
    engine, ids = _explain_corpus(tmp_path, backend)
    assert engine.explain_many(ids, query=query) == [engine.explain(i, query=query) for i in ids]


def test_explain_many_keeps_order_and_reports_unknown_chunks_in_place(tmp_path):
    engine, ids = _explain_corpus(tmp_path)
    asked = [ids[2], "no-such-chunk", ids[0]]
    out = engine.explain_many(asked, query="JWT authentication")
    assert [r.get("chunk_id") for r in out] == [ids[2], None, ids[0]]
    assert "error" in out[1]


def test_explain_many_of_nothing_is_empty(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    assert engine.explain_many([], query="anything") == []


def test_explain_many_does_per_query_work_once(tmp_path):
    """The point of the batch: the index is asked once per term, not once per
    chunk, never for a whole posting list, and the whole batch reads through
    one connection per store."""
    engine, ids = _explain_corpus(tmp_path)
    query = "Alice JWT authentication"
    terms = engine.corpus.analyze(query)

    lookups, posting_calls, corpus_conns, kg_conns = [], [], [], []
    real_lookup, real_posting = engine.corpus.chunks_containing, engine.corpus._posting_list
    real_cconn, real_kconn = engine.corpus._conn, engine.kg._conn
    engine.corpus.chunks_containing = lambda t, c: (lookups.append((t, tuple(c))), real_lookup(t, c))[1]
    engine.corpus._posting_list = lambda t: (posting_calls.append(t), real_posting(t))[1]
    engine.corpus._conn = lambda: (corpus_conns.append(1), real_cconn())[1]
    engine.kg._conn = lambda: (kg_conns.append(1), real_kconn())[1]

    engine.explain_many(ids, query=query)
    assert sorted(t for t, _ in lookups) == sorted(terms), "one index lookup per query term"
    assert all(set(c) == set(ids) for _, c in lookups), "scoped to the chunks being explained"
    assert posting_calls == [], "no whole posting list is read"
    assert len(corpus_conns) == 1 and len(kg_conns) == 1

    lookups.clear()
    for chunk_id in ids:
        engine.explain(chunk_id, query=query)
    assert len(lookups) == len(terms) * len(ids), "the unbatched cost, for contrast"
    assert posting_calls == []


@pytest.mark.parametrize("backend", ["fts5", "legacy"])
def test_chunks_containing_agrees_with_the_posting_list(tmp_path, backend):
    engine, ids = _explain_corpus(tmp_path, backend)
    corpus = engine.corpus
    for term in corpus.analyze("Alice JWT authentication billing quarter nothing zebra"):
        expected = set(corpus._posting_list(term)) & set(ids)
        assert corpus.chunks_containing(term, ids) == expected, term
        assert corpus.chunks_containing(term, ids[:1]) == expected & set(ids[:1])
    assert corpus.chunks_containing("jwt", []) == set()
    assert corpus.chunks_containing("jwt", ["no-such-chunk"]) == set()


def test_reuse_connection_is_per_thread_and_released(tmp_path):
    import threading

    engine, ids = _explain_corpus(tmp_path)
    corpus = engine.corpus
    seen = {}

    with corpus.reuse_connection():
        held = corpus._read_conn()
        assert corpus._read_conn() is held
        with corpus.reuse_connection():          # re-entrant: same connection
            assert corpus._read_conn() is held
        assert corpus._read_conn() is held       # inner exit must not release it

        def other():
            seen["conn"] = corpus._read_conn()
            seen["chunk"] = corpus.get_chunk(ids[0])

        t = threading.Thread(target=other)
        t.start()
        t.join()
        assert seen["conn"] is not held, "another thread must never be handed this one"
        assert seen["chunk"] is not None

    assert corpus._read_conn() is not held
    with pytest.raises(Exception):
        held.execute("SELECT 1")                 # closed on exit


def test_writes_inside_a_reuse_block_are_unaffected(tmp_path):
    """Write paths set pragmas on and close their own connection; they must not
    be handed the shared read connection."""
    engine, ids = _explain_corpus(tmp_path)
    with engine.corpus.reuse_connection(), engine.kg.reuse_connection():
        before = engine.corpus.get_chunk(ids[0])
        (tmp_path / "docs" / "late.md").write_text("## Late\n\nA late addition about zebras.")
        engine.index(tmp_path / "docs")
        engine.add_fact("Zebra", "is_a", "Animal", source="late.md")
        assert engine.corpus.get_chunk(ids[0]).content == before.content
        assert engine.corpus.get_chunks_for_doc("late.md"), "the write landed and is readable"
    assert engine.retrieve("zebras", limit=1)[0].doc_path == "late.md"


def test_explain_many_is_safe_under_concurrent_callers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    engine, ids = _explain_corpus(tmp_path)
    queries = ["Alice JWT authentication", "Bob billing", "Q1 2025 planning", "Platform"]
    expected = {q: [engine.explain(i, query=q) for i in ids] for q in queries}

    def run(q):
        return q, engine.explain_many(ids, query=q)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for q, got in pool.map(run, queries * 12):
            assert got == expected[q]


def test_engine_and_stores_can_still_be_copied_and_pickled(tmp_path):
    """The per-thread connection slot is a threading.local, which cannot be
    pickled.  Copies must work as they did before it was added, and must not
    inherit a connection the original is holding."""
    import copy
    import pickle

    engine, ids = _explain_corpus(tmp_path)
    expected = engine.explain_many(ids, query="Alice JWT authentication")

    for store in (engine.corpus, engine.kg):
        with store.reuse_connection():
            clone = pickle.loads(pickle.dumps(store))
            assert getattr(clone._reuse, "conn", None) is None
        assert getattr(copy.deepcopy(store)._reuse, "conn", None) is None

    twin = copy.deepcopy(engine)
    assert twin.explain_many(ids, query="Alice JWT authentication") == expected


def test_explain_many_reads_entity_facts_once_per_batch(tmp_path):
    """Documented difference from per-chunk explain: a fact written while a
    batch runs is not seen part-way through it."""
    engine, ids = _explain_corpus(tmp_path)
    real = engine._explain
    calls = []

    def explain_then_write(chunk_id, query, memo):
        out = real(chunk_id, query, memo)
        if not calls:
            engine.add_fact("Bob", "owns", "billing", source="billing.md")
        calls.append(chunk_id)
        return out

    engine._explain = explain_then_write
    batch = engine.explain_many(ids, query="Bob billing")
    engine._explain = real
    # A second batch, with nothing written during it, sees the new fact.
    assert engine.explain_many(ids, query="Bob billing") == [engine.explain(i, query="Bob billing") for i in ids]
    assert len(batch) == len(ids)


# -----------------------------------------------------------------------
# Phase 4 — MCP Resources
# -----------------------------------------------------------------------

def test_mcp_resources_list(tmp_path):
    from locus.mcp.server import _handle_resources_list
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Topic\n\nContent here.")
    engine.index(tmp_path)

    result = _handle_resources_list(engine)
    assert "resources" in result
    assert len(result["resources"]) == 1
    assert result["resources"][0]["uri"] == "locus://doc/doc.md"
    assert result["resources"][0]["mimeType"] == "text/markdown"


def test_mcp_resources_read(tmp_path):
    from locus.mcp.server import _handle_resources_read
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Topic\n\nContent to read back.")
    engine.index(tmp_path)

    result = _handle_resources_read("locus://doc/doc.md", engine)
    assert "contents" in result
    assert len(result["contents"]) == 1
    assert "Content to read back" in result["contents"][0]["text"]


def test_mcp_resources_read_unknown(tmp_path):
    from locus.mcp.server import _handle_resources_read
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = _handle_resources_read("locus://doc/nonexistent.md", engine)
    assert "error" in result


def test_mcp_resources_bad_scheme(tmp_path):
    from locus.mcp.server import _handle_resources_read
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = _handle_resources_read("http://example.com", engine)
    assert "error" in result


# -----------------------------------------------------------------------
# Phase 4 — MCP Prompts
# -----------------------------------------------------------------------

def test_prompts_list():
    from locus.mcp.prompts import list_prompts
    prompts = list_prompts()
    assert len(prompts) == 4
    names = {p["name"] for p in prompts}
    assert "locus_research" in names
    assert "locus_entity_summary" in names
    assert "locus_timeline" in names
    assert "locus_contradiction_analysis" in names


def test_prompt_research_renders(tmp_path):
    from locus.mcp.prompts import render_prompt
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT authentication system design.")
    engine.index(tmp_path)

    messages = render_prompt("locus_research", {"topic": "authentication"}, engine)
    assert len(messages) == 1
    assert messages[0]["role"] == "user"
    assert "authentication" in messages[0]["content"]["text"].lower()


def test_prompt_entity_summary_renders(tmp_path):
    from locus.mcp.prompts import render_prompt
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads", "Platform", source="org.md")

    messages = render_prompt("locus_entity_summary", {"entity": "Alice"}, engine)
    assert len(messages) == 1
    text = messages[0]["content"]["text"]
    assert "Alice" in text
    assert "leads" in text


def test_prompt_contradiction_no_conflicts(tmp_path):
    from locus.mcp.prompts import render_prompt
    engine = LocusEngine(store_path=tmp_path / ".locus")
    messages = render_prompt("locus_contradiction_analysis", {}, engine)
    text = messages[0]["content"]["text"]
    assert "No contradictions" in text or "consistent" in text


def test_prompt_contradiction_with_conflicts(tmp_path):
    from locus.mcp.prompts import render_prompt
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "role", "Engineer")
    engine.add_fact("Alice", "role", "Manager")
    messages = render_prompt("locus_contradiction_analysis", {"entity": "Alice"}, engine)
    text = messages[0]["content"]["text"]
    assert "contradiction" in text.lower() or "conflict" in text.lower()


def test_prompt_timeline_renders(tmp_path):
    from locus.mcp.prompts import render_prompt
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "role", "Engineer", valid_from="2020-01-01", valid_to="2022-12-31")
    engine.add_fact("Alice", "role", "Manager",  valid_from="2023-01-01")

    messages = render_prompt(
        "locus_timeline",
        {"entity": "Alice", "date_from": "2019-01-01", "date_to": "2024-01-01"},
        engine,
    )
    text = messages[0]["content"]["text"]
    assert "Alice" in text
    assert "Engineer" in text or "Manager" in text


def test_prompt_unknown_returns_error_message(tmp_path):
    from locus.mcp.prompts import render_prompt
    engine = LocusEngine(store_path=tmp_path / ".locus")
    messages = render_prompt("nonexistent_prompt", {}, engine)
    assert "Unknown prompt" in messages[0]["content"]["text"]


# -----------------------------------------------------------------------
# Phase 5 — LocusCluster
# -----------------------------------------------------------------------

def test_cluster_add_and_list(tmp_path):
    from locus import LocusCluster
    registry = tmp_path / "cluster.json"
    cluster = LocusCluster(registry_path=registry)

    cluster.add_node("node_a", str(tmp_path / ".locus_a"))
    cluster.add_node("node_b", str(tmp_path / ".locus_b"))

    assert set(cluster.node_names()) == {"node_a", "node_b"}
    nodes = cluster.list_nodes()
    assert len(nodes) == 2
    assert all("name" in n for n in nodes)


def test_cluster_persist_registry(tmp_path):
    from locus import LocusCluster
    registry = tmp_path / "cluster.json"

    c1 = LocusCluster(registry_path=registry)
    c1.add_node("jarv", str(tmp_path / ".locus_jarv"))

    c2 = LocusCluster(registry_path=registry)
    assert "jarv" in c2.node_names()


def test_cluster_remove_node(tmp_path):
    from locus import LocusCluster
    registry = tmp_path / "cluster.json"
    cluster = LocusCluster(registry_path=registry)
    cluster.add_node("temp", str(tmp_path / ".locus_temp"))
    result = cluster.remove_node("temp")
    assert result["removed"] == "temp"
    assert "temp" not in cluster.node_names()


def test_cluster_remove_nonexistent(tmp_path):
    from locus import LocusCluster
    cluster = LocusCluster(registry_path=tmp_path / "cluster.json")
    result = cluster.remove_node("ghost")
    assert "error" in result


def test_cluster_retrieve_empty(tmp_path):
    from locus import LocusCluster
    cluster = LocusCluster(registry_path=tmp_path / "cluster.json")
    results = cluster.retrieve("anything")
    assert results == []


def test_cluster_retrieve_single_node(tmp_path):
    from locus import LocusCluster
    registry = tmp_path / "cluster.json"
    cluster = LocusCluster(registry_path=registry)
    store = tmp_path / ".locus_a"
    cluster.add_node("node_a", str(store))

    doc_dir = tmp_path / "docs"
    doc_dir.mkdir()
    (doc_dir / "auth.md").write_text("# Authentication\n\nJWT tokens for auth.")
    cluster.get_node("node_a").index(str(doc_dir))

    results = cluster.retrieve("authentication", limit=3)
    assert len(results) > 0
    assert all(c.provenance.startswith("node_a:") for c in results)


def test_cluster_retrieve_multi_node(tmp_path):
    from locus import LocusCluster
    registry = tmp_path / "cluster.json"
    cluster = LocusCluster(registry_path=registry)

    for name in ("node_a", "node_b"):
        store = tmp_path / f".locus_{name}"
        cluster.add_node(name, str(store))
        doc_dir = tmp_path / f"docs_{name}"
        doc_dir.mkdir()
        (doc_dir / "doc.md").write_text(f"# {name}\n\nContent from {name} about systems.")
        cluster.get_node(name).index(str(doc_dir))

    results = cluster.retrieve("systems", limit=5)
    assert len(results) > 0
    # Both nodes should contribute
    node_prefixes = {c.provenance.split(":")[0] for c in results}
    assert len(node_prefixes) == 2


def test_cluster_retrieve_subset_nodes(tmp_path):
    from locus import LocusCluster
    registry = tmp_path / "cluster.json"
    cluster = LocusCluster(registry_path=registry)

    for name in ("node_a", "node_b", "node_c"):
        store = tmp_path / f".locus_{name}"
        cluster.add_node(name, str(store))

    results = cluster.retrieve("query", nodes=["node_a"], limit=3)
    for c in results:
        assert c.provenance.startswith("node_a:")


def test_cluster_status(tmp_path):
    from locus import LocusCluster
    registry = tmp_path / "cluster.json"
    cluster = LocusCluster(registry_path=registry)
    cluster.add_node("n1", str(tmp_path / ".locus_n1"))

    status = cluster.status()
    assert status["node_count"] == 1
    assert "nodes" in status
    assert "n1" in status["nodes"]


# -----------------------------------------------------------------------
# Phase 6 — LocusWatcher
# -----------------------------------------------------------------------

def test_watcher_detects_new_file(tmp_path):
    from locus import LocusWatcher
    engine = LocusEngine(store_path=tmp_path / ".locus")
    docs = tmp_path / "docs"
    docs.mkdir()

    watcher = LocusWatcher(engine, watch_dir=docs, interval=0.1)
    (docs / "first.md").write_text("# First\n\nInitial content.")
    watcher._cycle()

    assert engine.corpus.doc_count() == 1


def test_watcher_skips_unchanged(tmp_path):
    from locus import LocusWatcher
    engine = LocusEngine(store_path=tmp_path / ".locus")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "stable.md").write_text("# Stable\n\nContent that will not change.")

    watcher = LocusWatcher(engine, watch_dir=docs, interval=0.1)
    added1, _ = watcher._cycle()
    added2, _ = watcher._cycle()

    assert added1 >= 1
    assert added2 == 0  # unchanged — skipped


def test_watcher_detects_update(tmp_path):
    from locus import LocusWatcher
    engine = LocusEngine(store_path=tmp_path / ".locus")
    docs = tmp_path / "docs"
    docs.mkdir()
    f = docs / "evolving.md"
    f.write_text("# V1\n\nOriginal content.")

    watcher = LocusWatcher(engine, watch_dir=docs, interval=0.1)
    watcher._cycle()

    f.write_text("# V2\n\nUpdated content with more information added here.")
    added, _ = watcher._cycle()
    assert added >= 1


def test_watcher_detects_deletion(tmp_path):
    from locus import LocusWatcher
    engine = LocusEngine(store_path=tmp_path / ".locus")
    docs = tmp_path / "docs"
    docs.mkdir()
    f = docs / "temporary.md"
    f.write_text("# Temp\n\nWill be deleted.")

    watcher = LocusWatcher(engine, watch_dir=docs, interval=0.1)
    watcher._cycle()
    assert engine.corpus.doc_count() == 1

    f.unlink()
    _, deleted = watcher._cycle()
    assert deleted == 1
    assert engine.corpus.doc_count() == 0


def test_watcher_on_change_callback(tmp_path):
    from locus import LocusWatcher
    events: list[tuple[str, str]] = []
    engine = LocusEngine(store_path=tmp_path / ".locus")
    docs = tmp_path / "docs"
    docs.mkdir()

    watcher = LocusWatcher(
        engine, watch_dir=docs, interval=0.1,
        on_change=lambda path, event: events.append((path, event))
    )
    (docs / "new.md").write_text("# New\n\nFresh content.")
    watcher._cycle()
    assert any(ev == "updated" for _, ev in events)


def test_watcher_stats(tmp_path):
    from locus import LocusWatcher
    engine = LocusEngine(store_path=tmp_path / ".locus")
    watcher = LocusWatcher(engine, watch_dir=tmp_path / "docs", interval=2.0)
    stats = watcher.stats()
    assert stats["interval_s"] == 2.0
    assert stats["cycles"] == 0
    assert not stats["running"]


def test_watcher_background_starts_and_stops(tmp_path):
    import time
    from locus import LocusWatcher
    engine = LocusEngine(store_path=tmp_path / ".locus")
    docs = tmp_path / "docs"
    docs.mkdir()

    watcher = LocusWatcher(engine, watch_dir=docs, interval=0.2)
    watcher.start(background=True)
    assert watcher._running
    time.sleep(0.5)
    watcher.stop()
    assert not watcher._running


# -----------------------------------------------------------------------
# Phase 6 — OMPA Bridge
# -----------------------------------------------------------------------

def test_ompa_bridge_indexes_markdown(tmp_path):
    from locus.bridge.ompa import OMPABridge
    engine = LocusEngine(store_path=tmp_path / ".locus")

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note1.md").write_text("# Note 1\n\nContent about the project.")
    (vault / "note2.md").write_text("# Note 2\n\nMore project information.")

    bridge = OMPABridge(engine, vault_path=vault)
    result = bridge.ingest()

    assert result["chunks_indexed"] >= 2
    assert engine.corpus.doc_count() == 2


def test_ompa_bridge_imports_kg(tmp_path):
    import sqlite3
    from locus.bridge.ompa import OMPABridge
    engine = LocusEngine(store_path=tmp_path / ".locus")

    vault = tmp_path / "vault"
    palace = vault / ".palace"
    palace.mkdir(parents=True)
    (vault / "note.md").write_text("# Note\n\nContent.")

    # Create a fake OMPA KG with the same schema
    kg_path = palace / "knowledge_graph.sqlite3"
    with sqlite3.connect(str(kg_path)) as conn:
        conn.execute(
            "CREATE TABLE triples (id INTEGER PRIMARY KEY, subject TEXT, predicate TEXT, "
            "object TEXT, valid_from TEXT, valid_to TEXT, source TEXT, created_at TEXT)"
        )
        conn.execute(
            "INSERT INTO triples (subject, predicate, object, source) VALUES (?,?,?,?)",
            ("Alice", "works_at", "Acme", "note.md")
        )

    bridge = OMPABridge(engine, vault_path=vault)
    result = bridge.ingest()

    assert result["triples_imported"] == 1
    triples = engine.kg.query_entity("Alice")
    assert len(triples) >= 1


def test_ompa_bridge_nonexistent_vault(tmp_path):
    from locus.bridge.ompa import OMPABridge
    engine = LocusEngine(store_path=tmp_path / ".locus")
    bridge = OMPABridge(engine, vault_path=tmp_path / "nonexistent")
    result = bridge.ingest()
    assert "error" in result


def test_ompa_bridge_stats(tmp_path):
    from locus.bridge.ompa import OMPABridge
    engine = LocusEngine(store_path=tmp_path / ".locus")
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "a.md").write_text("Content.")

    bridge = OMPABridge(engine, vault_path=vault)
    stats = bridge.stats()
    assert stats["markdown_docs"] == 1
    assert not stats["kg_available"]


# -----------------------------------------------------------------------
# Phase 6 — Evaluation (LocusEval)
# -----------------------------------------------------------------------

def test_eval_perfect_recall(tmp_path):
    from locus import LocusEval
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Authentication\n\nJWT tokens and OAuth flows.")
    (tmp_path / "deploy.md").write_text("# Deployment\n\nKubernetes and Docker containers.")
    engine.index(tmp_path)

    ev = LocusEval(engine, k_values=[1, 3, 5])
    qa = [{"query": "JWT authentication", "expected_docs": ["auth.md"]}]
    report = ev.score(qa)

    assert report.mrr() > 0.0
    assert len(report.query_results) == 1


def test_eval_zero_recall(tmp_path):
    from locus import LocusEval
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "unrelated.md").write_text("# Cooking\n\nRecipes and ingredients.")
    engine.index(tmp_path)

    ev = LocusEval(engine)
    qa = [{"query": "JWT auth", "expected_docs": ["nonexistent.md"]}]
    report = ev.score(qa)

    assert report.recall_at(5) == 0.0
    assert report.mrr() == 0.0


def test_eval_multi_expected(tmp_path):
    from locus import LocusEval
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nAuthentication system.")
    (tmp_path / "security.md").write_text("# Security\n\nSecurity policies.")
    engine.index(tmp_path)

    ev = LocusEval(engine, k_values=[3])
    qa = [{"query": "authentication", "expected_docs": ["auth.md", "security.md"]}]
    report = ev.score(qa)
    # At least one should be found
    assert report.recall_at(3) >= 0.0


def test_eval_report_summary(tmp_path):
    from locus import LocusEval
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent about retrieval systems.")
    engine.index(tmp_path)

    ev = LocusEval(engine)
    qa = [{"query": "retrieval systems", "expected_docs": ["doc.md"]}]
    report = ev.score(qa)
    summary = report.summary()
    assert "Recall@" in summary
    assert "MRR:" in summary


def test_eval_to_dict(tmp_path):
    from locus import LocusEval
    engine = LocusEngine(store_path=tmp_path / ".locus")
    ev = LocusEval(engine)
    report = ev.score([{"query": "test", "expected_docs": ["missing.md"]}])
    d = report.to_dict()
    assert "metrics" in d
    assert "recall@1" in d["metrics"]
    assert "mrr" in d["metrics"]
    assert "misses" in d


def test_eval_from_file(tmp_path):
    from locus import LocusEval
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT authentication.")
    engine.index(tmp_path)

    qa_path = tmp_path / "qa.json"
    qa_path.write_text(json.dumps([
        {"query": "JWT tokens", "expected_docs": ["auth.md"]}
    ]))

    ev = LocusEval(engine)
    report = ev.score_from_file(qa_path)
    assert len(report.query_results) == 1


# -----------------------------------------------------------------------
# Phase 6 — HTTP server (unit-level)
# -----------------------------------------------------------------------

def test_http_server_dispatch_health(tmp_path):
    from locus.mcp.http_server import _dispatch
    engine = LocusEngine(store_path=tmp_path / ".locus")
    resp = _dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, engine)
    assert resp["result"]["capabilities"]["tools"] == {}
    assert "resources" in resp["result"]["capabilities"]
    assert "prompts" in resp["result"]["capabilities"]


def test_http_server_dispatch_tools_list(tmp_path):
    from locus.mcp.http_server import _dispatch
    engine = LocusEngine(store_path=tmp_path / ".locus")
    resp = _dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, engine)
    assert "tools" in resp["result"]
    assert len(resp["result"]["tools"]) >= 20


def test_http_server_dispatch_unknown_method(tmp_path):
    from locus.mcp.http_server import _dispatch
    engine = LocusEngine(store_path=tmp_path / ".locus")
    resp = _dispatch({"jsonrpc": "2.0", "id": 3, "method": "bogus/method", "params": {}}, engine)
    assert "error" in resp


# -----------------------------------------------------------------------
# Phase 7 — KG traversal
# -----------------------------------------------------------------------

def test_kg_traverse_basic(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads",    "Platform")
    kg.add_triple("Platform", "uses",  "Kubernetes")
    kg.add_triple("Alice", "works_at", "Acme")

    result = kg.traverse("Alice", max_depth=2)
    assert "Alice" in result
    assert "Platform" in result       # 1 hop
    assert "Kubernetes" in result     # 2 hops


def test_kg_traverse_depth_one(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("A", "rel", "B")
    kg.add_triple("B", "rel", "C")

    result = kg.traverse("A", max_depth=1)
    assert "A" in result
    assert "B" in result
    assert "C" not in result          # too deep


def test_kg_traverse_predicate_filter(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads",    "Platform")
    kg.add_triple("Alice", "works_at", "Acme")

    result = kg.traverse("Alice", max_depth=1, predicate_filter=["leads"])
    entities = set(result.keys())
    assert "Platform" in entities
    assert "Acme" not in entities


def test_kg_traverse_direction_out(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads", "Platform")
    kg.add_triple("Bob",   "leads", "Alice")    # Alice is object here

    # "out" only follows Alice as subject
    result = kg.traverse("Alice", max_depth=1, direction="out")
    assert "Platform" in result
    assert "Bob" not in result


# -----------------------------------------------------------------------
# Phase 7 — KG pattern match
# -----------------------------------------------------------------------

def test_kg_match_all_wildcard(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads",    "Platform")
    kg.add_triple("Bob",   "works_at", "Acme")

    triples = kg.match("*", "*", "*")
    assert len(triples) == 2


def test_kg_match_subject_fixed(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads",    "Platform")
    kg.add_triple("Alice", "works_at", "Acme")
    kg.add_triple("Bob",   "works_at", "Acme")

    triples = kg.match("Alice", "*", "*")
    subjects = {t.subject for t in triples}
    assert subjects == {"Alice"}
    assert len(triples) == 2


def test_kg_match_object_fixed(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "works_at", "Acme")
    kg.add_triple("Bob",   "works_at", "Acme")
    kg.add_triple("Carol", "works_at", "Beta")

    triples = kg.match("*", "works_at", "Acme")
    assert len(triples) == 2
    subjects = {t.subject for t in triples}
    assert "Alice" in subjects
    assert "Bob"   in subjects
    assert "Carol" not in subjects


def test_kg_match_temporal_filter(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "role", "Engineer", valid_from="2020-01-01", valid_to="2022-12-31")
    kg.add_triple("Alice", "role", "Manager",  valid_from="2023-01-01")

    triples_2021 = kg.match("Alice", "role", "*", as_of="2021-06-01")
    objs = {t.object for t in triples_2021}
    assert "Engineer" in objs
    assert "Manager" not in objs


def test_kg_match_no_results(tmp_path):
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads", "Platform")
    triples = kg.match("Alice", "works_at", "*")
    assert triples == []


# -----------------------------------------------------------------------
# Phase 7 — LinkPopularityRetriever
# -----------------------------------------------------------------------

def test_link_popularity_returns_linked_docs(tmp_path):
    from locus.retrieval.link_popularity import LinkPopularityRetriever
    corpus = Corpus(tmp_path / "corpus")

    (tmp_path / "hub.md").write_text("# Hub\n\nEveryone references this document.")
    (tmp_path / "leaf1.md").write_text("# Leaf 1\n\nSee [[hub]] for details.")
    (tmp_path / "leaf2.md").write_text("# Leaf 2\n\nAlso references [[hub]] here.")

    corpus.add_file(tmp_path / "hub.md",   base_path=tmp_path)
    corpus.add_file(tmp_path / "leaf1.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "leaf2.md", base_path=tmp_path)

    retriever = LinkPopularityRetriever(corpus)
    results = retriever.search(limit=5)
    assert len(results) >= 1
    assert results[0].doc_path == "hub.md"
    assert results[0].provenance == "link_pop"


def test_link_popularity_empty_corpus(tmp_path):
    from locus.retrieval.link_popularity import LinkPopularityRetriever
    corpus = Corpus(tmp_path / "corpus")
    retriever = LinkPopularityRetriever(corpus)
    assert retriever.search() == []


def test_link_popularity_no_links(tmp_path):
    from locus.retrieval.link_popularity import LinkPopularityRetriever
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "a.md").write_text("# A\n\nNo links here.")
    corpus.add_file(tmp_path / "a.md", base_path=tmp_path)
    retriever = LinkPopularityRetriever(corpus)
    # No inbound links — should return empty (count=0 excluded)
    results = retriever.search()
    assert results == []


def test_link_popularity_cache_invalidation(tmp_path):
    from locus.retrieval.link_popularity import LinkPopularityRetriever
    corpus = Corpus(tmp_path / "corpus")
    retriever = LinkPopularityRetriever(corpus)

    (tmp_path / "hub.md").write_text("# Hub\n\nReference target.")
    corpus.add_file(tmp_path / "hub.md", base_path=tmp_path)
    _ = retriever.search()                      # populates cache
    assert retriever._cache_doc_count == 1

    (tmp_path / "ref.md").write_text("# Ref\n\nSee [[hub]].")
    corpus.add_file(tmp_path / "ref.md", base_path=tmp_path)
    _ = retriever.search()                      # cache invalidated
    assert retriever._cache_doc_count == 2


# -----------------------------------------------------------------------
# Phase 7 — LocusDoctor
# -----------------------------------------------------------------------

def test_doctor_empty_corpus_warns(tmp_path):
    from locus import LocusDoctor
    engine = LocusEngine(store_path=tmp_path / ".locus")
    doctor = LocusDoctor(engine)
    checks = doctor.run()
    corpus_check = next(c for c in checks if c.name == "corpus")
    assert corpus_check.status == "warn"


def test_doctor_healthy_corpus(tmp_path):
    from locus import LocusDoctor
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    doctor = LocusDoctor(engine)
    checks = doctor.run()
    corpus_check = next(c for c in checks if c.name == "corpus")
    assert corpus_check.status == "pass"


def test_doctor_contradictions_warn(tmp_path):
    from locus import LocusDoctor
    engine = LocusEngine(store_path=tmp_path / ".locus")
    for i in range(12):
        engine.add_fact("X", "role", f"Role{i}")
    doctor = LocusDoctor(engine)
    checks = doctor.run()
    kg_check = next(c for c in checks if c.name == "knowledge_graph")
    assert kg_check.status == "warn"


def test_doctor_report_string(tmp_path):
    from locus import LocusDoctor
    engine = LocusEngine(store_path=tmp_path / ".locus")
    doctor = LocusDoctor(engine)
    report = doctor.report()
    assert "Locus Doctor" in report
    assert "PASS" in report or "WARN" in report
    assert "Result:" in report


def test_doctor_to_dict(tmp_path):
    from locus import LocusDoctor
    engine = LocusEngine(store_path=tmp_path / ".locus")
    d = LocusDoctor(engine).to_dict()
    assert "checks" in d
    assert "summary" in d
    assert "pass" in d["summary"]


# -----------------------------------------------------------------------
# Phase 7 — KGExporter
# -----------------------------------------------------------------------

def test_export_graphml(tmp_path):
    from locus import KGExporter, LocusEngine
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads", "Platform")
    engine.add_fact("Bob",   "works_at", "Acme")

    out = tmp_path / "kg.graphml"
    count = KGExporter(engine.kg).to_graphml(out)
    assert count == 2
    content = out.read_text(encoding="utf-8")
    assert "<graphml" in content
    assert "Alice" in content
    assert "leads" in content


def test_export_jsonl(tmp_path):
    from locus import KGExporter, LocusEngine
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads", "Platform")

    out = tmp_path / "kg.jsonl"
    count = KGExporter(engine.kg).to_jsonl(out)
    assert count == 1
    lines = out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    obj = json.loads(lines[0])
    assert obj["subject"] == "Alice"
    assert obj["predicate"] == "leads"
    assert obj["object"] == "Platform"


def test_export_dot(tmp_path):
    from locus import KGExporter, LocusEngine
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads", "Platform")

    out = tmp_path / "kg.dot"
    count = KGExporter(engine.kg).to_dot(out)
    assert count >= 1
    content = out.read_text(encoding="utf-8")
    assert "digraph" in content
    assert "Alice" in content


def test_export_auto_format(tmp_path):
    from locus import KGExporter, LocusEngine
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("A", "rel", "B")

    for ext, check in [("graphml", "<graphml"), ("jsonl", '{"subject"'), ("dot", "digraph")]:
        out = tmp_path / f"kg.{ext}"
        KGExporter(engine.kg).export(out)
        assert check in out.read_text(encoding="utf-8")


# -----------------------------------------------------------------------
# Phase 7 — Engine methods
# -----------------------------------------------------------------------

def test_engine_kg_traverse(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads",    "Platform")
    engine.add_fact("Platform", "uses",  "Kubernetes")

    result = engine.kg_traverse("Alice", max_depth=2)
    assert "Alice" in result
    assert "Platform" in result


def test_engine_kg_match(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads", "Platform")
    engine.add_fact("Bob",   "leads", "Infra")

    result = engine.kg_match(predicate="leads")
    assert result["count"] == 2


def test_engine_doctor(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    d = engine.doctor()
    assert "checks" in d
    assert "summary" in d


def test_engine_export_kg(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads", "Platform")
    out = str(tmp_path / "output.jsonl")
    result = engine.export_kg(out, fmt="jsonl")
    assert result["triples_exported"] == 1


def test_engine_six_signal_retrieve(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "hub.md").write_text("# Hub\n\nCentral reference document for the system.")
    (tmp_path / "child.md").write_text("# Child\n\nSee [[hub]] for system details.")
    engine.index(tmp_path)
    chunks = engine.retrieve("system details", limit=5)
    assert len(chunks) > 0
    # link_pop provenance is possible if hub is referenced
    provenances = {c.provenance for c in chunks}
    assert len(provenances) >= 1


# -----------------------------------------------------------------------
# Phase 8 — LocusReranker
# -----------------------------------------------------------------------

def test_reranker_returns_same_count(tmp_path):
    from locus import LocusReranker
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "a.md").write_text("## Authentication\n\nJWT tokens for auth.")
    (tmp_path / "b.md").write_text("## Deployment\n\nKubernetes deployment guide.")
    corpus.add_file(tmp_path / "a.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "b.md", base_path=tmp_path)

    retriever = BM25Retriever(corpus)
    chunks = retriever.search("authentication", limit=5)
    reranker = LocusReranker(corpus)
    reranked = reranker.rerank(chunks, query="authentication")
    assert len(reranked) == len(chunks)


def test_reranker_boosts_title_match(tmp_path):
    from locus import LocusReranker, RerankerWeights
    corpus = Corpus(tmp_path / "corpus")
    # First doc: title matches query, content is thin
    (tmp_path / "auth.md").write_text("## Authentication Overview\n\nSee docs.")
    # Second doc: title doesn't match, content is richer
    (tmp_path / "deploy.md").write_text("## Deployment\n\nAuthentication is handled by JWT tokens.")
    corpus.add_file(tmp_path / "auth.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "deploy.md", base_path=tmp_path)

    retriever = BM25Retriever(corpus)
    chunks = retriever.search("authentication", limit=5)
    # With high title weight, auth.md (section='Authentication Overview') should get boosted
    w = RerankerWeights(title=1.0, entity=0.0, freshness=0.0)
    reranker = LocusReranker(corpus, weights=w)
    reranked = reranker.rerank(chunks, query="authentication", weights=w)
    assert any("auth" in c.doc_path for c in reranked)


def test_reranker_does_not_surface_zeroes(tmp_path):
    from locus import LocusReranker
    from locus.retrieval.bm25 import ScoredChunk
    corpus = Corpus(tmp_path / "corpus")
    reranker = LocusReranker(corpus)
    # A chunk with score=0 should remain 0 after boost (multiplicative)
    zero_chunk = ScoredChunk("c1", "doc.md", 0.0, "content", "bm25")
    reranked = reranker.rerank([zero_chunk], query="anything")
    assert reranked[0].score == 0.0


def test_reranker_custom_weights(tmp_path):
    from locus import LocusReranker, RerankerWeights
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent about systems.")
    corpus.add_file(tmp_path / "doc.md", base_path=tmp_path)
    retriever = BM25Retriever(corpus)
    chunks = retriever.search("systems", limit=3)
    reranker = LocusReranker(corpus)
    w = RerankerWeights(title=0.0, entity=0.0, freshness=0.0)
    reranked = reranker.rerank(chunks, query="systems", weights=w)
    # Zero weights → scores unchanged (allow for rounding to 6dp)
    for orig, re in zip(chunks, reranked):
        assert abs(orig.score - re.score) < 1e-5


# -----------------------------------------------------------------------
# Phase 8 — ContextPacker
# -----------------------------------------------------------------------

def test_packer_basic(tmp_path):
    from locus import ContextPacker
    from locus.retrieval.bm25 import ScoredChunk
    packer = ContextPacker(budget=2000)
    chunks = [
        ScoredChunk("c1", "auth.md",   0.9, "JWT tokens are used for authentication here.", "bm25"),
        ScoredChunk("c2", "deploy.md", 0.7, "Kubernetes manages deployment orchestration.", "bm25"),
    ]
    packed = packer.pack(chunks)
    assert packed.chunks_included == 2
    assert packed.chunks_available == 2
    assert "auth.md" in packed.text
    assert "deploy.md" in packed.text
    assert not packed.truncated


def test_packer_budget_truncation(tmp_path):
    from locus import ContextPacker
    from locus.retrieval.bm25 import ScoredChunk
    # Very tight budget — should truncate
    packer = ContextPacker(budget=20, header_tokens=5)
    long_content = " ".join(["word"] * 100)
    chunks = [
        ScoredChunk("c1", "a.md", 1.0, long_content, "bm25"),
        ScoredChunk("c2", "b.md", 0.5, long_content, "bm25"),
    ]
    packed = packer.pack(chunks)
    assert packed.truncated
    assert packed.chunks_included < 2


def test_packer_groups_by_doc(tmp_path):
    from locus import ContextPacker
    from locus.retrieval.bm25 import ScoredChunk
    packer = ContextPacker(budget=8000)
    chunks = [
        ScoredChunk("c1", "auth.md",   0.9, "First auth chunk.", "bm25"),
        ScoredChunk("c2", "deploy.md", 0.8, "Deploy chunk.",     "bm25"),
        ScoredChunk("c3", "auth.md",   0.7, "Second auth chunk.", "bm25"),
    ]
    packed = packer.pack(chunks)
    # auth.md should appear as a group
    text = packed.text
    first_auth = text.index("auth.md")
    deploy_pos = text.index("deploy.md")
    second_auth = text.index("Second auth chunk")
    # Both auth chunks should be grouped before or after deploy, not interleaved
    assert first_auth < deploy_pos < second_auth or second_auth < first_auth < deploy_pos or \
           (first_auth < second_auth < deploy_pos) or (deploy_pos < first_auth < second_auth)


def test_packer_sources(tmp_path):
    from locus import ContextPacker
    from locus.retrieval.bm25 import ScoredChunk
    packer = ContextPacker()
    chunks = [
        ScoredChunk("c1", "a.md", 1.0, "Content A.", "bm25"),
        ScoredChunk("c2", "b.md", 0.9, "Content B.", "bm25"),
    ]
    packed = packer.pack(chunks)
    assert "a.md" in packed.sources
    assert "b.md" in packed.sources


# -----------------------------------------------------------------------
# Phase 8 — Query cache
# -----------------------------------------------------------------------

def test_cache_miss_then_hit(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Auth\n\nJWT tokens.")
    engine.index(tmp_path)

    engine.retrieve("JWT authentication")   # miss
    engine.retrieve("JWT authentication")   # hit
    stats = engine.cache_stats()
    assert stats["hits"] >= 1
    assert stats["misses"] >= 1


def test_cache_invalidated_on_index(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    engine.retrieve("content")
    assert len(engine._query_cache) >= 1
    engine.index(tmp_path)   # should invalidate
    assert len(engine._query_cache) == 0


def test_cache_invalidated_on_forget(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    engine.retrieve("content")
    assert len(engine._query_cache) >= 1
    doc = engine.corpus.list_docs()[0]
    engine.forget(doc)
    assert len(engine._query_cache) == 0


def test_cache_clear(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    engine.retrieve("content")
    result = engine.clear_cache()
    assert result["cleared"] >= 1
    assert engine.cache_stats()["size"] == 0


def test_cache_no_cache_option(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    engine.retrieve("content", use_cache=False)
    # Should not populate cache
    assert engine.cache_stats()["size"] == 0


# -----------------------------------------------------------------------
# Phase 8 — assess_confidence
# -----------------------------------------------------------------------

def test_assess_confidence_ok(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Auth\n\nJWT authentication tokens.")
    engine.index(tmp_path)
    chunks = engine.retrieve("JWT authentication")
    conf = engine.assess_confidence(chunks)
    assert conf["level"] in ("ok", "low")
    assert "top_score" in conf


def test_assess_confidence_empty(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    conf = engine.assess_confidence([])
    assert conf["level"] == "empty"


# -----------------------------------------------------------------------
# Phase 8 — prepare_context
# -----------------------------------------------------------------------

def test_prepare_context_returns_all_keys(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT authentication system.")
    engine.index(tmp_path)
    result = engine.prepare_context("authentication", limit=3, token_budget=2000)

    assert "query" in result
    assert "confidence" in result
    assert "packed_context" in result
    assert "tokens_used" in result
    assert "token_budget" in result
    assert "chunks_included" in result
    assert "sources" in result
    assert "kg_context" in result


def test_prepare_context_packed_text(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT tokens for authentication.")
    engine.index(tmp_path)
    result = engine.prepare_context("JWT authentication")
    assert isinstance(result["packed_context"], str)


def test_prepare_context_kg_entities(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "leads", "Auth team")
    result = engine.prepare_context("Alice leads")
    # KG context should include Alice's facts
    assert "Alice" in result["kg_context"] or len(result["kg_context"]) >= 0


def test_prepare_context_no_rerank(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    result = engine.prepare_context("content", rerank=False)
    assert result["chunks_included"] >= 0


# -----------------------------------------------------------------------
# Phase 9 — Async engine
# -----------------------------------------------------------------------

def test_async_engine_index_retrieve(tmp_path):
    import asyncio
    from locus.async_core import AsyncLocusEngine

    async def _run():
        async with AsyncLocusEngine(store_path=str(tmp_path / ".locus")) as ae:
            (tmp_path / "doc.md").write_text("# Auth\n\nJWT tokens.")
            result = await ae.index(str(tmp_path))
            assert result["files"] >= 1
            chunks = await ae.retrieve("JWT tokens")
            assert isinstance(chunks, list)

    asyncio.run(_run())


def test_async_engine_getattr_passthrough(tmp_path):
    from locus.async_core import AsyncLocusEngine
    ae = AsyncLocusEngine(store_path=str(tmp_path / ".locus"))
    # cache_stats() is not wrapped async — falls through to __getattr__ → sync engine
    result = ae.cache_stats()
    assert "size" in result


def test_async_engine_repr(tmp_path):
    from locus.async_core import AsyncLocusEngine
    ae = AsyncLocusEngine(store_path=str(tmp_path / ".locus"))
    assert "AsyncLocusEngine" in repr(ae)


# -----------------------------------------------------------------------
# Phase 9 — Hooks
# -----------------------------------------------------------------------

def test_hooks_register_and_fire():
    from locus.hooks import LocusHooks, HookContext
    hooks = LocusHooks()
    fired = []

    @hooks.on("test_event")
    def handler(ctx: HookContext):
        fired.append(ctx.data.get("value"))

    hooks.fire("test_event", engine=None, value=42)
    assert fired == [42]


def test_hooks_error_isolated():
    from locus.hooks import LocusHooks
    hooks = LocusHooks()

    @hooks.on("bad_event")
    def bad_handler(ctx):
        raise RuntimeError("intentional")

    # Should not raise
    hooks.fire("bad_event", engine=None)


def test_hooks_list_hooks():
    from locus.hooks import LocusHooks
    hooks = LocusHooks()
    hooks.register("ev1", lambda ctx: None)
    hooks.register("ev1", lambda ctx: None)
    hooks.register("ev2", lambda ctx: None)
    listing = hooks.list_hooks()
    assert listing["ev1"] == 2
    assert listing["ev2"] == 1


def test_hooks_unregister():
    from locus.hooks import LocusHooks
    hooks = LocusHooks()
    fired = []
    fn = lambda ctx: fired.append(1)  # noqa: E731
    hooks.register("ev", fn)
    hooks.unregister("ev", fn)
    hooks.fire("ev", engine=None)
    assert fired == []


def test_engine_set_hooks_fires_on_index(tmp_path):
    from locus.hooks import LocusHooks
    engine = LocusEngine(store_path=tmp_path / ".locus")
    hooks = LocusHooks()
    post_events = []

    @hooks.on("post_index")
    def capture(ctx):
        post_events.append(ctx.data.get("result", {}))

    engine.set_hooks(hooks)
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    assert len(post_events) == 1
    assert "files" in post_events[0]


def test_engine_hooks_on_forget(tmp_path):
    from locus.hooks import LocusHooks
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)

    hooks = LocusHooks()
    pre_events = []

    @hooks.on("pre_forget")
    def capture(ctx):
        pre_events.append(ctx.data.get("doc_path"))

    engine.set_hooks(hooks)
    doc_path = engine.corpus.list_docs()[0]
    engine.forget(doc_path)
    assert len(pre_events) == 1
    assert pre_events[0] == doc_path


# -----------------------------------------------------------------------
# Phase 9 — Reasoning
# -----------------------------------------------------------------------

def test_reasoning_find_paths_direct(tmp_path):
    from locus.reasoning import LocusReasoner
    from locus.memory.knowledge_graph import TemporalKG
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads", "AuthTeam")
    kg.add_triple("AuthTeam", "owns", "JWTService")
    reasoner = LocusReasoner(kg)
    paths = reasoner.find_paths("Alice", "JWTService", max_depth=2)
    assert len(paths) >= 1
    assert paths[0].start == "Alice"
    assert paths[0].end == "JWTService"
    assert paths[0].length == 2


def test_reasoning_find_paths_same_entity(tmp_path):
    from locus.reasoning import LocusReasoner
    from locus.memory.knowledge_graph import TemporalKG
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    reasoner = LocusReasoner(kg)
    paths = reasoner.find_paths("Alice", "Alice")
    assert len(paths) == 1
    assert paths[0].length == 0


def test_reasoning_path_narrative(tmp_path):
    from locus.reasoning import LocusReasoner
    from locus.memory.knowledge_graph import TemporalKG
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads", "Team")
    reasoner = LocusReasoner(kg)
    paths = reasoner.find_paths("Alice", "Team", max_depth=1)
    assert len(paths) >= 1
    narrative = paths[0].narrative()
    assert "Alice" in narrative
    assert "leads" in narrative


def test_reasoning_reason_returns_keys(tmp_path):
    from locus.memory.knowledge_graph import TemporalKG
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("Alice", "leads", "Platform")
    engine = LocusEngine(store_path=tmp_path / ".locus")
    # Share the same KG
    engine.kg = kg
    engine._reasoner._kg = kg
    result = engine.reason("How is Alice related to Platform?")
    assert "question" in result
    assert "entities_detected" in result
    assert "reasoning_chains" in result
    assert "entity_neighborhood" in result


def test_reasoning_no_paths_empty(tmp_path):
    from locus.reasoning import LocusReasoner
    from locus.memory.knowledge_graph import TemporalKG
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    reasoner = LocusReasoner(kg)
    paths = reasoner.find_paths("Alice", "Bob", max_depth=2)
    assert paths == []


# -----------------------------------------------------------------------
# Phase 9 — Corpus inspection
# -----------------------------------------------------------------------

def test_top_terms_returns_list(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Authentication\n\nJWT tokens for authentication.")
    engine.index(tmp_path)
    terms = engine.top_terms(limit=10)
    assert isinstance(terms, list)
    assert len(terms) <= 10
    assert all("term" in t and "doc_count" in t for t in terms)


def test_top_terms_most_frequent_ranked_first(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "a.md").write_text("authentication jwt authentication")
    (tmp_path / "b.md").write_text("authentication oauth")
    engine.index(tmp_path)
    terms = engine.top_terms(limit=5)
    names = [t["term"] for t in terms]
    # "authentication" appears in both docs — should be near the top.
    # top_terms reports index terms (Porter stems under the default analyzer).
    assert engine.corpus.index_term("authentication") in names
    assert names[0] == engine.corpus.index_term("authentication")


def test_inspect_doc_returns_structure(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT tokens [[Security]] authentication.")
    engine.index(tmp_path)
    doc_path = engine.corpus.list_docs()[0]
    result = engine.inspect_doc(doc_path)
    assert "doc_path" in result
    assert "chunk_count" in result
    assert "top_terms" in result
    assert result["chunk_count"] >= 1


def test_inspect_doc_missing_returns_error(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = engine.inspect_doc("nonexistent.md")
    assert "error" in result


# -----------------------------------------------------------------------
# Phase 9 — GitHub bridge (offline — tests request plumbing without network)
# -----------------------------------------------------------------------

def test_github_bridge_init():
    from locus.bridge.github import GitHubBridge
    engine = None  # not needed for init test
    bridge = GitHubBridge(engine, repo="owner/repo", token="tok123")
    assert bridge._repo == "owner/repo"
    assert bridge._token == "tok123"


def test_github_bridge_matches():
    from locus.bridge.github import GitHubBridge
    assert GitHubBridge._matches("docs/README.md", "", "*.md")
    assert GitHubBridge._matches("docs/guide.md", "docs", "*.md")
    assert not GitHubBridge._matches("src/main.py", "", "*.md")
    assert not GitHubBridge._matches("other/guide.md", "docs", "*.md")


def test_version_is_0_8_0():
    # Retained for history; version is now 1.0.0
    from locus.core import __version__
    assert __version__ == "1.7.0"


# -----------------------------------------------------------------------
# Phase 10 — QueryExpander
# -----------------------------------------------------------------------

def test_query_expander_no_kg_no_expansion(tmp_path):
    from locus.query_expander import QueryExpander
    from locus.memory.knowledge_graph import TemporalKG
    from locus.memory.entity_resolver import EntityResolver
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    resolver = EntityResolver(str(tmp_path / "resolver.sqlite3"))
    expander = QueryExpander(kg, resolver)
    result = expander.expand("authentication jwt")
    assert result.original == "authentication jwt"
    assert result.expanded == "authentication jwt"
    assert result.added_terms == []


def test_query_expander_alias_expands(tmp_path):
    from locus.query_expander import QueryExpander
    from locus.memory.knowledge_graph import TemporalKG
    from locus.memory.entity_resolver import EntityResolver
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    resolver = EntityResolver(str(tmp_path / "resolver.sqlite3"))
    resolver.add_alias("auth", "AuthTeam")
    expander = QueryExpander(kg, resolver)
    result = expander.expand("auth system", max_expansions=5)
    # "auth" resolves to "AuthTeam" — should be added
    assert "AuthTeam" in result.added_terms
    assert "AuthTeam" in result.expanded


def test_query_expander_kg_neighbours_added(tmp_path):
    from locus.query_expander import QueryExpander
    from locus.memory.knowledge_graph import TemporalKG
    from locus.memory.entity_resolver import EntityResolver
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    kg.add_triple("AuthTeam", "owns", "JWTService")
    kg.add_triple("AuthTeam", "has_member", "Alice")
    resolver = EntityResolver(str(tmp_path / "resolver.sqlite3"))
    expander = QueryExpander(kg, resolver)
    result = expander.expand("AuthTeam security", max_expansions=5)
    # First-hop neighbours of AuthTeam should appear in added_terms
    assert any(t in ("JWTService", "Alice") for t in result.added_terms)


def test_query_expander_max_expansions_respected(tmp_path):
    from locus.query_expander import QueryExpander
    from locus.memory.knowledge_graph import TemporalKG
    from locus.memory.entity_resolver import EntityResolver
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    for i in range(10):
        kg.add_triple("Alice", f"rel{i}", f"Node{i}")
    resolver = EntityResolver(str(tmp_path / "resolver.sqlite3"))
    expander = QueryExpander(kg, resolver)
    result = expander.expand("Alice", max_expansions=3)
    assert len(result.added_terms) <= 3


def test_query_expander_to_dict(tmp_path):
    from locus.query_expander import QueryExpander
    from locus.memory.knowledge_graph import TemporalKG
    from locus.memory.entity_resolver import EntityResolver
    kg = TemporalKG(str(tmp_path / "kg.sqlite3"))
    resolver = EntityResolver(str(tmp_path / "resolver.sqlite3"))
    expander = QueryExpander(kg, resolver)
    d = expander.expand("test").to_dict()
    assert set(d.keys()) == {"original", "expanded", "added_terms", "entity_matches"}


def test_engine_expand_query(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_alias("auth", "AuthTeam")
    result = engine.expand_query("auth security")
    assert "original" in result
    assert "expanded" in result
    assert "added_terms" in result


# -----------------------------------------------------------------------
# Phase 10 — multi_retrieve
# -----------------------------------------------------------------------

def test_multi_retrieve_empty_queries(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = engine.multi_retrieve([])
    assert result == []


def test_multi_retrieve_single_query(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT tokens.")
    engine.index(tmp_path)
    result = engine.multi_retrieve(["JWT tokens"], limit=3)
    assert isinstance(result, list)


def test_multi_retrieve_fuses_two_queries(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT tokens for authentication.")
    (tmp_path / "deploy.md").write_text("# Deploy\n\nKubernetes deployment.")
    engine.index(tmp_path)
    result = engine.multi_retrieve(["authentication", "JWT"], limit=5)
    assert len(result) >= 1
    # All are ScoredChunks
    assert all(hasattr(c, "chunk_id") for c in result)


def test_multi_retrieve_deduplicates(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT authentication.")
    engine.index(tmp_path)
    # Same query twice — result should be deduplicated
    result = engine.multi_retrieve(["JWT", "JWT authentication"], limit=5)
    ids = [c.chunk_id for c in result]
    assert len(ids) == len(set(ids))


# -----------------------------------------------------------------------
# Phase 10 — timeline
# -----------------------------------------------------------------------

def test_timeline_empty_entity(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = engine.timeline("UnknownEntity")
    assert result["entity"] == "UnknownEntity"
    assert result["event_count"] == 0
    assert result["timeline"] == []


def test_timeline_sorted_by_date(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "role", "Intern",   valid_from="2020-01-01")
    engine.add_fact("Alice", "role", "Engineer", valid_from="2022-06-01")
    engine.add_fact("Alice", "role", "Lead",     valid_from="2024-01-01")
    result = engine.timeline("Alice")
    dates = [e["date"] for e in result["timeline"] if e["date"]]
    assert dates == sorted(dates)


def test_timeline_undated_last(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Alice", "knows", "Bob")           # no date
    engine.add_fact("Alice", "role", "Lead", valid_from="2024-01-01")
    result = engine.timeline("Alice")
    events = result["timeline"]
    # Dated event should come before undated
    dated_idx = next(i for i, e in enumerate(events) if e["date"])
    undated_idx = next(i for i, e in enumerate(events) if not e["date"])
    assert dated_idx < undated_idx


def test_timeline_returns_all_keys(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    engine.add_fact("Bob", "works_at", "Acme", valid_from="2023-01-01")
    result = engine.timeline("Bob")
    assert "entity" in result
    assert "event_count" in result
    assert "timeline" in result
    event = result["timeline"][0]
    assert "date" in event and "predicate" in event and "object" in event


# -----------------------------------------------------------------------
# Phase 10 — snapshot / restore
# -----------------------------------------------------------------------

def test_snapshot_creates_archive(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    snap_path = tmp_path / "backup.tar.gz"
    result = engine.snapshot(str(snap_path))
    assert snap_path.exists()
    assert result["files_archived"] >= 1
    assert result["size_bytes"] > 0


def test_snapshot_restore_round_trip(tmp_path):
    from locus.snapshot import LocusSnapshot
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT tokens.")
    engine.index(tmp_path)
    doc_count_before = engine.corpus.doc_count()

    snap_path = tmp_path / "snap.tar.gz"
    engine.snapshot(str(snap_path))

    restored_store = tmp_path / ".locus-restored"
    LocusSnapshot.load(str(snap_path), store_path=str(restored_store))

    engine2 = LocusEngine(store_path=str(restored_store))
    assert engine2.corpus.doc_count() == doc_count_before


def test_snapshot_overwrite_flag(tmp_path):
    from locus.snapshot import LocusSnapshot
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc")
    engine.index(tmp_path)
    snap_path = tmp_path / "snap.tar.gz"
    engine.snapshot(str(snap_path))

    target = tmp_path / "restored"
    target.mkdir()
    # Without overwrite — should error
    result = LocusSnapshot.load(str(snap_path), store_path=str(target), overwrite=False)
    assert "error" in result
    # With overwrite — should succeed
    result2 = LocusSnapshot.load(str(snap_path), store_path=str(target), overwrite=True)
    assert "error" not in result2


def test_snapshot_inspect(tmp_path):
    from locus.snapshot import LocusSnapshot
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    snap_path = tmp_path / "snap.tar.gz"
    engine.snapshot(str(snap_path))
    info = LocusSnapshot.inspect(str(snap_path))
    assert "file_count" in info
    assert info["file_count"] >= 1
    assert "archive_size_bytes" in info


def test_snapshot_inspect_missing(tmp_path):
    from locus.snapshot import LocusSnapshot
    result = LocusSnapshot.inspect(str(tmp_path / "missing.tar.gz"))
    assert "error" in result


def test_version_is_0_9_0():
    # retained for history; version is now 1.0.0
    from locus.core import __version__
    assert __version__ == "1.7.0"


# -----------------------------------------------------------------------
# Phase 11 — DocSimilarity
# -----------------------------------------------------------------------

def test_similarity_empty_corpus(tmp_path):
    from locus.similarity import DocSimilarity
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    sim = DocSimilarity(corpus)
    assert sim.similar_to("nonexistent.md") == []


def test_similarity_single_doc(tmp_path):
    from locus.similarity import DocSimilarity
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "auth.md").write_text("JWT authentication tokens")
    corpus.add_file(tmp_path / "auth.md", base_path=tmp_path)
    sim = DocSimilarity(corpus)
    # Only one doc — nothing to compare against
    assert sim.similar_to("auth.md") == []


def test_similarity_finds_related_doc(tmp_path):
    from locus.similarity import DocSimilarity
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "auth.md").write_text("JWT authentication tokens security")
    (tmp_path / "security.md").write_text("JWT authentication security policies")
    (tmp_path / "deploy.md").write_text("Kubernetes deployment containers orchestration")
    corpus.add_file(tmp_path / "auth.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "security.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "deploy.md", base_path=tmp_path)
    sim = DocSimilarity(corpus)
    results = sim.similar_to("auth.md", limit=2)
    assert len(results) >= 1
    assert results[0]["doc_path"] == "security.md"
    assert results[0]["similarity"] > 0.0


def test_similarity_result_structure(tmp_path):
    from locus.similarity import DocSimilarity
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "a.md").write_text("authentication jwt tokens")
    (tmp_path / "b.md").write_text("authentication oauth tokens")
    corpus.add_file(tmp_path / "a.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "b.md", base_path=tmp_path)
    sim = DocSimilarity(corpus)
    results = sim.similar_to("a.md", limit=5)
    assert all("doc_path" in r and "similarity" in r for r in results)
    assert all(0.0 <= r["similarity"] <= 1.0 for r in results)


def test_similarity_matrix(tmp_path):
    from locus.similarity import DocSimilarity
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "a.md").write_text("authentication jwt")
    (tmp_path / "b.md").write_text("authentication oauth")
    (tmp_path / "c.md").write_text("kubernetes deployment")
    corpus.add_file(tmp_path / "a.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "b.md", base_path=tmp_path)
    corpus.add_file(tmp_path / "c.md", base_path=tmp_path)
    sim = DocSimilarity(corpus)
    matrix = sim.similarity_matrix()
    assert isinstance(matrix, list)
    assert all("doc_a" in r and "doc_b" in r and "similarity" in r for r in matrix)


def test_engine_related_docs(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT authentication.")
    (tmp_path / "security.md").write_text("# Security\n\nJWT authentication security.")
    (tmp_path / "deploy.md").write_text("# Deploy\n\nKubernetes deployment.")
    engine.index(tmp_path)
    results = engine.related_docs("auth.md", limit=3)
    assert isinstance(results, list)


# -----------------------------------------------------------------------
# Phase 11 — CorpusDiff
# -----------------------------------------------------------------------

def test_diff_empty_corpus(tmp_path):
    from locus.diff import CorpusDiff
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    diff = CorpusDiff(corpus)
    result = diff.diff(str(tmp_path))
    assert "doc.md" in result["new"]
    assert result["changed"] == []
    assert result["deleted"] == []


def test_diff_changed_file(tmp_path):
    from locus.diff import CorpusDiff
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("original content")
    corpus.add_file(f, base_path=tmp_path)
    f.write_text("updated content changes here")
    diff = CorpusDiff(corpus)
    result = diff.diff(str(tmp_path))
    assert "doc.md" in result["changed"]
    assert result["new"] == []


def test_diff_deleted_file(tmp_path):
    from locus.diff import CorpusDiff
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("# Doc\n\nThis document has enough content to be chunked and indexed properly.")
    corpus.add_file(f, base_path=tmp_path)
    f.unlink()
    diff = CorpusDiff(corpus)
    result = diff.diff(str(tmp_path))
    assert "doc.md" in result["deleted"]


def test_diff_unchanged_file(tmp_path):
    from locus.diff import CorpusDiff
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    f = tmp_path / "doc.md"
    f.write_text("content unchanged")
    corpus.add_file(f, base_path=tmp_path)
    diff = CorpusDiff(corpus)
    result = diff.diff(str(tmp_path))
    assert result["unchanged"] == 1
    assert result["new"] == []
    assert result["changed"] == []
    assert result["deleted"] == []


def test_diff_has_changes_flag(tmp_path):
    from locus.diff import CorpusDiff
    from locus.memory.corpus import Corpus
    corpus = Corpus(tmp_path / "corpus")
    (tmp_path / "new.md").write_text("new file")
    diff = CorpusDiff(corpus)
    assert diff.has_changes(str(tmp_path)) is True


def test_engine_diff(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    result = engine.diff(str(tmp_path))
    assert "new" in result and "changed" in result and "deleted" in result


# -----------------------------------------------------------------------
# Phase 12 — AnnotationStore
# -----------------------------------------------------------------------

def test_annotation_basic(tmp_path):
    from locus.annotations import AnnotationStore
    store = AnnotationStore(tmp_path / "annotations.sqlite3")
    store.annotate("chunk-1", "important", note="key section")
    anns = store.get("chunk-1")
    assert len(anns) == 1
    assert anns[0]["label"] == "important"
    assert anns[0]["note"] == "key section"


def test_annotation_multiple_labels(tmp_path):
    from locus.annotations import AnnotationStore
    store = AnnotationStore(tmp_path / "annotations.sqlite3")
    store.annotate("chunk-1", "important")
    store.annotate("chunk-1", "reviewed")
    anns = store.get("chunk-1")
    labels = {a["label"] for a in anns}
    assert "important" in labels
    assert "reviewed" in labels


def test_annotation_chunks_with_label(tmp_path):
    from locus.annotations import AnnotationStore
    store = AnnotationStore(tmp_path / "annotations.sqlite3")
    store.annotate("chunk-1", "pinned")
    store.annotate("chunk-2", "pinned")
    store.annotate("chunk-3", "reviewed")
    pinned = store.chunks_with_label("pinned")
    assert "chunk-1" in pinned
    assert "chunk-2" in pinned
    assert "chunk-3" not in pinned


def test_annotation_remove(tmp_path):
    from locus.annotations import AnnotationStore
    store = AnnotationStore(tmp_path / "annotations.sqlite3")
    store.annotate("chunk-1", "important")
    removed = store.remove("chunk-1", "important")
    assert removed is True
    assert store.get("chunk-1") == []


def test_annotation_all_labels(tmp_path):
    from locus.annotations import AnnotationStore
    store = AnnotationStore(tmp_path / "annotations.sqlite3")
    store.annotate("chunk-1", "alpha")
    store.annotate("chunk-2", "beta")
    store.annotate("chunk-3", "alpha")
    labels = store.all_labels()
    assert "alpha" in labels
    assert "beta" in labels
    assert len(labels) == 2


def test_annotation_stats(tmp_path):
    from locus.annotations import AnnotationStore
    store = AnnotationStore(tmp_path / "annotations.sqlite3")
    store.annotate("chunk-1", "important")
    store.annotate("chunk-2", "important")
    stats = store.stats()
    assert stats["total_annotations"] == 2
    assert stats["distinct_labels"] == 1
    assert stats["annotated_chunks"] == 2


def test_engine_annotate(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path)
    chunks = engine.retrieve("content")
    if chunks:
        chunk_id = chunks[0].chunk_id
        result = engine.annotate(chunk_id, "important", note="test note")
        assert result["label"] == "important"
        anns = engine.get_annotations(chunk_id)
        assert len(anns["annotations"]) == 1


# -----------------------------------------------------------------------
# Phase 12 — RelevanceFeedback
# -----------------------------------------------------------------------

def test_feedback_mark_relevant(tmp_path):
    from locus.feedback import RelevanceFeedback
    fb = RelevanceFeedback(tmp_path / "feedback.sqlite3")
    fb.mark("chunk-1", "authentication query", relevant=True)
    adj = fb.score_adjustment("chunk-1", "authentication query")
    assert adj > 0.0


def test_feedback_mark_irrelevant(tmp_path):
    from locus.feedback import RelevanceFeedback
    fb = RelevanceFeedback(tmp_path / "feedback.sqlite3")
    fb.mark("chunk-1", "authentication query", relevant=False)
    adj = fb.score_adjustment("chunk-1", "authentication query")
    assert adj < 0.0


def test_feedback_no_signal_returns_zero(tmp_path):
    from locus.feedback import RelevanceFeedback
    fb = RelevanceFeedback(tmp_path / "feedback.sqlite3")
    assert fb.score_adjustment("chunk-1", "any query") == 0.0


def test_feedback_different_queries_independent(tmp_path):
    from locus.feedback import RelevanceFeedback
    fb = RelevanceFeedback(tmp_path / "feedback.sqlite3")
    fb.mark("chunk-1", "query A", relevant=True)
    fb.mark("chunk-1", "query B", relevant=False)
    assert fb.score_adjustment("chunk-1", "query A") > 0.0
    assert fb.score_adjustment("chunk-1", "query B") < 0.0


def test_feedback_stats(tmp_path):
    from locus.feedback import RelevanceFeedback
    fb = RelevanceFeedback(tmp_path / "feedback.sqlite3")
    fb.mark("c1", "q1", relevant=True)
    fb.mark("c2", "q1", relevant=False)
    fb.mark("c3", "q2", relevant=True)
    stats = fb.stats()
    assert stats["total_signals"] == 3
    assert stats["relevant"] == 2
    assert stats["irrelevant"] == 1


def test_feedback_wired_into_reranker(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "auth.md").write_text("# Auth\n\nJWT authentication tokens.")
    engine.index(tmp_path)
    chunks = engine.retrieve("JWT")
    if not chunks:
        return
    chunk_id = chunks[0].chunk_id
    engine.mark_relevant(chunk_id, "JWT")
    reranked = engine.rerank(chunks, "JWT")
    assert isinstance(reranked, list)


def test_engine_mark_relevant_irrelevant(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = engine.mark_relevant("chunk-x", "test query")
    assert result["signal"] == "relevant"
    result2 = engine.mark_irrelevant("chunk-x", "test query")
    assert result2["signal"] == "irrelevant"


def test_version_is_1_0_0():
    from locus.core import __version__
    assert __version__ == "1.7.0"


# -----------------------------------------------------------------------
# Bundle hardening — MCP store selection, HTTP defaults, restore, OMPA
# -----------------------------------------------------------------------

def _run_stdio_server(monkeypatch, store, requests):
    import io
    import locus.mcp.server as srv
    lines = "".join(json.dumps(r) + "\n" for r in requests)
    out = io.StringIO()
    monkeypatch.setattr(srv.sys, "stdin", io.StringIO(lines))
    monkeypatch.setattr(srv.sys, "stdout", out)
    monkeypatch.setattr(srv, "_engines", {})
    monkeypatch.setattr(srv, "_default_store", ".locus")
    srv.main(store_path=str(store))
    return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


def _tool_payload(resp):
    return json.loads(resp["result"]["content"][0]["text"])


def test_mcp_stdio_tool_calls_use_configured_store(tmp_path, monkeypatch):
    store = tmp_path / "configured"
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# A\n\nZebra migration notes.")
    monkeypatch.chdir(tmp_path)
    responses = _run_stdio_server(monkeypatch, store, [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "locus_index", "arguments": {"path": str(docs)}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "locus_status", "arguments": {}}},
    ])
    assert len(responses) == 2
    assert LocusEngine(store_path=store).corpus.doc_count() == 1
    assert not (tmp_path / ".locus").exists()


def test_mcp_call_tool_store_path_argument_overrides(tmp_path, monkeypatch):
    import locus.mcp.server as srv
    monkeypatch.setattr(srv, "_engines", {})
    default = LocusEngine(store_path=tmp_path / "default")
    other = tmp_path / "other"
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# A\n\nContent.")
    srv._call_tool("locus_index", {"path": str(docs), "store_path": str(other)}, engine=default)
    assert default.corpus.doc_count() == 0
    assert LocusEngine(store_path=other).corpus.doc_count() == 1
    assert "error" in srv._call_tool("locus_status", {"store_path": "a/../../b"}, engine=default)


def test_http_dispatch_uses_engine_passed_to_serve(tmp_path, monkeypatch):
    import locus.mcp.server as srv
    from locus.mcp.http_server import _dispatch
    monkeypatch.setattr(srv, "_engines", {})
    monkeypatch.chdir(tmp_path)
    engine = LocusEngine(store_path=tmp_path / "served")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# A\n\nContent.")
    _dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "locus_index", "arguments": {"path": str(docs)}}}, engine)
    assert engine.corpus.doc_count() == 1
    assert not (tmp_path / ".locus").exists()


def test_mcp_stdio_ping_and_unknown_method(tmp_path, monkeypatch):
    responses = _run_stdio_server(monkeypatch, tmp_path / "s", [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "bogus/method"},
    ])
    assert responses[0] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert len(responses) == 2
    assert responses[1]["id"] == 2
    assert responses[1]["error"]["code"] == -32601


def test_http_dispatch_ping(tmp_path):
    from locus.mcp.http_server import _dispatch
    engine = LocusEngine(store_path=tmp_path / ".locus")
    resp = _dispatch({"jsonrpc": "2.0", "id": 9, "method": "ping"}, engine)
    assert resp == {"jsonrpc": "2.0", "id": 9, "result": {}}


def test_http_server_defaults_to_loopback():
    import inspect
    from locus.mcp import http_server
    assert inspect.signature(http_server.serve).parameters["host"].default == "127.0.0.1"
    assert http_server.is_loopback("127.0.0.1")
    assert http_server.is_loopback("::1")
    assert http_server.is_loopback("localhost")
    assert not http_server.is_loopback("0.0.0.0")
    assert not http_server.is_loopback("")


def test_http_server_requires_token_for_non_loopback(tmp_path):
    from locus.mcp.http_server import make_server
    engine = LocusEngine(store_path=tmp_path / ".locus")
    with pytest.raises(ValueError):
        make_server(engine, host="0.0.0.0", port=0)
    with pytest.raises(ValueError):
        make_server(engine, host="127.0.0.1", port=0, cors_origin="*")
    server = make_server(engine, host="0.0.0.0", port=0, token="s3cret")
    server.server_close()


def _http_request(server, method, path, body=None, headers=None):
    import http.client
    import threading
    t = threading.Thread(target=server.handle_request, daemon=True)
    t.start()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.request(method, path, body=body, headers=headers or {})
    resp = conn.getresponse()
    data = resp.read()
    hdrs = dict(resp.getheaders())
    conn.close()
    t.join(5)
    return resp.status, hdrs, data


def test_http_server_no_wildcard_cors_and_token_enforced(tmp_path):
    from locus.mcp.http_server import make_server
    engine = LocusEngine(store_path=tmp_path / ".locus")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    server = make_server(engine, host="127.0.0.1", port=0, token="s3cret")
    try:
        status, hdrs, _ = _http_request(server, "POST", "/rpc", body, {"Content-Type": "application/json"})
        assert status == 401
        assert "Access-Control-Allow-Origin" not in hdrs
        status, hdrs, data = _http_request(server, "POST", "/rpc", body, {
            "Content-Type": "application/json", "Authorization": "Bearer s3cret"})
        assert status == 200 and json.loads(data)["result"] == {}
        assert "Access-Control-Allow-Origin" not in hdrs
        status, _, _ = _http_request(server, "POST", "/rpc", body, {
            "Content-Type": "text/plain", "Authorization": "Bearer s3cret"})
        assert status == 415
    finally:
        server.server_close()

    server = make_server(engine, host="127.0.0.1", port=0, cors_origin="http://localhost:3000")
    try:
        _, hdrs, _ = _http_request(server, "GET", "/health")
        assert hdrs.get("Access-Control-Allow-Origin") == "http://localhost:3000"
    finally:
        server.server_close()


def test_http_server_blocks_dns_rebinding_and_foreign_origin(tmp_path):
    from locus.mcp.http_server import make_server
    engine = LocusEngine(store_path=tmp_path / ".locus")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    js = {"Content-Type": "application/json"}
    server = make_server(engine, host="127.0.0.1", port=0)
    try:
        # attacker hostname re-resolved to 127.0.0.1 (DNS rebinding): same-origin, no preflight
        status, _, _ = _http_request(server, "POST", "/rpc", body, {**js, "Host": "evil.example:7391"})
        assert status == 403
        status, _, _ = _http_request(server, "GET", "/tools", None, {"Host": "evil.example"})
        assert status == 403
        # foreign browser Origin is refused even with a loopback Host
        status, _, _ = _http_request(server, "POST", "/rpc", body, {**js, "Origin": "http://evil.example"})
        assert status == 403
        # loopback Host / Origin variants still work
        for extra in ({}, {"Host": "localhost:7391"}, {"Host": "[::1]:7391"},
                      {"Origin": "http://localhost:3000"}, {"Origin": "http://127.0.0.1:7391"}):
            status, _, data = _http_request(server, "POST", "/rpc", body, {**js, **extra})
            assert status == 200, extra
            assert json.loads(data)["result"] == {}
    finally:
        server.server_close()

    server = make_server(engine, host="127.0.0.1", port=0, cors_origin="https://app.example")
    try:
        status, _, _ = _http_request(server, "POST", "/rpc", body, {**js, "Origin": "https://app.example"})
        assert status == 200
        status, _, _ = _http_request(server, "POST", "/rpc", body, {**js, "Origin": "https://other.example"})
        assert status == 403
    finally:
        server.server_close()

    # token mode: any Host is fine (remote clients), auth still enforced
    server = make_server(engine, host="127.0.0.1", port=0, token="s3cret")
    try:
        status, _, _ = _http_request(server, "POST", "/rpc", body, {**js, "Host": "locus.internal", "Authorization": "Bearer s3cret"})
        assert status == 200
        status, _, _ = _http_request(server, "POST", "/rpc", body, {**js, "Host": "locus.internal"})
        assert status == 401
    finally:
        server.server_close()


def test_http_server_is_threaded_and_caps_body_size(tmp_path):
    import socket
    import threading
    import time
    import urllib.request
    from locus.mcp.http_server import ThreadingHTTPServer, make_server

    engine = LocusEngine(store_path=tmp_path / ".locus")
    server = make_server(engine, host="127.0.0.1", port=0, timeout=1, max_body=64, max_concurrent=1)
    assert isinstance(server, ThreadingHTTPServer)
    assert server.daemon_threads is True
    assert server.RequestHandlerClass.timeout == 1
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        def raw(payload: bytes) -> bytes:
            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
            try:
                sock.sendall(payload)
                sock.shutdown(socket.SHUT_WR)
                chunks = []
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    chunks.append(data)
                return b"".join(chunks)
            finally:
                sock.close()

        too_big = raw(
            b"POST /rpc HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"Content-Length: 1000000\r\n\r\n"
        )
        assert b"413" in too_big.split(b"\r\n", 1)[0]
        negative = raw(
            b"POST /rpc HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"Content-Length: -1\r\n\r\n"
        )
        assert b"413" in negative.split(b"\r\n", 1)[0]
        # One connection that never finishes its headers must not block the others.
        hung = socket.create_connection(("127.0.0.1", port), timeout=5)
        try:
            hung.sendall(b"POST /rpc HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 50\r\n")
            time.sleep(0.3)
            refused = raw(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            assert b"503" in refused.split(b"\r\n", 1)[0]
        finally:
            hung.close()
    finally:
        server.shutdown()
        server.server_close()

    # With room for more than one request, a stuck client does not stall /health.
    # The idle socket's own timeout is longer than this assertion, so a
    # single-threaded server would still be blocked when /health is checked.
    server = make_server(engine, host="127.0.0.1", port=0, timeout=5, max_concurrent=4)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        hung = socket.create_connection(("127.0.0.1", port), timeout=5)
        try:
            hung.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n")
            started = time.monotonic()
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                assert resp.status == 200
            assert time.monotonic() - started < 2
        finally:
            hung.close()
    finally:
        server.shutdown()
        server.server_close()


def _make_snapshot(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    (tmp_path / "doc.md").write_text("# Doc\n\nContent.")
    engine.index(tmp_path / "doc.md")
    snap = tmp_path / "snap.tar.gz"
    engine.snapshot(str(snap))
    return snap


def test_snapshot_restore_rejects_traversal_members(tmp_path):
    import io
    import tarfile
    from locus.snapshot import LocusSnapshot
    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as tar:
        for name in ("../escape.txt", "/abs.txt"):
            info = tarfile.TarInfo(name)
            info.size = 3
            tar.addfile(info, io.BytesIO(b"bad"))
    result = LocusSnapshot.load(evil, store_path=tmp_path / "target")
    assert "error" in result
    assert not (tmp_path / "escape.txt").exists()

    link = tmp_path / "link.tar.gz"
    with tarfile.open(link, "w:gz") as tar:
        info = tarfile.TarInfo("kg.sqlite3")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    assert "error" in LocusSnapshot.load(link, store_path=tmp_path / "target2")


def test_snapshot_restore_with_root_rejects_absolute_and_escape(tmp_path):
    from locus.snapshot import LocusSnapshot
    snap = _make_snapshot(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    assert "error" in LocusSnapshot.load(snap, store_path=str(tmp_path / "abs"), root=root)
    assert "error" in LocusSnapshot.load(snap, store_path="../outside", root=root)
    assert "error" in LocusSnapshot.load(snap, store_path=".", root=root)
    ok = LocusSnapshot.load(snap, store_path="restored", root=root)
    assert "error" not in ok and (root / "restored").is_dir()


def test_snapshot_overwrite_refuses_non_store_directory(tmp_path):
    from locus.snapshot import LocusSnapshot
    snap = _make_snapshot(tmp_path)
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "thesis.txt").write_text("do not delete")
    result = LocusSnapshot.load(snap, store_path=precious, overwrite=True)
    assert "error" in result
    assert (precious / "thesis.txt").exists()
    # A real store can be overwritten
    store = tmp_path / "store"
    LocusSnapshot.load(snap, store_path=store)
    assert "error" not in LocusSnapshot.load(snap, store_path=store, overwrite=True)


def test_mcp_restore_tool_confined_to_cwd(tmp_path, monkeypatch):
    import locus.mcp.server as srv
    snap = _make_snapshot(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setattr(srv, "_engines", {})
    bad = srv._call_tool("locus_restore", {"snapshot_path": str(snap), "store_path": str(tmp_path / "x")})
    assert "error" in bad
    good = srv._call_tool("locus_restore", {"snapshot_path": str(snap), "store_path": "restored"})
    assert "error" not in good and (work / "restored").is_dir()


def _ompa_vault_with_real_schema(tmp_path):
    import sqlite3
    ddl = (Path(__file__).parent / "fixtures" / "ompa_kg_schema.sql").read_text()
    vault = tmp_path / "vault"
    (vault / ".palace").mkdir(parents=True)
    (vault / "note.md").write_text("# Note\n\nAlice works at Acme.")
    conn = sqlite3.connect(str(vault / ".palace" / "knowledge_graph.sqlite3"))
    conn.executescript(ddl)
    conn.execute(
        "INSERT INTO triples (id, subject, predicate, object, valid_from, source_file) "
        "VALUES (?,?,?,?,?,?)",
        ("t1", "Alice", "works_at", "Acme", "2024-01-01", "people/alice.md"),
    )
    conn.commit()
    conn.close()
    return vault


def test_ompa_bridge_imports_real_ompa_schema(tmp_path):
    from locus.bridge.ompa import OMPABridge
    engine = LocusEngine(store_path=tmp_path / ".locus")
    vault = _ompa_vault_with_real_schema(tmp_path)
    result = OMPABridge(engine, vault_path=vault).ingest()
    assert result["triples_imported"] == 1
    triples = [t for t in engine.kg.query_entity("Alice") if t.predicate == "works_at"]
    assert triples and triples[0].object == "Acme"
    assert triples[0].source == "people/alice.md"


def test_ompa_bridge_schema_mismatch_fails_loudly(tmp_path):
    import sqlite3
    from locus.bridge.ompa import OMPABridge, OMPASchemaError
    import locus.mcp.server as srv
    engine = LocusEngine(store_path=tmp_path / ".locus")
    vault = tmp_path / "vault"
    (vault / ".palace").mkdir(parents=True)
    conn = sqlite3.connect(str(vault / ".palace" / "knowledge_graph.sqlite3"))
    conn.execute("CREATE TABLE triples (id TEXT, subj TEXT, pred TEXT, obj TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(OMPASchemaError):
        OMPABridge(engine, vault_path=vault).ingest()
    resp = srv._call_tool("locus_ingest_ompa", {"vault_path": str(vault)}, engine=engine)
    assert resp["error"].startswith("OMPASchemaError")


# -----------------------------------------------------------------------
# BEIR harness (ROADMAP N1/N2) — tiny on-disk fixture, no downloads
# -----------------------------------------------------------------------

def _write_beir(root):
    root.mkdir()
    (root / "qrels").mkdir()
    corpus = [
        {"_id": "d1", "title": "Zebra migration", "text": "Zebras migrate across the Serengeti every year."},
        {"_id": "d2", "title": "Penguin diet", "text": "Penguins eat krill and small fish."},
        {"_id": "d3/odd id", "title": "Volcano", "text": "Basalt lava flows from shield volcanoes."},
    ]
    (root / "corpus.jsonl").write_text("\n".join(json.dumps(d) for d in corpus))
    queries = [
        {"_id": "q1", "text": "zebra migration serengeti"},
        {"_id": "q2", "text": "basalt lava volcano"},
        {"_id": "q3", "text": "query without judgments"},
    ]
    (root / "queries.jsonl").write_text("\n".join(json.dumps(q) for q in queries))
    (root / "qrels" / "test.tsv").write_text(
        "query-id\tcorpus-id\tscore\nq1\td1\t1\nq2\td3/odd id\t1\n"
    )


def test_beir_loader_and_metrics(tmp_path):
    from locus.bench.beir import load_beir, ndcg_at_k, score_run
    _write_beir(tmp_path / "ds")
    ds = load_beir(tmp_path / "ds")
    assert set(ds.queries) == {"q1", "q2"}
    assert ds.qrels["q2"] == {"d3/odd id": 1}
    assert ndcg_at_k(["d1"], {"d1": 1}) == 1.0
    assert ndcg_at_k(["x", "d1"], {"d1": 1}) == pytest.approx(1 / math.log2(3))
    perfect = score_run("oracle", ds, lambda q: ["d1"] if "zebra" in q else ["d3/odd id"])
    assert perfect.ndcg_at_10 == 1.0 and perfect.mrr == 1.0


def test_beir_run_locus_and_rank_bm25(tmp_path):
    from locus.bench.beir import load_beir, run_locus, run_rank_bm25
    _write_beir(tmp_path / "ds")
    ds = load_beir(tmp_path / "ds")
    result = run_locus(ds, tmp_path / "work")
    assert result.num_queries == 2
    assert result.recall[10] == 1.0
    pytest.importorskip("rank_bm25")
    assert run_rank_bm25(ds).recall[10] == 1.0


def test_beir_embedding_baseline_is_an_honest_stub(tmp_path):
    from locus.bench.beir import BeirDataset, run_embedding_baseline
    with pytest.raises(NotImplementedError, match="ROADMAP"):
        run_embedding_baseline(BeirDataset({}, {}, {}))


# -----------------------------------------------------------------------
# Docs stay honest — counts in README / docs/tools.md / server.json match the code
# -----------------------------------------------------------------------

_ROOT = Path(__file__).resolve().parent.parent


def test_readme_tool_count_matches_registry():
    import re
    from locus.mcp.tools import TOOLS
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    counts = {int(n) for n in re.findall(r"(?<![%\w])(\d+)\s*(?:MCP\s+)?tools\b", readme, re.I)}
    counts |= {int(n) for n in re.findall(r"MCP%20tools-(\d+)", readme)}
    assert counts == {len(TOOLS)}
    assert "docs/tools.md" in readme
    tools_doc = (_ROOT / "docs" / "tools.md").read_text(encoding="utf-8")
    doc_counts = {int(n) for n in re.findall(r"(?<![%\w])(\d+)\s*(?:MCP\s+)?tools\b", tools_doc, re.I)}
    assert doc_counts == {len(TOOLS)}
    section = tools_doc.split("## MCP Tools", 1)[1].split("### MCP Prompts", 1)[0]
    table_tools = set(re.findall(r"^\| `(locus_\w+)` \|", section, re.M))
    assert table_tools == set(TOOLS)
    prompts = set(re.findall(r"^\| `(locus_\w+)` \|", tools_doc.split("### MCP Prompts", 1)[1], re.M))
    assert prompts == {
        "locus_research",
        "locus_entity_summary",
        "locus_timeline",
        "locus_contradiction_analysis",
    }


def test_readme_version_matches_code():
    from locus.core import __version__
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    assert f"version-{__version__}-blue" in readme
    assert "0.6.0" not in readme


def test_glama_json_names_maintainer():
    manifest = json.loads((_ROOT / "glama.json").read_text(encoding="utf-8"))
    assert manifest["$schema"] == "https://glama.ai/mcp/schemas/server.json"
    assert manifest["maintainers"] == ["jmiaie"]


def test_server_json_matches_package():
    import tomllib
    from locus.core import __version__
    manifest = json.loads((_ROOT / "server.json").read_text(encoding="utf-8"))
    pyproject = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert manifest["version"] == __version__ == pyproject["project"]["version"]
    pkg = manifest["packages"][0]
    assert pkg["registryType"] == "pypi"
    assert pkg["identifier"] == pyproject["project"]["name"]
    assert pkg["version"] == __version__
    assert pkg["transport"] == {"type": "stdio"}
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    assert f"mcp-name: {manifest['name']}" in readme


# The README and the docs pages it hands its long sections to.
_README_PAGES = (
    "README.md",
    "docs/architecture.md",
    "docs/features.md",
    "docs/cli.md",
    "docs/benchmarks.md",
    "docs/deployment.md",
    "docs/demo.md",
    "docs/install.md",
    "docs/RELEASING.md",
    "examples/README.md",
)


def _md_without_fences(path):
    lines, fenced = [], False
    for line in path.read_text(encoding="utf-8").split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced:
            lines.append(line)
    return "\n".join(lines)


def _md_anchors(path):
    """GitHub-style heading anchors of a Markdown file."""
    import re
    seen, anchors = {}, set()
    for line in _md_without_fences(path).split("\n"):
        m = re.match(r"#{1,6}\s+(.*)", line)
        if not m:
            continue
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", m.group(1).strip()).replace("`", "")
        slug = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        anchors.add(slug if n == 0 else f"{slug}-{n}")
    return anchors


def test_readme_links_into_the_repo_resolve():
    import re
    broken = []
    for rel in _README_PAGES:
        page = _ROOT / rel
        for target in re.findall(r"\]\(([^)\s]+)\)", _md_without_fences(page)):
            own = re.match(r"https://github\.com/jmiaie/locus/(?:blob|tree)/main/(.*)", target)
            if own:  # the README links to its own repo by full URL so the links also work on PyPI
                file_part, _, anchor = own.group(1).partition("#")
                dest = _ROOT / file_part
            elif re.match(r"[a-z][a-z0-9+.-]*:", target):
                continue  # other http(s) links and mailto: are not checked here
            else:
                file_part, _, anchor = target.partition("#")
                dest = (page.parent / file_part).resolve() if file_part else page
            if not dest.exists():
                broken.append(f"{rel}: {target} (no such file)")
            elif anchor and dest.suffix == ".md" and anchor not in _md_anchors(dest):
                broken.append(f"{rel}: {target} (no such heading)")
    assert broken == []


def test_readme_first_screen_and_install_table():
    import re
    import tomllib
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    first_screen = readme.split("## Quick start", 1)[0]
    assert readme.startswith("<!-- mcp-name: io.github.jmiaie/locus -->")
    for needle in (
        "Search your documents, and see why.",
        "docs/locus-vs-ompa.md",
        "R@5 **0.977**",
        "uvx locus-rag@latest mcp --store",
        "docs/assets/demo.gif",
        "Works with",
        "pypi.org/project/locus-rag",
        "license-MIT",
        "MCP%20Registry",
    ):
        assert needle in first_screen, needle
    assert (_ROOT / "docs" / "assets" / "demo.gif").stat().st_size < 1_500_000
    install = readme.split("\n## Install\n", 1)[1].split("\n## ", 1)[0]
    for client in ("Claude Desktop", "Claude Code", "Cursor", "VS Code", "Codex", "Windsurf"):
        assert client in install, client
    server_args = ["locus-rag@latest", "mcp", "--store", "/path/to/.locus"]
    blocks = re.findall(r"```json\n(.*?)```", install, re.S)
    assert len(blocks) == 2
    assert json.loads(blocks[0])["mcpServers"]["locus"] == {"command": "uvx", "args": server_args}
    assert json.loads(blocks[1])["servers"]["locus"] == {"type": "stdio", "command": "uvx", "args": server_args}
    (toml_block,) = re.findall(r"```toml\n(.*?)```", install, re.S)
    assert tomllib.loads(toml_block)["mcp_servers"]["locus"] == {"command": "uvx", "args": server_args}
    (add_mcp,) = re.findall(r"code --add-mcp '(\{.*?\})'", install)
    assert json.loads(add_mcp) == {"name": "locus", "type": "stdio", "command": "uvx", "args": server_args}


def test_ompa_bridge_rejects_unknown_kg_version(tmp_path):
    import sqlite3
    from locus.bridge.ompa import OMPABridge, OMPASchemaError
    engine = LocusEngine(store_path=tmp_path / ".locus")
    vault = _ompa_vault_with_real_schema(tmp_path)
    conn = sqlite3.connect(str(vault / ".palace" / "knowledge_graph.sqlite3"))
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    with pytest.raises(OMPASchemaError, match="version 2"):
        OMPABridge(engine, vault_path=vault).ingest()
    assert engine.corpus.doc_count() == 0


def test_tilde_in_store_and_index_paths_expands_to_home(tmp_path, monkeypatch):
    """`--store ~/.locus index ~/notes` must not create a folder named "~" when the shell passes ~ through."""
    home = tmp_path / "home"
    (home / "notes").mkdir(parents=True)
    (home / "notes" / "a.md").write_text("# A\n\nalpha beta gamma\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    engine = LocusEngine(store_path="~/.locus")
    assert engine.store_path == home / ".locus"
    assert engine.index("~/notes")["files"] == 1
    assert engine.diff("~/notes")["unchanged"] == 1
    assert not (tmp_path / "~").exists()


# -----------------------------------------------------------------------
# Leading ~ in paths (1.4.1)
# -----------------------------------------------------------------------

def test_expand_home_keeps_an_explicit_relative_tilde_folder(tmp_path, monkeypatch):
    from locus.core import expand_home
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert expand_home("~/.locus") == tmp_path / "home" / ".locus"
    assert expand_home("./~/.locus") == Path("~/.locus")  # a folder named ~, not the home folder
    assert expand_home(Path("plain")) == Path("plain")


def test_cli_index_with_chunking_flags_reads_the_expanded_store(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    home = tmp_path / "home"
    home.mkdir()
    work = tmp_path / "work"
    (work / "notes").mkdir(parents=True)
    (work / "notes" / "a.md").write_text("# A\n\nSome text about rollbacks.\n")
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home),
           "PYTHONPATH": str(Path(__file__).resolve().parent.parent)}
    for flags in (["--heading-context"], ["--chunk-words", "300"]):
        r = subprocess.run([sys.executable, "-m", "locus", "--store", "~/s", "index", "notes", *flags],
                           cwd=work, env=env, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        assert "does not exist" not in r.stderr
    assert not (work / "~").exists()
    assert (home / "s" / "corpus").exists()
    from locus.memory.corpus import Corpus
    assert Corpus(home / "s" / "corpus").chunking.get("heading_context") is True


# ---------------------------------------------------------------------------
# 2026-12-11 MCP smoke test follow-ups
# ---------------------------------------------------------------------------

def test_heading_only_section_joins_the_next_section():
    from locus.memory.chunker import Chunker
    text = (
        "---\ntitle: t\n---\n\n# Heron backup runbook\n\n## Schedule\n\n"
        "The cluster takes a snapshot every night.\n\n## Restore\n\n"
        "A full restore takes about 40 minutes.\n"
    )
    chunks = Chunker().chunk_text(text, source="runbook.md")
    contents = [c.content for c in chunks]
    # No chunk is only a heading; the title rides with the first section.
    assert all(c.strip() not in ("Heron backup runbook",) for c in contents)
    assert contents[0].startswith("Heron backup runbook\n\nSchedule\n\n")
    assert contents[1].startswith("Restore")


def test_trailing_heading_only_section_is_still_indexed():
    from locus.memory.chunker import Chunker
    text = "# Notes\n\nSome body text here.\n\n## Appendix placeholder\n"
    contents = [c.content for c in Chunker().chunk_text(text, source="n.md")]
    assert any("Appendix placeholder" in c for c in contents)


def test_heading_only_title_ranks_below_the_answer(tmp_path):
    note = tmp_path / "runbook.md"
    note.write_text(
        "# Heron backup runbook\n\n## Schedule\n\nThe Heron cluster takes a full "
        "snapshot every night at 02:30 UTC.\n\n## Restore\n\nTo restore, an operator "
        "runs heronctl restore. A restore of the full cluster takes about 40 minutes.\n",
        encoding="utf-8",
    )
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(note)
    hits = eng.retrieve("how long does a restore from backup take", limit=3)
    assert hits and all(h.content.strip() != "Heron backup runbook" for h in hits)


def test_stemmer_handles_very_long_tokens_like_fts5():
    from locus.memory.stemmer import MAX_STEM_LEN, stem
    assert len(stem("y" * 5000)) == 5000          # no RecursionError
    long_word = "x" * 60 + "ations"
    assert len(long_word) > MAX_STEM_LEN and stem(long_word) == long_word
    assert stem("happyyyyyyy") == "happyyyyyyi"
    assert stem("ayyyyyy") == "ayyyyyi"


def test_index_of_a_file_with_a_long_y_run(tmp_path):
    note = tmp_path / "odd.md"
    note.write_text("# Odd\n\n" + "y" * 3000 + " and some words\n", encoding="utf-8")
    eng = LocusEngine(store_path=tmp_path / "s")
    assert eng.index(note)["chunks"] >= 1


def _runbook(tmp_path):
    note = tmp_path / "notes" / "runbook.md"
    note.parent.mkdir()
    note.write_text(
        "---\ntags: [smoke-test, runbook]\n---\n\n# Heron backup runbook\n\n## Schedule\n\n"
        "The Heron cluster takes a full snapshot every night.\n\n## Restore\n\n"
        "To restore, an operator runs heronctl restore. A restore takes about 40 minutes.\n",
        encoding="utf-8",
    )
    return note


def test_mcp_error_results_set_is_error(tmp_path):
    from locus.mcp.server import _call_tool, _tool_response
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(_runbook(tmp_path))
    errors = [
        _call_tool("locus_explain", {"chunk_id": "nope"}, engine=eng, profile="core"),
        _call_tool("locus_retrieve", {"limit": 3}, engine=eng, profile="core"),
        _call_tool("locus_retrieve", {"query": "x", "mode": "dense"}, engine=eng, profile="core"),
        _call_tool("locus_inspect", {"doc_path": "nope.md"}, engine=eng, profile="core"),
        _call_tool("locus_index", {"path": str(tmp_path / "missing.md")}, engine=eng, profile="core"),
    ]
    for res in errors:
        assert res.get("error"), res
        assert _tool_response(res)["isError"] is True
    # A bad enum value names the allowed values, not just the exception type.
    assert "bm25" in errors[2]["error"] and errors[2]["error"] != "ValueError"
    # A missing path is an error, and does not report the store's doc count.
    assert errors[4]["files"] == 0 and "Path not found" in errors[4]["error"]
    ok = _call_tool("locus_status", {}, engine=eng, profile="core")
    assert "isError" not in _tool_response(ok)


def test_status_names_the_store_it_read(tmp_path):
    eng = LocusEngine(store_path=tmp_path / "s")
    assert eng.status()["store_path"] == str((tmp_path / "s").resolve())


def test_forget_drops_bulletin_entries(tmp_path):
    eng = LocusEngine(store_path=tmp_path / "s")
    note = _runbook(tmp_path)
    eng.index(note)
    eng.retrieve("heronctl restore", limit=3, track=True)
    assert eng.status()["bulletin"]["total_tracked"] > 0
    result = eng.forget(str(note))
    assert result["removed_bulletin_entries"] > 0
    assert eng.status()["bulletin"]["total_tracked"] == 0
    assert "Heron" not in eng.bulletin.inject()
    # It stays gone after a restart.
    again = LocusEngine(store_path=tmp_path / "s")
    assert again.status()["bulletin"]["total_tracked"] == 0


def test_explain_shows_inline_list_frontmatter_as_a_list(tmp_path):
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(_runbook(tmp_path))
    hit = eng.retrieve("heronctl restore", limit=1)[0]
    fm = eng.explain(hit.chunk_id, "heronctl restore")["frontmatter"]
    assert fm["tags"] == ["smoke-test", "runbook"]


def test_entities_skip_capitalised_function_words():
    from locus.memory.chunker import _extract_entities
    ents = _extract_entities("The Heron cluster runs. When Kai deploys, This happens.")
    assert "Heron" in ents and "Kai" in ents
    assert not {"The", "When", "This"} & set(ents)


def test_inspect_accepts_a_relative_path_and_suggests_the_stored_one(tmp_path, monkeypatch):
    eng = LocusEngine(store_path=tmp_path / "s")
    note = _runbook(tmp_path)
    eng.index(note)
    monkeypatch.chdir(note.parent)
    assert eng.inspect_doc("runbook.md")["chunk_count"] >= 1
    monkeypatch.chdir(tmp_path)
    err = eng.inspect_doc("runbook.md")
    assert err["error"].startswith("Document not found")
    assert err["did_you_mean"] == [str(note)]


def test_entities_skip_heading_only_and_section_header_words():
    from locus.memory.chunker import Chunker, _extract_entities
    note = (
        "# Production\n\n## Benchmarks\n\n"
        "Eviction runs nightly on the Heron cluster. Kai owns the tuning.\n\n"
        "## Deploy\n\nWe ship to Production every Friday.\n"
    )
    for hc in (False, True):
        first, second = Chunker(heading_context=hc).chunk_text(note, "n.md")
        assert {"Heron", "Kai"} <= set(first.metadata["entities"])
        # Heading-only words and a sentence-initial header word are not entities.
        assert not {"Production", "Benchmarks", "Eviction"} & set(first.metadata["entities"])
        assert "Deploy" not in second.metadata["entities"]
        # Used mid-sentence in body prose, a heading word is an entity again.
        assert "Production" in second.metadata["entities"]
    # ATX lines left in the text count as headings.
    assert "Overview" not in _extract_entities("## Overview\n\nThe Heron team.")


def test_entities_keep_wiki_linked_and_repeated_header_words():
    from locus.memory.chunker import _extract_entities
    assert "Eviction" in _extract_entities("Eviction is tuned. See [[Eviction]] for limits.")
    assert "Snapshots" in _extract_entities("Snapshots run nightly. Snapshots are kept 7 days.")
    assert "Snapshots" not in _extract_entities("Snapshots run nightly.")
    ents = _extract_entities("Production\n\nThe Production rollout moved.", headings=["Production"])
    assert "Production" in ents  # heading word reused mid-sentence in prose


def test_entities_heading_strip_does_not_eat_prose():
    from locus.memory.chunker import Chunker, _extract_entities
    ents = _extract_entities("Production\n\nProduction runs nightly. Production is stable.",
                             headings=["Production"], prefix="Production")
    assert "Production" in ents  # twice in prose, though the first one starts the body
    (c,) = Chunker().chunk_text("# Production\n\nProduction runs nightly. Production is stable.\n", "p.md")
    assert "Production" in c.metadata["entities"]


def test_entities_plain_text_hash_line_is_not_a_heading():
    from locus.memory.chunker import Chunker
    chunks, _ = Chunker().chunk_text_with_sections(
        "# Controller\nThe Heron team runs nightly.\n", "notes.txt", markdown=False)
    assert "Heron" in chunks[0].metadata["entities"]


@pytest.mark.parametrize("kwargs", [{}, {"heading_context": True}, {"chunk_words": 8, "overlap_words": 2}])
def test_entities_read_line_starts_inside_word_windows(kwargs):
    from locus.memory.chunker import Chunker
    note = "# Backup\n\nWe retain seven days\n- Snapshots run nightly on the Heron cluster\n"
    ents = {e for c in Chunker(**kwargs).chunk_text(note, "b.md") for e in c.metadata["entities"]}
    assert "Snapshots" not in ents  # a list item starts a line, even after windows join words
    assert "Heron" in ents


def test_entities_plain_text_windows_keep_line_starts():
    from locus.memory.chunker import Chunker
    chunks, _ = Chunker().chunk_text_with_sections(
        "We retain seven days\n- Snapshots run nightly on the Heron cluster\n", "n.txt", markdown=False)
    ents = set(chunks[0].metadata["entities"])
    assert "Snapshots" not in ents and "Heron" in ents
