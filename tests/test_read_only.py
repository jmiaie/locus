"""Read-only mode: --read-only / LOCUS_MCP_READ_ONLY=1 / LocusEngine(read_only=True)."""

import gc
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import urllib.request

import pytest

from locus import LocusCluster, LocusEngine, ReadOnlyStoreError
from locus.mcp import server
from locus.mcp.http_server import make_server
from locus.mcp.tools import (
    CORE_TOOLS, READ_ONLY_ENV, TOOL_ANNOTATIONS, TOOLS, read_only_tool, resolve_read_only,
)

READ_TOOLS = sorted(n for n in TOOLS if TOOL_ANNOTATIONS[n]["readOnlyHint"])


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_engines", {})
    monkeypatch.setattr(server, "_engine_modes", {})
    monkeypatch.setattr(server, "_clusters", {})
    monkeypatch.setattr(server, "_cluster_modes", {})
    monkeypatch.delenv(READ_ONLY_ENV, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def docs(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "auth.md").write_text(
        "---\ndate: 2026-01-02\ntags: [auth]\n---\n# Auth\n\nAlice Rivera leads the Auth team. See [[ops]].\n")
    (d / "ops.md").write_text("# Ops\n\nBob runs deploys for Alice Rivera on Fridays.\n")
    return d


@pytest.fixture
def store(tmp_path, docs):
    e = LocusEngine(store_path=tmp_path / "store")
    e.index(docs)
    e.add_fact("Alice Rivera", "owns", "Auth")
    e.add_alias("Alice", "Alice Rivera")
    hit = e.retrieve("Auth team", limit=1, track=True)[0]
    e.annotate(hit.chunk_id, "reviewed")
    e.mark_relevant(hit.chunk_id, "Auth team")
    LocusCluster(tmp_path / "cluster.json").add_node("one", str(tmp_path / "store"))
    (tmp_path / "qa.json").write_text(json.dumps([{"query": "Auth team", "expected_docs": ["auth.md"]}]))
    e.snapshot(str(tmp_path / "snap.tar.gz"))
    return tmp_path / "store"


def tree(root):
    """Every path under *root* with its content hash and modification time."""
    return {
        str(p.relative_to(root)): (
            (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) if p.is_file() else "dir")
        for p in sorted(root.rglob("*"))
    }


def arguments(tmp_path, chunk_id):
    """Working arguments for every tool, so a refusal is never just a missing argument."""
    a = {name: {} for name in TOOLS}
    q = {"query": "Auth team"}
    one = {"chunk_id": chunk_id}
    a.update({
        "locus_index": {"path": str(tmp_path / "docs")}, "locus_sync": {"path": str(tmp_path / "docs")},
        "locus_diff": {"path": str(tmp_path / "docs")},
        "locus_retrieve": {**q, "track": True}, "locus_retrieve_read": {**q, "track": True},
        "locus_prepare_context": q, "locus_expand_query": q,
        "locus_multi_retrieve": {"queries": ["Auth team", "deploys"]},
        "locus_explain": {**one, **q}, "locus_promote": one, "locus_get_annotations": one,
        "locus_inspect": {"doc_path": "auth.md"}, "locus_related_docs": {"doc_path": "auth.md"},
        "locus_forget": {"doc_path": "auth.md"},
        "locus_add_fact": {"subject": "A", "predicate": "b", "object": "C"},
        "locus_query_entity": {"entity": "Alice"}, "locus_timeline": {"entity": "Alice"},
        "locus_kg_traverse": {"start": "Alice"},
        "locus_add_alias": {"alias": "Al", "canonical": "Alice Rivera"},
        "locus_reason": {"question": "Who leads Auth?"},
        "locus_find_paths": {"entity_a": "Alice", "entity_b": "Auth"},
        "locus_export_kg": {"path": str(tmp_path / "kg.jsonl")},
        "locus_benchmark": {"qa_file": str(tmp_path / "qa.json")},
        "locus_ingest_ompa": {"vault_path": str(tmp_path / "docs")},
        "locus_ingest_github": {"repo": "nobody/nothing"},
        "locus_cluster_retrieve": {**q, "cluster_path": "cluster.json"},
        "locus_list_nodes": {"cluster_path": "cluster.json"},
        "locus_add_node": {"cluster_path": "cluster.json", "name": "x", "store_path": str(tmp_path / "x")},
        "locus_remove_node": {"cluster_path": "cluster.json", "name": "one"},
        "locus_snapshot": {"output_path": str(tmp_path / "out.tar.gz")},
        "locus_restore": {"snapshot_path": str(tmp_path / "snap.tar.gz"), "store_path": "restored"},
        "locus_snapshot_info": {"snapshot_path": str(tmp_path / "snap.tar.gz")},
        "locus_annotate": {**one, "label": "x"}, "locus_chunks_with_label": {"label": "reviewed"},
        "locus_mark_relevant": {**one, **q}, "locus_mark_irrelevant": {**one, **q},
    })
    return a


# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------

def rpc(proc, method, params=None, _id=[0]):
    _id[0] += 1
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": _id[0], "method": method, "params": params or {}}) + "\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


@pytest.mark.parametrize("profile", ["core", "full"])
@pytest.mark.parametrize("how", ["flag", "env", "module"])
def test_no_call_changes_anything_on_disk(tmp_path, store, profile, how):
    """Every tool of the profile, over real stdio, with arguments that would work.

    The switch trusts readOnlyHint. A tool wrongly marked read-only would fail
    here too: it would change a file, or SQLite would refuse it and it would
    come back as an error.
    """
    chunk_id = LocusEngine(store_path=store).retrieve("Auth team", limit=1)[0].chunk_id
    calls = arguments(tmp_path, chunk_id)
    before = tree(tmp_path)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", "locus", "mcp", "--store", str(store), "--profile", profile]
    if how == "module":
        cmd = [sys.executable, "-m", "locus.mcp.server", "--store", str(store), "--profile", profile]
    if how == "env":
        env[READ_ONLY_ENV] = "1"
    else:
        cmd.append("--read-only")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env, cwd=tmp_path)
    try:
        listed = {t["name"]: t for t in rpc(proc, "tools/list")["result"]["tools"]}
        names = CORE_TOOLS if profile == "core" else tuple(TOOLS)
        assert set(listed) == {n for n in names if n in READ_TOOLS}
        assert all(t["annotations"]["readOnlyHint"] for t in listed.values())
        assert "track" not in listed["locus_retrieve"]["inputSchema"]["properties"]
        for name in names:
            result = rpc(proc, "tools/call", {"name": name, "arguments": calls[name]})["result"]
            body = json.loads(result["content"][0]["text"])
            if name in READ_TOOLS:
                assert not result.get("isError"), (name, body)
            else:
                assert result["isError"] and body["read_only"] is True and body["tool"] == name
                assert "read-only" in body["error"]
        status = json.loads(rpc(proc, "tools/call", {"name": "locus_status"})["result"]["content"][0]["text"])
        assert status["read_only"] is True
        for method, params in [("resources/list", {}), ("resources/read", {"uri": "locus://doc/auth.md"}),
                               ("prompts/get", {"name": "locus_research", "arguments": {"topic": "Auth"}})]:
            assert "result" in rpc(proc, method, params)
            # A store named by the call is neither opened outside the rules nor created.
            rpc(proc, method, {**params, "store_path": str(tmp_path / "made-up")})
        rpc(proc, "tools/call", {"name": "locus_status", "arguments": {"store_path": str(tmp_path / "made-up")}})
    finally:
        proc.stdin.close()
        err = proc.stderr.read()
        proc.wait(timeout=30)
    assert "read-only mode" in err
    assert tree(tmp_path) == before


