"""Optional meaning candidates: off by default, gated, incremental, filtered."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from locus.core import LocusEngine
from locus.meaning import CUTOFF, INSTALL_HINT, MODEL

ROOT = Path(__file__).resolve().parent.parent
fastembed = pytest.importorskip("fastembed")


def _store(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "leave.md").write_text("Full-time staff accrue paid time off. The yearly grant is 24 days.\n")
    (docs / "wifi.md").write_text("The staff wireless network is Lumen-Staff.\n")
    (docs / "other.md").write_text("Visitor badges are kept at reception.\n")
    (docs / "tagged.md").write_text("---\ntags: [ops]\n---\nReload last night's database copy when booking rows disappear.\n")
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(docs)
    return eng, docs


def test_meaning_off_matches_plain_retrieve(tmp_path):
    eng, _ = _store(tmp_path)
    plain = eng.retrieve("paid time off", limit=3, use_cache=False)
    again = eng.retrieve("paid time off", limit=3, use_cache=False, meaning=False)
    assert [h.chunk_id for h in plain] == [h.chunk_id for h in again]
    assert all(h.provenance != "meaning" for h in plain)


def test_meaning_finds_a_reworded_note_and_rejects_nonsense(tmp_path):
    eng, _ = _store(tmp_path)
    hits = eng.retrieve("how many vacation days do employees get", limit=5, meaning=True, use_cache=False)
    assert any(h.doc_path == "leave.md" for h in hits)
    assert eng.retrieve("xyzzy plugh", limit=5, meaning=True, use_cache=False) == []
    why = eng.explain(hits[0].chunk_id, "how many vacation days do employees get")
    # explain reports a meaning score only when the engine default is on
    eng.meaning = True
    explained = eng.explain(
        next(h.chunk_id for h in hits if h.doc_path == "leave.md"),
        "how many vacation days do employees get",
    )
    assert explained.get("meaning_score", 0) >= CUTOFF
    assert "Meaning:" in explained["narrative"]


def test_meaning_respects_tag_filter_and_forget(tmp_path):
    eng, docs = _store(tmp_path)
    hits = eng.retrieve(
        "recover missing booking rows", limit=5, meaning=True, use_cache=False,
        filters={"tags": ["ops"]},
    )
    assert hits and all(h.doc_path == "tagged.md" for h in hits)
    eng.forget("tagged.md")
    again = eng.retrieve("recover missing booking rows", limit=5, meaning=True, use_cache=False)
    assert all(h.doc_path != "tagged.md" for h in again)


def test_meaning_updates_only_changed_notes(tmp_path):
    eng, docs = _store(tmp_path)
    eng.retrieve("paid time off", limit=1, meaning=True, use_cache=False)
    import sqlite3
    conn = sqlite3.connect(tmp_path / ".locus" / "meaning.sqlite3")
    before = dict(conn.execute("SELECT doc_path, content_sha FROM vectors"))
    conn.close()
    (docs / "wifi.md").write_text("The staff wireless network is now Lumen-Guest.\n")
    eng.index(docs)
    conn = sqlite3.connect(tmp_path / ".locus" / "meaning.sqlite3")
    after = dict(conn.execute("SELECT doc_path, content_sha FROM vectors"))
    meta = dict(conn.execute("SELECT key, value FROM meta"))
    conn.close()
    assert after["leave.md"] == before["leave.md"]
    assert after["wifi.md"] != before["wifi.md"]
    assert meta["model"] == MODEL


def test_cli_meaning_flag(tmp_path):
    eng, docs = _store(tmp_path)
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    out = subprocess.run(
        [sys.executable, "-m", "locus", "--store", str(tmp_path / ".locus"),
         "retrieve", "how many vacation days do employees get", "--limit", "3", "--raw", "--meaning"],
        check=True, capture_output=True, text=True, env=env,
    ).stdout
    rows = json.loads(out)
    assert any(r["doc_path"] == "leave.md" for r in rows)


def test_missing_fastembed_is_a_clear_error(tmp_path, monkeypatch):
    import locus.meaning as meaning
    monkeypatch.setattr(meaning, "_ENCODER", None)

    def boom(*_a, **_k):
        raise ImportError(INSTALL_HINT)

    monkeypatch.setattr(meaning, "encode", boom)
    eng, _ = _store(tmp_path)
    with pytest.raises(ImportError, match="dense-lite"):
        eng.retrieve("vacation days", limit=3, meaning=True, use_cache=False)
