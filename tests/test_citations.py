"""Citations: every retrieval hit says which lines of which version of a file it is from."""

import hashlib
import json
import random
import sqlite3

import pytest

from locus import LocusEngine
from locus._sqlite import add_column
from locus.mcp.server import _call_tool
from locus.memory.chunker import Chunker

NOTE = """---
title: Backups
date: 2026-03-01
---

# Heron backup runbook

## Schedule

- Snapshots run nightly at 02:00.
- Copies go to the vault.

## Restore

Ask Priya for the restore key.
"""

BASIS = {"path", "line_start", "line_end", "content_sha256", "indexed_at", "basis"}


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@pytest.fixture
def docs(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "backup.md").write_bytes(NOTE.encode())
    (d / "plain.txt").write_bytes(b"\n\nfirst zebra line\nsecond line\n\nthird quagga line\n")
    (d / "page.html").write_bytes(b"<html><body><h1>Okapi</h1>\n<p>The okapi page text.</p></body></html>")
    return d


@pytest.fixture
def engine(tmp_path, docs):
    e = LocusEngine(store_path=tmp_path / "store")
    e.index(docs)
    return e


def lines(path, citation):
    return path.read_text().split("\n")[citation["line_start"] - 1:citation["line_end"]]


def test_hit_cites_the_lines_and_hash_of_its_file(engine, docs):
    hit = engine.retrieve("restore key Priya", limit=1)[0]
    c = hit.citation
    assert set(c) == BASIS
    assert c["path"] == "backup.md" and c["basis"] == "indexed"
    assert lines(docs / "backup.md", c) == ["## Restore", "", "Ask Priya for the restore key."]
    assert c["content_sha256"] == sha((docs / "backup.md").read_bytes())
    assert c["indexed_at"].endswith("+00:00")


def test_a_joined_title_is_inside_the_cited_lines(engine, docs):
    c = engine.retrieve("Heron snapshots nightly", limit=1)[0].citation
    got = lines(docs / "backup.md", c)
    assert got[0] == "# Heron backup runbook" and got[-1] == "- Copies go to the vault."


def test_plain_text_and_converted_formats(engine, docs):
    c = engine.retrieve("quagga", limit=1)[0].citation
    assert lines(docs / "plain.txt", c)[0] == "first zebra line"
    assert lines(docs / "plain.txt", c)[-1] == "third quagga line"
    c = engine.retrieve("okapi", limit=1)[0].citation  # HTML is converted, so its lines are unknown
    assert (c["line_start"], c["line_end"]) == (None, None)
    assert c["content_sha256"] == sha((docs / "page.html").read_bytes())


def test_hash_is_of_the_indexed_version_until_the_next_index(engine, docs):
    old = sha((docs / "backup.md").read_bytes())
    (docs / "backup.md").write_text(NOTE.replace("Priya", "Tomas"))
    hit = engine.retrieve("restore key", limit=1)[0]
    assert "Priya" in hit.content and hit.citation["content_sha256"] == old
    engine.index(docs)
    hit = engine.retrieve("restore key", limit=1)[0]
    assert "Tomas" in hit.content
    assert hit.citation["content_sha256"] == sha((docs / "backup.md").read_bytes()) != old


def test_text_and_hash_come_from_one_read(engine, docs, monkeypatch):
    """An edit while a file is being indexed must not pair old text with the new hash."""
    from pathlib import Path
    note = docs / "race.md"
    note.write_text("# Race\n\nthe walrus version\n")
    before = sha(note.read_bytes())
    real = Path.read_bytes

    def read_then_edit(self):
        raw = real(self)
        if self == note:
            self.write_text("# Race\n\nthe narwhal version\n")
        return raw

    monkeypatch.setattr(Path, "read_bytes", read_then_edit)
    engine.corpus.add_file(note, base_path=docs)
    monkeypatch.undo()
    hit = engine.retrieve("race version", limit=1)[0]
    assert "walrus" in hit.content and hit.citation["content_sha256"] == before


def test_a_document_replaced_mid_query_gets_no_hash(engine, docs):
    hit = engine.retrieve("restore key", limit=1)[0]
    (docs / "backup.md").write_text(NOTE.replace("Priya", "Tomas"))
    engine.index(docs)
    c = engine.corpus.citations([hit])[0]  # hit still holds the old text
    assert c["path"] == "backup.md"
    assert c["content_sha256"] is None and c["line_start"] is None


@pytest.mark.parametrize("parent", ["section", "doc"])
def test_parent_results_and_their_spans(engine, docs, parent):
    hit = engine.retrieve("restore key Priya", limit=1, parent=parent)[0]
    got = lines(docs / "backup.md", hit.citation)
    assert got[0] == ("## Restore" if parent == "section" else "# Heron backup runbook")
    assert got[-1] == "Ask Priya for the restore key."
    span = hit.spans[0]
    assert lines(docs / "backup.md", span) == ["## Restore", "", "Ask Priya for the restore key."]


def test_inline_text(engine):
    text = "# Standup\r\n\r\nThe pangolin shipped.\r\n"
    engine.index_text(text, "notes/standup.md")
    c = engine.retrieve("pangolin", limit=1)[0].citation
    assert c["path"] == "notes/standup.md" and (c["line_start"], c["line_end"]) == (1, 3)
    assert c["content_sha256"] == sha(text.encode())