def test_store_override_is_opened_read_only(tmp_path, store, docs):
    other = tmp_path / "other"
    LocusEngine(store_path=other).index(docs)
    engine = LocusEngine(store_path=store, read_only=True)
    before = tree(tmp_path)
    call = {"query": "Auth team", "store_path": str(other), "track": True}
    assert server._call_tool("locus_retrieve", call, engine, "full")["results"]
    assert server._engines[str(other)].read_only
    out = server._call_tool("locus_retrieve", {**call, "store_path": str(tmp_path / "nope")}, engine, "full")
    assert "read-only mode does not create one" in out["error"]
    assert tree(tmp_path) == before


def test_restarting_in_the_same_process_does_not_keep_the_writable_engine(store):
    assert not server._get_engine(str(store)).read_only
    assert server._get_engine(str(store), read_only=True).read_only
    assert not server._get_engine(str(store)).read_only


def test_empty_store_hint_does_not_name_a_refused_tool(tmp_path):
    LocusEngine(store_path=tmp_path / "empty")
    engine = LocusEngine(store_path=tmp_path / "empty", read_only=True)
    hint = server._call_tool("locus_retrieve", {"query": "x"}, engine)["hint"]
    assert "read-only" in hint and "locus_index" not in hint


def test_http(store, tmp_path):
    engine = LocusEngine(store_path=store, read_only=True)
    before = tree(tmp_path)
    srv = make_server(engine, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def post(method, params=None):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}).encode()
        req = urllib.request.Request(base + "/rpc", body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)["result"]

    try:
        with urllib.request.urlopen(base + "/tools", timeout=10) as r:
            assert {t["name"] for t in json.load(r)["tools"]} == {n for n in CORE_TOOLS if read_only_tool(n)}
        assert {t["name"] for t in post("tools/list")["tools"]} == {n for n in CORE_TOOLS if read_only_tool(n)}
        assert post("tools/call", {"name": "locus_forget", "arguments": {"doc_path": "auth.md"}})["isError"]
        assert post("tools/call", {"name": "locus_index",
                                   "arguments": {"content": "x " * 20, "virtual_path": "a.md"}})["isError"]
        hits = post("tools/call", {"name": "locus_retrieve", "arguments": {"query": "Auth team", "track": True}})
        assert json.loads(hits["content"][0]["text"])["results"]
    finally:
        srv.shutdown()
        srv.server_close()
    assert tree(tmp_path) == before


