"""First-run hints: zero-file index runs, empty stores, and scores that would display as 0.0000."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from locus.core import LocusEngine
from locus.hints import (
    NO_MATCH_FILTERED_MCP,
    NO_MATCH_MCP,
    format_score,
    report_score,
    zero_match_hint,
)
from locus.mcp.server import _call_tool


def _cli(*argv):
    return subprocess.run([sys.executable, "-m", "locus", *argv], capture_output=True, text=True, timeout=120)


def _notes(folder: Path, docs: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in docs.items():
        (folder / name).write_text(text)
    return folder


# --- zero files matched ------------------------------------------------------

def test_cli_index_txt_only_folder_keeps_json_and_hints_on_stderr(tmp_path):
    src = _notes(tmp_path / "txt", {"a.txt": "hello world"})
    out = _cli("--store", str(tmp_path / "s"), "index", str(src), "--pattern", "**/*.md")
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"files": 0, "chunks": 0, "triples": 0}
    assert "--pattern '**/*.txt'" in out.stderr
    assert "1 .txt file" in out.stderr


def test_cli_index_markdown_folder_has_no_hint(tmp_path):
    src = _notes(tmp_path / "md", {"a.md": "# A\n\nhello world"})
    out = _cli("--store", str(tmp_path / "s"), "index", str(src))
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["files"] == 1
    assert "hint" not in out.stderr
    # Re-indexing an unchanged folder adds 0 chunks but still matched a file: no hint.
    again = _cli("--store", str(tmp_path / "s"), "index", str(src))
    assert "hint" not in again.stderr


def test_cli_sync_hint(tmp_path):
    src = _notes(tmp_path / "rst", {"a.rst": "Title\n=====\n\ntext"})
    out = _cli("--store", str(tmp_path / "s"), "sync", str(src), "--pattern", "**/*.md")
    assert out.returncode == 0, out.stderr
    assert "--pattern '**/*.rst'" in out.stderr


def test_zero_match_hint_variants(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "no files" in zero_match_hint(empty, "**/*.md")
    assert "does not exist" in zero_match_hint(tmp_path / "missing", "**/*.md")
    bins = _notes(tmp_path / "bins", {"a.pdf": "x", "b.png": "y"})
    msg = zero_match_hint(bins, "**/*.md")
    assert ".pdf" in msg and "none of a supported text type" in msg
    msg = zero_match_hint(bins, None)
    assert msg.startswith(f"0 files matched the default file types in {bins}.")
    assert ".pdf" in msg
    mixed = _notes(tmp_path / "mixed", {"a.txt": "x", "b.txt": "y", "c.py": "z"})
    msg = zero_match_hint(mixed, "**/*.md")
    assert "2 .txt files" in msg and "1 .py file" in msg and "'**/*.txt'" in msg
    # Tool directories are not counted.
    hidden = tmp_path / "hidden"
    _notes(hidden / ".git", {"config.txt": "x"})
    assert "no files" in zero_match_hint(hidden, "**/*.md")


def test_mcp_index_hint_only_when_zero_matched(tmp_path):
    eng = LocusEngine(store_path=tmp_path / "s")
    txt = _notes(tmp_path / "txt", {"a.txt": "hello"})
    out = _call_tool("locus_index", {"path": str(txt), "pattern": "**/*.md"}, engine=eng)
    assert {"files", "chunks", "triples"} <= out.keys()
    assert 'pattern "**/*.txt"' in out["hint"]
    md = _notes(tmp_path / "md", {"a.md": "# A\n\nhello"})
    out = _call_tool("locus_index", {"path": str(md)}, engine=eng)
    assert "hint" not in out
    out = _call_tool("locus_index", {"path": str(md / "a.md")}, engine=eng)
    assert "hint" not in out


def test_mcp_sync_hint(tmp_path):
    eng = LocusEngine(store_path=tmp_path / "s")
    txt = _notes(tmp_path / "txt", {"a.txt": "hello"})
    out = _call_tool("locus_sync", {"path": str(txt), "pattern": "**/*.md"}, engine=eng)
    assert "hint" in out


# --- empty store ---------------------------------------------------------------

def test_cli_retrieve_empty_store(tmp_path):
    out = _cli("--store", str(tmp_path / "empty"), "retrieve", "anything")
    assert out.returncode == 0, out.stderr
    assert "No results. The store is empty; run: locus index <folder>" in out.stdout
    raw = _cli("--store", str(tmp_path / "empty"), "retrieve", "anything", "--raw")
    assert json.loads(raw.stdout) == []
    assert "store is empty" in raw.stderr.lower()


def test_cli_retrieve_no_match_does_not_claim_empty(tmp_path):
    src = _notes(tmp_path / "md", {f"n{i}.md": f"# Note {i}\n\nThe pump station report {i}." for i in range(3)})
    store = str(tmp_path / "s")
    assert _cli("--store", store, "index", str(src)).returncode == 0
    out = _cli("--store", store, "retrieve", "zebraxylophone")
    assert out.stdout.startswith("No results.")
    assert "empty" not in out.stdout
    raw = _cli("--store", store, "retrieve", "zebraxylophone", "--raw")
    assert "empty" not in raw.stderr


def test_mcp_retrieve_empty_store_hint(tmp_path):
    eng = LocusEngine(store_path=tmp_path / "s")
    out = _call_tool("locus_retrieve", {"query": "anything", "track": False}, engine=eng)
    assert out["results"] == []
    assert out["hint"] == "store is empty, call locus_index first"
    out = _call_tool("locus_retrieve_read", {"query": "anything"}, engine=eng)
    assert out["results"] == []
    assert out["hint"] == "store is empty, call locus_index first"


def _pump_engine(tmp_path):
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(_notes(tmp_path / "md", {f"n{i}.md": f"# Note {i}\n\nThe pump station report {i}." for i in range(3)}))
    return eng


def test_mcp_retrieve_with_hits_has_no_hint(tmp_path):
    eng = _pump_engine(tmp_path)
    for tool in ("locus_retrieve", "locus_retrieve_read"):
        out = _call_tool(tool, {"query": "pump zebraxylophone", "track": False}, engine=eng)
        assert out["results"] and "hint" not in out


def test_mcp_no_match_hint_says_to_reword(tmp_path):
    eng = _pump_engine(tmp_path)
    for tool in ("locus_retrieve", "locus_retrieve_read"):
        out = _call_tool(tool, {"query": "zebraxylophone", "track": False}, engine=eng)
        assert out["results"] == [] and out["hint"] == NO_MATCH_MCP
    assert "empty" not in NO_MATCH_MCP


def test_mcp_no_match_hint_blames_filters_only_when_they_removed_hits(tmp_path):
    eng = _pump_engine(tmp_path)
    args = {"filters": {"tags": ["nosuchtag"]}, "track": False}
    out = _call_tool("locus_retrieve", {"query": "pump", **args}, engine=eng)
    assert out["results"] == [] and out["hint"] == NO_MATCH_FILTERED_MCP
    out = _call_tool("locus_retrieve", {"query": "zebraxylophone", **args}, engine=eng)
    assert out["results"] == [] and out["hint"] == NO_MATCH_MCP


def test_mcp_query_without_words_has_no_hint(tmp_path):
    out = _call_tool("locus_retrieve", {"query": "?!", "track": False}, engine=_pump_engine(tmp_path))
    assert out["results"] == [] and "hint" not in out


@pytest.mark.parametrize("backend,analyzer", [("fts5", "plain"), ("fts5", "porter"), ("legacy", "porter")])
def test_mcp_filter_hint_uses_the_index_terms(tmp_path, monkeypatch, backend, analyzer):
    monkeypatch.setenv("LOCUS_INDEX_BACKEND", backend)
    monkeypatch.setenv("LOCUS_ANALYZER", analyzer)
    eng = _pump_engine(tmp_path)
    out = _call_tool("locus_retrieve", {"query": "stations" if analyzer == "porter" else "station",
                                        "filters": {"tags": ["nosuchtag"]}, "track": False}, engine=eng)
    assert out["hint"] == NO_MATCH_FILTERED_MCP


# --- scores -------------------------------------------------------------------

def test_format_and_report_score():
    assert format_score(0.1234) == "0.1234"
    assert format_score(0.0) == "0.0000"
    assert format_score(1e-06) == "0.000001"
    assert format_score(1.5e-05) == "0.000015"
    assert format_score(-0.5) == "-0.5000"
    assert report_score(0.123456) == 0.1235
    assert report_score(0.0) == 0.0
    assert report_score(1e-06) == 1e-06
    assert report_score(4.4e-05) == 4.4e-05


def test_one_document_hit_does_not_display_zero(tmp_path):
    src = _notes(tmp_path / "one", {"only.md": "# Only\n\nThe pumphouse valve was replaced in March.\n"})
    store = str(tmp_path / "s")
    assert _cli("--store", store, "index", str(src)).returncode == 0
    out = _cli("--store", store, "retrieve", "valve")
    assert "only.md" in out.stdout
    assert "score=0.0000 " not in out.stdout
    # A one-document store uses the tiny-store IDF (locus.memory.corpus.TINY_CORPUS_DOCS),
    # so an exact match scores like a match, not like FTS5's 1e-6 floor.
    assert "score=0.000001 " not in out.stdout
    assert "score=0.2877 " in out.stdout
    raw = json.loads(_cli("--store", store, "retrieve", "valve", "--raw").stdout)
    assert raw[0]["doc_path"] == "only.md"
    assert raw[0]["score"] > 0
    eng = LocusEngine(store_path=store)
    mcp = _call_tool("locus_retrieve", {"query": "valve", "track": False}, engine=eng)
    assert mcp["results"][0]["score"] > 0


# --- ranking stability ---------------------------------------------------------

RANK_DOCS = {
    "pump.md": "# Pump station\n\nThe pump station on Elm Road was upgraded in 2024. The valve schedule changed.\n",
    "valve.md": "# Valve maintenance\n\nValves are inspected quarterly. The main valve was replaced after a leak.\n",
    "budget.md": "# Budget\n\nThe 2025 budget covers pump replacement and pipe lining.\n",
    "crew.md": "# Crew\n\nMaria Chen leads the night crew. The crew handles leak response.\n",
    "pipes.md": "# Pipes\n\nCast iron pipes under Oak Street are scheduled for lining in 2026.\n",
    "meters.md": "# Meters\n\nSmart meters report hourly usage to the billing system.\n",
}

# Captured on main (2f850bd) before this change.
RANK_EXPECTED = {
    "valve": ["valve.md", "pump.md"],
    "pump replacement": ["budget.md", "pump.md", "valve.md"],
    "leak": ["valve.md", "crew.md"],
    "lining pipes": ["pipes.md", "budget.md"],
    "crew": ["crew.md"],
    "hourly billing": ["meters.md"],
}


@pytest.mark.parametrize("query", list(RANK_EXPECTED))
def test_ranking_unchanged(tmp_path, query):
    src = _notes(tmp_path / "src", RANK_DOCS)
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(src)
    assert [c.doc_path for c in eng.retrieve(query, limit=6)] == RANK_EXPECTED[query]