def test_every_search_tool_returns_it(engine, tmp_path):
    def rows(name, **args):
        out = json.loads(json.dumps(_call_tool(name, args, engine=engine)))
        return out["results"]
    want = engine.retrieve("restore key", limit=1)[0].citation
    assert rows("locus_retrieve", query="restore key")[0]["citation"] == want
    assert rows("locus_retrieve_read", query="restore key")[0]["citation"] == want
    assert rows("locus_multi_retrieve", queries=["restore key", "Priya"])[0]["citation"] == want
    hit = engine.retrieve("restore key", limit=1)[0]
    assert engine.explain(hit.chunk_id, "restore key")["citation"] == want
    assert rows("locus_retrieve", query="restore key", mode="hybrid")[0]["citation"] == want
    registry = str(tmp_path / "cluster.json")
    _call_tool("locus_add_node", {"cluster_path": registry, "name": "a", "store_path": str(engine.store_path)})
    assert rows("locus_cluster_retrieve", cluster_path=registry, query="restore key")[0]["citation"] == want


def strip_to_1_6(store):
    """Turn *store* into one Locus 1.6.0 could have written."""
    conn = sqlite3.connect(store / "corpus" / "corpus.sqlite3")
    with conn:
        for rowid, meta in conn.execute("SELECT rowid, metadata FROM chunks").fetchall():
            m = json.loads(meta)
            m.pop("lines")
            conn.execute("UPDATE chunks SET metadata = ? WHERE rowid = ?", (json.dumps(m), rowid))
        conn.execute("ALTER TABLE sections DROP COLUMN line_start")
        conn.execute("ALTER TABLE sections DROP COLUMN line_end")
    conn.close()


def test_upgrade_adds_lines_on_the_next_index_without_a_rebuild(engine, docs):
    strip_to_1_6(engine.store_path)
    old = LocusEngine(store_path=engine.store_path)
    c = old.retrieve("restore key", limit=1)[0].citation
    assert c["line_start"] is None and c["content_sha256"] == sha((docs / "backup.md").read_bytes())
    facts = old.kg.stats()
    assert old.index(docs)["chunks"] == 0  # nothing counts as changed
    c = old.retrieve("restore key", limit=1)[0].citation
    assert lines(docs / "backup.md", c)[0] == "## Restore"
    assert old.retrieve("restore key", limit=1, parent="section")[0].citation["line_start"] == c["line_start"]
    assert old.kg.stats() == facts


@pytest.mark.parametrize("config", [
    {"chunk_words": 400}, {"chunk_words": 12, "overlap_words": 4},
    {"chunk_words": 12, "overlap_words": 4, "heading_context": True},
    {"chunk_words": 15, "overlap_words": 3, "boundaries": "lines"},
])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_cited_lines_hold_exactly_the_chunk(config, newline):
    """Random documents: a chunk's first and last word are on the first and last cited line."""
    rng = random.Random(7)
    for n in range(60):
        out, word = [], 0
        if n % 2:
            out += ["---", "title: t", "---"]
        for _ in range(rng.randint(1, 25)):
            kind = rng.random()
            if kind < 0.25:
                out.append(f"{'#' * rng.randint(1, 4)} h{word}")
                word += 1
            elif kind < 0.45:
                out.append(rng.choice(["", "   ", "\t"]))
            else:
                k = rng.randint(1, 9)
                out.append(" " * rng.randint(0, 3) + " ".join(f"w{word + i}" for i in range(k)))
                word += k
        text = newline.join(out)
        source = text.split("\n")
        chunks, sections = Chunker(**config).chunk_text_with_sections(text, "d.md")
        by_id = {s.id: s for s in sections}
        for c in chunks:
            sec = by_id[c.metadata["parent_id"]]
            a, b = c.metadata["span"]
            words = sec.content[a:b].split()
            first, last = c.metadata["lines"]
            assert words[0] in source[first - 1].split(), (text, c)
            assert words[-1] in source[last - 1].split(), (text, c)
            assert sec.lines[0] <= first <= last <= sec.lines[1]
            assert source[sec.lines[0] - 1].split()[-1 if source[sec.lines[0] - 1].startswith("#") else 0] \
                == sec.content.split()[0]


def test_lone_carriage_returns_have_no_line_numbers(engine, docs):
    (docs / "mac.txt").write_bytes(b"one\rtwo ibex\rthree and four")
    engine.index(docs)
    c = engine.retrieve("ibex", limit=1)[0].citation
    assert c["line_start"] is None and c["content_sha256"]


def test_two_processes_may_upgrade_one_store_at_once(tmp_path):
    """Both see the column missing and add it; the second is told it exists, and goes on."""
    conn = sqlite3.connect(tmp_path / "x.sqlite3")
    conn.execute("CREATE TABLE sections (id TEXT)")
    for _ in range(2):
        add_column(conn, "sections", "line_start", "INTEGER")
    assert [r[1] for r in conn.execute("PRAGMA table_info(sections)")] == ["id", "line_start"]
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        add_column(conn, "absent", "line_start", "INTEGER")