def test_env_refuses_a_writable_engine_over_http(store, monkeypatch):
    monkeypatch.setenv(READ_ONLY_ENV, "1")
    with pytest.raises(ValueError, match="opened writable"):
        make_server(LocusEngine(store_path=store), port=0)


def test_switch_values():
    assert resolve_read_only(True, {}) and resolve_read_only(False, {READ_ONLY_ENV: " Yes "})
    assert not resolve_read_only(False, {}) and not resolve_read_only(False, {READ_ONLY_ENV: "0"})
    assert resolve_read_only(True, {READ_ONLY_ENV: "0"})
    with pytest.raises(ValueError, match="use 1 or 0"):  # a typo must not start a writable server
        resolve_read_only(False, {READ_ONLY_ENV: "ture"})


@pytest.mark.parametrize("cmd", [["mcp"], ["serve", "--port", "0"]])
def test_missing_store_is_a_clear_startup_error(tmp_path, cmd):
    out = subprocess.run([sys.executable, "-m", "locus", "--store", str(tmp_path / "none"), *cmd, "--read-only"],
                         capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert out.returncode == 2 and "read-only mode does not create one" in out.stderr
    assert "Traceback" not in out.stderr and not (tmp_path / "none").exists()


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

def test_engine_refuses_every_write(store, docs):
    e = LocusEngine(store_path=store, read_only=True)
    cid = e.retrieve("Auth team", limit=1)[0].chunk_id
    before = tree(store)
    for write in (
        lambda: e.index(docs), lambda: e.index_text("x " * 20, "a.md"), lambda: e.forget("auth.md"),
        lambda: e.sync(docs), lambda: e.reindex(), lambda: e.add_fact("a", "b", "c"),
        lambda: e.add_alias("a", "b"), lambda: e.annotate(cid, "x"), lambda: e.mark_relevant(cid, "q"),
        lambda: e.mark_irrelevant(cid, "q"), lambda: e.wrap_up(), lambda: e.set_index_options(toc=True),
        lambda: e.retrieve("Auth", track=True), lambda: list(e.stream_retrieve("Auth", track=True)),
        lambda: e.multi_retrieve(["Auth"], track=True),
    ):
        with pytest.raises(ReadOnlyStoreError):
            write()
    # Below the engine, SQLite itself refuses.
    for write in (lambda: e.kg.add_triple("a", "b", "c"), lambda: e.corpus.remove_file("auth.md"),
                  lambda: e.bulletin.forget_doc("auth.md"), lambda: e.resolver.add_alias("a", "b"),
                  lambda: e.annotations.remove(cid, "reviewed"), lambda: e.feedback.clear(cid)):
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            write()
    assert tree(store) == before


def test_same_results_as_a_writable_engine(store):
    rw, ro = LocusEngine(store_path=store), LocusEngine(store_path=store, read_only=True)
    for kw in ({}, {"mode": "hybrid"}, {"expansion": "rm3"}, {"parent": "doc"}, {"filters": {"tags": ["auth"]}}):
        a, b = rw.retrieve("Alice Auth team", **kw), ro.retrieve("Alice Auth team", **kw)
        assert a == b and [h.citation for h in a] == [h.citation for h in b]


def test_sees_a_store_updated_by_another_process(store, docs):
    ro = LocusEngine(store_path=store, read_only=True)
    old = ro.retrieve("deploys", limit=1)[0]
    assert "Bob" in old.content
    (docs / "ops.md").write_text("# Ops\n\nCarol runs deploys now, never on Fridays.\n")
    LocusEngine(store_path=store).index(docs)
    new = ro.retrieve("deploys", limit=1)[0]
    assert "Carol" in new.content
    assert new.citation["content_sha256"] == hashlib.sha256((docs / "ops.md").read_bytes()).hexdigest()
    assert new.citation["content_sha256"] != old.citation["content_sha256"]


def test_settings_come_from_the_store_not_the_environment(tmp_path, docs, monkeypatch):
    LocusEngine(store_path=tmp_path / "s", analyzer="plain", chunking={"chunk_words": 50, "overlap_words": 5},
                index_backend="legacy").index(docs)
    before = tree(tmp_path / "s")
    monkeypatch.setenv("LOCUS_ANALYZER", "porter")
    monkeypatch.setenv("LOCUS_CHUNKING", '{"chunk_words": 200}')
    monkeypatch.setenv("LOCUS_INDEX_BACKEND", "fts5")
    e = LocusEngine(store_path=tmp_path / "s", read_only=True)
    assert (e.corpus.analyzer, e.corpus.backend, e.corpus.chunking["chunk_words"]) == ("plain", "legacy", 50)
    assert e.retrieve("deploys")
    assert tree(tmp_path / "s") == before


def test_toc_retrieval_works_read_only(tmp_path, docs):
    LocusEngine(store_path=tmp_path / "t", toc=True).index(docs)
    before = tree(tmp_path / "t")
    e = LocusEngine(store_path=tmp_path / "t", read_only=True, toc=True)
    assert e.retrieve("Ops deploys")
    assert tree(tmp_path / "t") == before


def test_older_stores(store):
    """No annotations file yet: nothing recorded. No index metadata: refused with the way out."""
    gc.collect()  # Windows cannot delete a database that a connection still has open
    (store / "annotations.sqlite3").unlink()
    e = LocusEngine(store_path=store, read_only=True)
    assert e.status()["annotations"]["total_annotations"] == 0
    assert not (store / "annotations.sqlite3").exists()
    conn = sqlite3.connect(store / "corpus" / "corpus.sqlite3")
    with conn:
        conn.execute("DELETE FROM meta")
    conn.close()
    with pytest.raises(ReadOnlyStoreError, match="needs an upgrade"):
        LocusEngine(store_path=store, read_only=True)


@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0,
                    reason="needs file permissions that bind this user")
