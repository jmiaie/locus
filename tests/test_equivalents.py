"""Phrase-safe equivalents for query words the corpus does not use."""

import json
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

from locus.core import LocusEngine
from locus.demo import NOTES_DIR
from locus.mcp.http_server import make_server
from locus.mcp.server import _call_tool
from locus.memory.corpus import fts5_available

ROOT = Path(__file__).resolve().parent.parent
BACKENDS = ["fts5", "legacy"] if fts5_available() else ["legacy"]

REVIEW = {
    "finance.md": "The annual revenue report is due in March.\n",
    "hr.md": "HR opened an incident after a staff complaint about the office kitchen.\n",
    "db.md": "Restore the database from last night's backup after data loss.\n",
    "leave.md": "Everyone gets 25 days of paid annual leave per year.\n",
    "other.md": "The office plants are watered on Tuesday.\n",
    "other2.md": "Visitor badges are kept at reception.\n",
}


def _write(folder: Path, files: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return folder


def _engine(tmp_path, files=None, backend="fts5", read_only=False, index=True) -> LocusEngine:
    store = tmp_path / f".locus-{backend}"
    eng = LocusEngine(store_path=store, index_backend=backend)
    if index:
        if files is None:
            eng.index(NOTES_DIR)
        else:
            eng.index(_write(tmp_path / f"docs-{backend}", files))
    if read_only:
        return LocusEngine(store_path=store, index_backend=backend, read_only=True)
    return eng


def _paths(hits):
    return [h.doc_path for h in hits]


@pytest.mark.parametrize("backend", BACKENDS)
def test_vacation_allowance_and_pto_find_time_off_notes(tmp_path, backend):
    eng = _engine(tmp_path, backend=backend)
    for query in ("vacation allowance", "how many PTO days do staff get", "PTO", "vacation"):
        hits = eng.retrieve(query, limit=5, use_cache=False)
        assert hits, query
        assert any("time-off" in h.doc_path for h in hits), (query, _paths(hits))
        assert hits[0].citation and hits[0].citation["content_sha256"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_vacation_does_not_match_a_note_that_only_shares_annual(tmp_path, backend):
    eng = _engine(tmp_path, REVIEW, backend=backend)
    hits = eng.retrieve("vacation", limit=5, use_cache=False)
    assert _paths(hits) == ["leave.md"]
    mixed = eng.retrieve("vacation allowance", limit=5, use_cache=False)
    assert "finance.md" not in _paths(mixed)
    assert "leave.md" in _paths(mixed)


@pytest.mark.parametrize("backend", BACKENDS)
def test_database_outage_keeps_the_database_note_first(tmp_path, backend):
    eng = _engine(tmp_path, REVIEW, backend=backend)
    hits = eng.retrieve("database outage", limit=5, use_cache=False)
    assert hits and hits[0].doc_path == "db.md"
    assert "hr.md" not in _paths(hits)


@pytest.mark.parametrize("backend", BACKENDS)
def test_unknown_words_still_return_nothing(tmp_path, backend):
    eng = _engine(tmp_path, backend=backend)
    assert eng.retrieve("sabbatical stipend", limit=5, use_cache=False) == []
    assert eng.retrieve("xyzzy plugh", limit=5, use_cache=False) == []
    assert eng.retrieve("allowance", limit=5, use_cache=False) == []


@pytest.mark.parametrize("backend", BACKENDS)
def test_queries_that_already_match_keep_their_ranking(tmp_path, backend):
    eng = _engine(tmp_path, backend=backend)
    annual = eng.retrieve("annual leave", limit=5, use_cache=False)
    assert [h.doc_path for h in annual] == [
        "handbook/time-off-2025.md", "handbook/time-off-2026.md",
    ]
    restore = eng.retrieve("restore database from backup", limit=3, use_cache=False)
    assert restore[0].doc_path == "runbooks/restore-database.md"
    assert restore[0].provenance == "bm25"
    outage = eng.retrieve("database outage", limit=5, use_cache=False)
    assert outage[0].doc_path == "meetings/2026-03-03-platform-weekly.md"


def test_explain_says_when_an_equivalent_matched(tmp_path):
    eng = _engine(tmp_path)
    hit = eng.retrieve("vacation allowance", limit=1, use_cache=False)[0]
    why = eng.explain(hit.chunk_id, "vacation allowance")
    assert why["bm25_equivalent_matches"] == [
        {"query": "vacation", "equivalent": "annual leave"},
    ]
    assert "vacation" in why["narrative"]
    assert "annual leave" in why["narrative"]
    assert "not the query's own words" in why["narrative"]
    own = eng.retrieve("annual leave", limit=1, use_cache=False)[0]
    plain = eng.explain(own.chunk_id, "annual leave")
    assert "bm25_equivalent_matches" not in plain
    assert "annual" in plain["bm25_matched_terms"]


def test_read_only_mcp_and_http_return_the_same_paraphrase_hits(tmp_path):
    _engine(tmp_path)
    ro = LocusEngine(store_path=tmp_path / ".locus-fts5", read_only=True)
    api = [h.doc_path for h in ro.retrieve("vacation allowance", limit=3, use_cache=False)]
    mcp = _call_tool(
        "locus_retrieve",
        {"query": "vacation allowance", "limit": 3, "track": False},
        engine=ro,
    )
    assert [r["doc_path"] for r in mcp["results"]] == api
    assert mcp["results"][0]["citation"]["basis"] == "indexed"

    server = make_server(ro, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        body = json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "locus_retrieve", "arguments": {
                "query": "vacation allowance", "limit": 3, "track": False,
            }},
        }).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/rpc", data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode())
        text = payload["result"]["content"][0]["text"]
        data = json.loads(text)
        assert [r["doc_path"] for r in data["results"]] == api
    finally:
        server.shutdown()
        server.server_close()


def test_cli_finds_vacation_allowance(tmp_path):
    store = tmp_path / ".locus"
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    subprocess.run(
        [sys.executable, "-m", "locus", "--store", str(store), "index", str(NOTES_DIR)],
        check=True, capture_output=True, env=env,
    )
    out = subprocess.run(
        [sys.executable, "-m", "locus", "--store", str(store), "retrieve",
         "vacation allowance", "--limit", "3", "--raw"],
        check=True, capture_output=True, text=True, env=env,
    ).stdout
    rows = json.loads(out)
    assert rows and any("time-off" in r["doc_path"] for r in rows)
    explained = subprocess.run(
        [sys.executable, "-m", "locus", "--store", str(store), "explain",
         rows[0]["chunk_id"], "--query", "vacation allowance"],
        check=True, capture_output=True, text=True, env=env,
    ).stdout
    why = json.loads(explained)
    assert why["bm25_equivalent_matches"]
    assert "not the query's own words" in why["narrative"]
