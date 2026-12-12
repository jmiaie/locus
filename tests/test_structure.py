"""Opt-in contextual BM25, heading-tree retrieval, and retrieve-then-read.

Defaults stay on the flat BM25 path: a store built without the flags does
not gain a context prefix, and retrieve() does not consult the heading tree.
"""

from __future__ import annotations

import json

import pytest

from locus.core import LocusEngine
from locus.mcp.server import _call_tool
from locus.retrieval.toc import TocNode, choose_section_ids


def _manual(root, name: str, product: str, key: str) -> None:
    """One file whose product name lives only in an ancestor heading.

    The Installation chunk's own text does not contain *product*. The heading
    path does. Filenames are part-NN so the title derived from the stem does
    not contain the product either.
    """
    (root / name).write_text(
        f"# Catalog\n\n## {product}\n\n### Installation\n\n"
        "Run the installer for this platform. The license key is "
        f"{key}. Contact support to activate the product before first launch.\n",
        encoding="utf-8",
    )


_DISTRACTORS = ["Windows", "MacOS", "Android", "iOS", "FreeBSD", "OpenBSD", "NetBSD", "Solaris"]
_TARGETS = ["Linux", "Fuchsia", "ChromeOS", "Illumos", "Redox", "QNX", "AIX", "HP-UX"]


def _lookalike_tree(root):
    root.mkdir()
    for i, name in enumerate(_DISTRACTORS, start=1):
        _manual(root, f"part-{i:02d}.md", name, f"KEY-{i:03d}")
    for j, name in enumerate(_TARGETS, start=1):
        _manual(root, f"part-{len(_DISTRACTORS) + j:02d}.md", name, f"KEY-{len(_DISTRACTORS) + j:03d}")
    return root


def _hit_product(engine, chunks) -> str | None:
    """Product named in the indexed heading path, else None."""
    if not chunks:
        return None
    chunk = engine.corpus.get_chunk(chunks[0].chunk_id)
    path = ""
    if chunk is not None:
        path = (chunk.metadata.get("context") or "")
        if not path:
            # Flat index: recover the path from the ToC when this store has one.
            rows = engine.corpus.toc_scope(engine.corpus.analyze(chunk.metadata.get("section") or "installation"))
            for row in rows:
                if row[0] == chunk.metadata.get("parent_id"):
                    path = row[5]
                    break
    for product in _TARGETS + _DISTRACTORS:
        if product.lower() in path.lower():
            return product
    return None


def test_lookalike_sections_default_and_options_hit(tmp_path):
    docs = _lookalike_tree(tmp_path / "docs")
    query = "linux license key"

    # Default index: "# Catalog" and "## Linux" have no text of their own, so
    # they are joined to the Installation section instead of becoming empty
    # chunks.  The product name is then in the chunk and flat BM25 finds it.
    # Before 2026-12-12 the default ranked a distractor first (R@1 0.0).
    plain = LocusEngine(store_path=tmp_path / "plain")
    plain.index(docs)
    base = plain.retrieve(query, limit=5)
    assert base
    assert all(c.provenance == "bm25" for c in base)
    assert base[0].doc_path.endswith("part-09.md")
    assert "KEY-009" in base[0].content
    assert base[0].content.startswith("Catalog\n\nLinux\n\nInstallation")

    # Indexing the tree does not change flat BM25.
    tree = LocusEngine(store_path=tmp_path / "tree")
    tree.set_index_options(toc=True)
    tree.index(docs)
    flat = tree.retrieve(query, limit=5)
    assert [c.doc_path for c in flat] == [c.doc_path for c in base]
    assert all(c.provenance == "bm25" for c in flat)

    constrained = tree.retrieve(query, limit=5, toc=True)
    assert constrained[0].provenance == "toc"
    assert constrained[0].doc_path.endswith("part-09.md")
    assert "KEY-009" in constrained[0].content

    ctx = LocusEngine(store_path=tmp_path / "ctx", contextual=True)
    ctx.index(docs)
    hit = ctx.retrieve(query, limit=5)
    assert hit[0].doc_path.endswith("part-09.md")
    stored = ctx.corpus.get_chunk(hit[0].chunk_id)
    assert "Linux" in stored.metadata["context"]
    assert stored.content == hit[0].content
    assert not stored.content.startswith(stored.metadata["context"])


def test_toc_fallback_matches_flat_when_headings_do_not_discriminate(tmp_path):
    docs = _lookalike_tree(tmp_path / "docs")
    engine = LocusEngine(store_path=tmp_path / "store", toc=True)
    engine.index(docs)
    query = "license key"
    flat = engine.retrieve(query, limit=5, toc=False)
    backed = engine.retrieve(query, limit=5, toc=True)
    assert [c.chunk_id for c in backed] == [c.chunk_id for c in flat]
    assert all(c.provenance == "bm25" for c in backed)