def test_works_on_a_read_only_mount(store):
    paths = [store, *store.rglob("*")]
    for p in paths:
        p.chmod(0o555 if p.is_dir() else 0o444)
    try:
        assert LocusEngine(store_path=store, read_only=True).retrieve("Auth team")
    finally:
        for p in paths:
            p.chmod(0o755 if p.is_dir() else 0o644)


def test_a_running_cluster_follows_its_registry(tmp_path, store, docs):
    """Nodes are registered, built and removed from outside, so a server that never re-reads is wrong for good."""
    registry = tmp_path / "cluster.json"
    late = tmp_path / "late"
    registry.write_text(json.dumps({"nodes": {"one": str(store), "late": str(late)}}))
    call = {"cluster_path": "cluster.json"}

    def nodes():
        return server._call_tool("locus_list_nodes", call, profile="full", read_only=True)

    first = nodes()
    assert [n["name"] for n in first["nodes"]] == ["one"]
    assert list(first["unavailable"]) == ["late"] and not late.exists()
    held = server._clusters["cluster.json"]._nodes["one"]
    found = server._call_tool("locus_cluster_retrieve", {**call, "query": "Auth team"}, profile="full", read_only=True)
    assert found["results"] and list(found["unavailable"]) == ["late"]

    LocusEngine(store_path=late).index(docs)
    second = nodes()
    assert [n["name"] for n in second["nodes"]] == ["one", "late"] and "unavailable" not in second
    assert server._clusters["cluster.json"]._nodes["one"] is held  # not opened again for nothing
    LocusCluster(registry).remove_node("one")
    assert [n["name"] for n in nodes()["nodes"]] == ["late"]


def test_a_search_overtaken_by_an_update_is_not_cached(store, docs, monkeypatch):
    engine = LocusEngine(store_path=store, read_only=True)
    citations = engine.corpus.citations

    def overtaken(hits):
        out = citations(hits)
        monkeypatch.setattr(engine.corpus, "citations", citations)
        (docs / "auth.md").write_text("# Auth\n\nZoe leads the Auth team now.\n")
        LocusEngine(store_path=store).index(docs)
        assert engine.refresh()  # as another request to the same server would
        return out

    monkeypatch.setattr(engine.corpus, "citations", overtaken)
    assert "Alice" in engine.retrieve("Auth team", limit=1)[0].content
    assert "Zoe" in engine.retrieve("Auth team", limit=1)[0].content


def test_chunking_variable_is_not_read(store, monkeypatch):
    monkeypatch.setenv("LOCUS_CHUNKING", "nonsense")
    assert LocusEngine(store_path=store, read_only=True).retrieve("Auth team")


def test_a_writer_outside_the_profile_is_refused_as_read_only(store):
    engine = LocusEngine(store_path=store, read_only=True)
    assert server._call_tool("locus_add_fact", {}, engine, "core")["read_only"] is True
    assert "--profile full" in server._call_tool("locus_kg_stats", {}, engine, "core")["error"]
