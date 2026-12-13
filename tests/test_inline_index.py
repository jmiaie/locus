"""locus_index with inline content + virtual_path (no filesystem access needed)."""
import pytest

from locus.core import LocusEngine, validate_virtual_path
from locus.mcp.server import _call_tool

NOTE = (
    "---\ndate: 2026-12-10\ntags: [standup]\n---\n"
    "# Standup\n\nKai deployed the Heron cluster on Monday. "
    "Maria Chen works at Acme. The rollback plan is in [[Runbook]].\n"
)


@pytest.fixture()
def engine(tmp_path):
    return LocusEngine(store_path=tmp_path / ".locus")


@pytest.mark.parametrize("profile", [None, "core"])
def test_index_inline_then_retrieve_and_forget(engine, profile):
    res = _call_tool("locus_index", {"content": NOTE, "virtual_path": "notes/standup.md"},
                     engine=engine, profile=profile)
    assert "error" not in res and res["chunks"] >= 1 and res["doc"] == "notes/standup.md"
    assert res["triples"] >= 1
    hits = _call_tool("locus_retrieve", {"query": "Heron cluster deployed", "track": True},
                      engine=engine, profile=profile)["results"]
    assert hits and hits[0]["doc_path"] == "notes/standup.md"
    assert engine.kg.query_entity("Maria Chen")

    gone = _call_tool("locus_forget", {"doc_path": "notes/standup.md"}, engine=engine, profile=profile)
    assert gone["removed_chunks"] >= 1 and gone["removed_triples"] >= 1
    assert gone.get("removed_bulletin_entries", 0) >= 1
    assert engine.corpus.get_chunks_for_doc("notes/standup.md") == []
    assert not _call_tool("locus_retrieve", {"query": "Heron cluster deployed"},
                          engine=engine, profile=profile).get("results")
    with engine.kg._conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM triples WHERE source = ?", ("notes/standup.md",)).fetchone()[0] == 0


def test_reindex_same_virtual_path_replaces_and_dedups(engine):
    first = engine.index_text(NOTE, "standup.md")
    assert first["chunks"] >= 1
    assert engine.index_text(NOTE, "standup.md")["chunks"] == 0  # unchanged: skipped
    engine.index_text("# Standup\n\nNothing about clusters, only the budget review.\n", "standup.md")
    assert not engine.retrieve("Heron", use_cache=False)
    assert engine.retrieve("budget review", use_cache=False)[0].doc_path == "standup.md"
    with engine.kg._conn() as conn:  # old extracted triples were replaced
        assert not conn.execute(
            "SELECT 1 FROM triples WHERE source = ? AND object LIKE '%Acme%'", ("standup.md",)).fetchall()


def test_txt_extension_is_plain_text(engine):
    engine.index_text("# not a heading here\nplain words about pumps\n", "a/b.txt")
    assert engine.retrieve("pumps", use_cache=False)[0].doc_path == "a/b.txt"


@pytest.mark.parametrize("bad", [
    "", " ", "/etc/passwd", "~/notes.md", "../escape.md", "notes/../../x.md", "a/./b.md",
    "a//b.md", "C:/x.md", "c:x.md", "file://x.md", "a\\b.md", "..\\x.md", "a/\x00b.md",
    "a/ b.md", "x" * 513,
])
def test_virtual_path_rejects_unsafe(engine, bad):
    with pytest.raises(ValueError):
        validate_virtual_path(bad)
    res = _call_tool("locus_index", {"content": "Some text about pumps.", "virtual_path": bad}, engine=engine)
    assert "error" in res and res["chunks"] == 0
    assert engine.corpus.list_docs() == []


@pytest.mark.parametrize("ok", ["a.md", "notes/2026/standup.md", "my note.md", "a/.hidden.md", "a..b.md"])
def test_virtual_path_accepts_relative(ok):
    assert validate_virtual_path(ok) == ok


def test_argument_errors(engine, tmp_path):
    both = _call_tool("locus_index", {"path": str(tmp_path), "content": "x", "virtual_path": "a.md"}, engine=engine)
    assert "not both" in both["error"]
    assert "both content and virtual_path" in _call_tool(
        "locus_index", {"content": "text"}, engine=engine)["error"]
    assert "both content and virtual_path" in _call_tool(
        "locus_index", {"virtual_path": "a.md"}, engine=engine)["error"]
    assert "error" in _call_tool("locus_index", {}, engine=engine)
    assert "error" in _call_tool("locus_index", {"content": 5, "virtual_path": "a.md"}, engine=engine)


def test_too_large_content_is_refused(engine, monkeypatch):
    from locus import core
    monkeypatch.setattr(core, "MAX_INLINE_BYTES", 100)
    res = _call_tool("locus_index", {"content": "word " * 50, "virtual_path": "big.md"}, engine=engine)
    assert "larger than" in res["error"]


def test_inline_does_not_touch_the_filesystem(engine, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine.index_text(NOTE, "notes/standup.md")
    assert not (tmp_path / "notes").exists()


def test_replacing_inline_doc_clears_its_bulletin_entries(engine):
    engine.index_text(NOTE, "standup.md")
    assert engine.retrieve("Heron cluster", track=True, use_cache=False)
    assert any(e.doc_path == "standup.md" for e in engine.bulletin._all.values())
    engine.index_text(NOTE, "standup.md")  # unchanged: entries kept
    assert any(e.doc_path == "standup.md" for e in engine.bulletin._all.values())
    engine.index_text("# Standup\n\nOnly the budget review this week.\n", "standup.md")
    assert not any(e.doc_path == "standup.md" for e in engine.bulletin._all.values())


def test_concurrent_replacements_leave_one_consistent_version(engine):
    import threading
    versions = [f"# V{i}\n\nOwner{i} Smith works at Corp{i}. Owner{i} Smith leads Team{i}.\n" for i in range(8)]
    errors = []

    def run(text):
        try:
            engine.index_text(text, "race.md")
        except Exception as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(v,)) for v in versions for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors  # unserialised replacements raised IntegrityError before the lock
    body = engine.corpus.get_chunks_for_doc("race.md")[0].content
    winner = next(i for i in range(8) if f"Owner{i}" in body)
    with engine.kg._conn() as conn:
        rows = conn.execute("SELECT subject, object FROM triples WHERE source = ? AND extracted = 1",
                            ("race.md",)).fetchall()
    assert rows and all(str(winner) in (s + o) for s, o in rows)