def test_toc_without_a_tree_is_flat_bm25(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Notes\n\nThe widget uses a ceramic bearing.\n", encoding="utf-8")
    engine = LocusEngine(store_path=tmp_path / "store")
    engine.index(docs)
    assert engine.corpus.toc_scope(["widget"]) == []
    off = engine.retrieve("ceramic bearing", limit=3, toc=False)
    on = engine.retrieve("ceramic bearing", limit=3, toc=True)
    assert [c.chunk_id for c in on] == [c.chunk_id for c in off]
    assert on[0].provenance == "bm25"


def test_contextual_prefix_is_extractive_and_the_hook_is_optional(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "slab.md").write_text(
        "---\ntitle: Level 2 Slab\ndate: 2026-04-02\n---\n"
        "# Level 2 Slab\n\n## Mix\n\nThe pour uses mix design M4.\n",
        encoding="utf-8",
    )
    calls = []

    def hook(info):
        calls.append(info.heading_path)
        return "SYNTHETICMARKER pour schedule"

    off = LocusEngine(store_path=tmp_path / "off")
    off.index(docs)
    plain = off.retrieve("SYNTHETICMARKER", limit=3)
    assert plain == []
    assert "context" not in off.corpus.get_chunks_for_doc("slab.md")[0].metadata

    on = LocusEngine(store_path=tmp_path / "on", contextual=True, context_hook=hook)
    on.index(docs)
    assert calls
    hit = on.retrieve("SYNTHETICMARKER", limit=3)
    assert hit and hit[0].doc_path == "slab.md"
    ctx = on.corpus.get_chunk(hit[0].chunk_id).metadata["context"]
    assert "Level 2 Slab" in ctx
    assert "2026-04-02" in ctx
    assert "SYNTHETICMARKER" in ctx
    # The date is searchable even though the body never states it.
    dated = on.retrieve("2026-04-02 mix", limit=3)
    assert dated and dated[0].doc_path == "slab.md"
    explained = on.explain(hit[0].chunk_id, query="SYNTHETICMARKER")
    assert explained["index_context"] == ctx

    def boom(info):
        raise RuntimeError("hook down")

    shaky = LocusEngine(store_path=tmp_path / "shaky", contextual=True, context_hook=boom)
    shaky.index(docs)
    # The extractive prefix is still indexed when the hook fails.
    assert shaky.retrieve("2026-04-02", limit=1)


def test_contextual_hook_is_not_called_when_the_flag_is_off(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# A title here\n\nSome words about bearings.\n", encoding="utf-8")

    def hook(info):
        raise AssertionError("hook must not run")

    engine = LocusEngine(store_path=tmp_path / "store", contextual=False, context_hook=hook)
    engine.index(docs)
    assert engine.retrieve("bearings", limit=1)


def test_choose_section_ids_prefers_the_distinctive_path():
    def node(sid, path, terms, level=2, ordinal=0):
        return TocNode(sid, "d", ordinal, level, path.split(" > ")[-1], path, "", frozenset(terms))

    nodes = [
        node("w", "Catalog > Windows > Installation", {"catalog", "window", "instal"}, ordinal=1),
        node("l", "Catalog > Linux > Installation", {"catalog", "linux", "instal"}, ordinal=2),
        node("m", "Catalog > MacOS > Installation", {"catalog", "macos", "instal"}, ordinal=3),
    ]
    chosen = choose_section_ids(nodes, ["linux", "licens"])
    assert chosen == ["l"]
    # Shared heading words do not discriminate.
    assert choose_section_ids(nodes, ["instal"]) is None
    assert choose_section_ids([], ["linux"]) is None
    # IDF is 0 for a term in 1 of 2 headings; the node is still the one to open.
    pair = nodes[:2]
    assert choose_section_ids(pair, ["linux"], df={"linux": 1, "instal": 2, "catalog": 2}, n_nodes=2) == ["l"]


def test_constrained_search_works_on_the_legacy_backend(tmp_path):
    docs = _lookalike_tree(tmp_path / "docs")
    engine = LocusEngine(store_path=tmp_path / "store", index_backend="legacy", toc=True)
    engine.index(docs)
    hit = engine.retrieve("fuchsia license key", limit=3, toc=True)
    assert hit[0].provenance == "toc"
    assert "KEY-010" in hit[0].content


def _hop_corpus(root):
    root.mkdir()
    projects = [
        ("Orion", "AB-41", "Q-41"),
        ("Pegasus", "CD-42", "Q-42"),
        ("Apollo", "EF-43", "Q-43"),
        ("Hermes", "GH-44", "Q-44"),
        ("Daedalus", "IJ-45", "Q-45"),
    ]
    for name, code, repl in projects:
        (root / f"project-{name.lower()}.md").write_text(
            f"# Project {name}\n\nProject {name} uses protocol {code} for authentication between its services.\n",
            encoding="utf-8",
        )
        (root / f"catalogue-{name.lower()}.md").write_text(
            f"# Protocol catalogue\n\nProtocol {code} was retired. The replacement code is {repl}.\n",
            encoding="utf-8",
        )
    for i in range(10):
        (root / f"service-{i:02d}.md").write_text(
            f"# Service {i}\n\nThe authentication protocol for service {i} is a local password use policy.\n",
            encoding="utf-8",
        )
    return projects


def test_retrieve_read_follows_an_identifier_without_an_llm(tmp_path):
    docs = tmp_path / "docs"
    projects = _hop_corpus(docs)
    engine = LocusEngine(store_path=tmp_path / "store")
    engine.index(docs)
    calls = []

    def llm(question, hits):
        calls.append(question)
        return "should-not-run"

    for name, code, repl in projects:
        query = f"What authentication protocol does Project {name} use now?"
        flat = engine.retrieve(query, limit=5)
        assert not any(repl in c.content for c in flat), name
        read = engine.retrieve_read(query, limit=5, max_steps=3)
        assert read.llm_used is False
        assert len(read.steps) >= 2
        assert code in read.steps[1].query
        assert any(repl in c.content for c in read.chunks), name
    assert calls == []
    engine.retrieve_read(
        "What authentication protocol does Project Orion use now?",
        limit=5, max_steps=2, llm=llm,
    )
    assert calls  # the explicit callable is the only LLM


def test_retrieve_read_bounds_steps_and_stops_on_done(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Alpha\n\nProtocol AB-11 is mentioned here for authentication.\n", encoding="utf-8")
    engine = LocusEngine(store_path=tmp_path / "store")
    engine.index(docs)
    seen = []

    def always(question, hits):
        seen.append(len(seen))
        return f"extra-{len(seen)}"

    with pytest.raises(ValueError):
        engine.retrieve_read("authentication", max_steps=0)
    capped = engine.retrieve_read("authentication protocol", limit=3, max_steps=100, llm=always)
    assert len(capped.steps) == 8
    assert len(seen) == 7  # the last step does not ask for another query

    def done(question, hits):
        return "DONE"

    once = engine.retrieve_read("authentication protocol", limit=3, max_steps=4, llm=done)
    assert len(once.steps) == 1
    assert once.steps[0].note == "llm: done"


def test_mcp_retrieve_read_and_index_flags(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    docs = tmp_path / "docs"
    _hop_corpus(docs)
    store = str(tmp_path / "store")
    indexed = _call_tool("locus_index", {"path": str(docs), "store_path": store, "toc": True})
    assert indexed["chunks"] > 0
    out = _call_tool("locus_retrieve_read", {
        "query": "What authentication protocol does Project Orion use now?",
        "store_path": store,
        "limit": 5,
        "max_steps": 3,
        "llm": False,
        "track": False,
    })
    assert "error" not in out
    assert len(out["steps"]) >= 2
    assert any("Q-41" in row["content"] for row in out["results"])
    missing = _call_tool("locus_index", {
        "path": str(docs), "store_path": store, "context_llm": True,
    })
    assert "error" in missing
    assert "API" in missing["error"] or "credential" in missing["error"].lower() or "OPEN" in missing["error"]


def test_default_open_does_not_write_overlay_meta(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Bearings and seals\n\nThe ceramic bearing needs a seal.\n", encoding="utf-8")
    store = tmp_path / "store"
    engine = LocusEngine(store_path=store)
    engine.index(docs)
    engine.retrieve("ceramic bearing", limit=2)
    import sqlite3
    conn = sqlite3.connect(store / "corpus" / "corpus.sqlite3")
    keys = {r[0] for r in conn.execute("SELECT key FROM meta")}
    conn.close()
    assert "contextual" not in keys
    assert "toc" not in keys
    # Re-opening must not start writing them either.
    again = LocusEngine(store_path=store)
    again.retrieve("ceramic bearing", limit=2)
    conn = sqlite3.connect(store / "corpus" / "corpus.sqlite3")
    keys = {r[0] for r in conn.execute("SELECT key FROM meta")}
    conn.close()
    assert "contextual" not in keys
    assert "toc" not in keys
    assert json.dumps(again.retrieve("ceramic", limit=1)[0].content)
