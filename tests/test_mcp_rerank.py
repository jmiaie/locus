"""Opt-in dense re-rank for the MCP and HTTP servers (locus.mcp.rerank).

No test downloads a model: the fake fastembed from test_dense_lite stands in,
and the stdio test checks that turning re-rank on downloads nothing by itself.
"""
import json
import os
import subprocess
import sys

import pytest

from locus.core import LocusEngine
from locus.dense import DenseReranker
from locus.dense_lite import LiteDenseReranker
from locus.mcp import rerank as rr
from locus.mcp import server
from locus.mcp.server import _call_tool

from .test_dense_lite import fake_fastembed, store  # noqa: F401  (fixtures)

Q = "can you suggest a hotel for my miami trip?"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(rr.RERANK_ENV, raising=False)
    monkeypatch.setattr(rr, "_mode", "off")
    monkeypatch.setattr(server, "_engines", {})
    yield


# ---------------------------------------------------------------------------
# Mode resolution
# ---------------------------------------------------------------------------


def test_off_by_default():
    assert rr.resolve_rerank(None) == "off"
    assert rr.make_reranker("off") is None
    assert rr.describe("off") == {"mode": "off"}
    assert rr.startup_hint("off") is None


def test_env_turns_it_on_and_the_flag_wins(monkeypatch):
    monkeypatch.setenv(rr.RERANK_ENV, "dense")
    assert rr.resolve_rerank(None) == "dense"
    assert rr.resolve_rerank("off") == "off"
    monkeypatch.setenv(rr.RERANK_ENV, " Dense ")
    assert rr.resolve_rerank(None) == "dense"


def test_unknown_mode_is_refused(monkeypatch):
    with pytest.raises(ValueError, match="off, dense"):
        rr.resolve_rerank("cross")
    monkeypatch.setenv(rr.RERANK_ENV, "yes")
    with pytest.raises(ValueError, match=rr.RERANK_ENV):
        rr.resolve_rerank(None)


def test_dense_without_the_extra_fails_with_the_install_command(monkeypatch):
    monkeypatch.setattr(rr, "_installed", lambda m: False)
    with pytest.raises(RuntimeError, match=r"locus-rag\[dense-lite\]"):
        rr.set_mode("dense")
    assert rr.get_mode() == "off"  # unchanged


def test_dense_prefers_fastembed_then_sentence_transformers(monkeypatch):
    monkeypatch.setattr(rr, "_installed", lambda m: m == "fastembed")
    assert isinstance(rr.make_reranker("dense"), LiteDenseReranker)
    monkeypatch.setattr(rr, "_installed", lambda m: m == "sentence_transformers")
    made = rr.make_reranker("dense")
    assert type(made) is DenseReranker
    assert rr.describe("dense") == {
        "mode": "dense",
        "backend": "sentence-transformers",
        "model": "sentence-transformers/all-MiniLM-L6-v2",
    }


# ---------------------------------------------------------------------------
# The server's engines
# ---------------------------------------------------------------------------


def test_off_engines_have_no_reranker(store):  # noqa: F811
    eng = server._get_engine(str(store))
    assert eng.reranker is None
    assert _call_tool("locus_status", {}, eng)["rerank"] == {"mode": "off"}


def test_dense_engines_rerank_every_search(fake_fastembed, store):  # noqa: F811
    rr.set_mode("dense")
    eng = server._get_engine(str(store))
    assert isinstance(eng.reranker, LiteDenseReranker)
    # a store passed per call gets its own engine, also re-ranked
    assert server._get_engine(str(store) + "-other").reranker is not eng.reranker

    from .test_dense_lite import _FakeTextEmbedding

    assert _FakeTextEmbedding.loads == 0  # nothing loads before the first search
    out = _call_tool("locus_retrieve", {"query": Q, "limit": 10}, eng)
    assert _FakeTextEmbedding.loads == 1  # the search ran through the dense re-rank
    got = [r["doc_path"] for r in out["results"]]
    want = LocusEngine(store_path=store, reranker=LiteDenseReranker()).retrieve(
        Q, limit=10, use_cache=False
    )
    assert got == [c.doc_path for c in want]

    status = _call_tool("locus_status", {}, eng)
    assert status["rerank"] == {
        "mode": "dense",
        "backend": "fastembed",
        "model": "sentence-transformers/all-MiniLM-L6-v2",
    }


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _stdio(tmp_path, args, env_extra=None):
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "locus_status", "arguments": {}}},
    ]
    env = {k: v for k, v in os.environ.items() if k != rr.RERANK_ENV}
    env["FASTEMBED_CACHE_PATH"] = str(tmp_path / "models")
    env["HF_HUB_OFFLINE"] = "1"
    env.update(env_extra or {})
    proc = subprocess.run(
        [sys.executable, "-m", "locus.mcp.server", "--store", str(tmp_path / ".locus"), *args],
        input="".join(json.dumps(r) + "\n" for r in reqs),
        capture_output=True, text=True, timeout=60, cwd=tmp_path, env=env, check=False,
    )
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return proc, responses


def _status(responses):
    return json.loads(responses[-1]["result"]["content"][0]["text"])


def test_stdio_default_is_off(tmp_path):
    proc, responses = _stdio(tmp_path, [])
    assert proc.returncode == 0
    assert _status(responses)["rerank"] == {"mode": "off"}
    assert "dense re-rank" not in proc.stderr


@pytest.mark.skipif(
    not rr._installed("fastembed"), reason="needs the dense-lite extra installed"
)
@pytest.mark.parametrize("how", ["flag", "env"])
def test_stdio_dense_on_downloads_nothing_until_a_search(tmp_path, how):
    args, env = (["--rerank", "dense"], None) if how == "flag" else ([], {rr.RERANK_ENV: "dense"})
    proc, responses = _stdio(tmp_path, args, env)
    assert proc.returncode == 0, proc.stderr
    assert _status(responses)["rerank"]["mode"] == "dense"
    assert "dense re-rank on" in proc.stderr
    models = tmp_path / "models"
    assert not models.exists() or not any(models.iterdir())


def test_stdio_unknown_mode_exits_2(tmp_path):
    proc, _ = _stdio(tmp_path, ["--rerank", "bogus"])
    assert proc.returncode == 2


def test_stdio_dense_without_the_extra_exits_2_with_the_install_command(tmp_path):
    # hide both packages from the child process
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "sitecustomize.py").write_text(
        "import importlib.abc, sys\n"
        "class _Hide(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name.split('.')[0] in ('fastembed', 'sentence_transformers'):\n"
        "            raise ModuleNotFoundError(name)\n"
        "        return None\n"
        "sys.meta_path.insert(0, _Hide())\n"
    )
    pp = os.pathsep.join([str(shim), os.environ.get("PYTHONPATH", "")])
    proc, _ = _stdio(tmp_path, ["--rerank", "dense"], {"PYTHONPATH": pp})
    assert proc.returncode == 2
    assert "locus-rag[dense-lite]" in proc.stderr


def test_locus_mcp_and_serve_accept_rerank():
    from locus.__main__ import main as locus_main  # noqa: F401
    help_mcp = subprocess.run(
        [sys.executable, "-m", "locus", "mcp", "--help"], capture_output=True, text=True, timeout=60, check=False
    ).stdout
    help_serve = subprocess.run(
        [sys.executable, "-m", "locus", "serve", "--help"], capture_output=True, text=True, timeout=60, check=False
    ).stdout
    assert "--rerank" in help_mcp and "--rerank" in help_serve


# ---------------------------------------------------------------------------
# Copilot's review, 2026-12-13
# ---------------------------------------------------------------------------


def test_status_reports_the_engines_own_reranker(store):  # noqa: F811
    """An engine built by other code (make_server(LocusEngine(reranker=...))) is
    reported as it is, whatever the server-wide setting."""
    from .test_dense import bow

    assert rr.get_mode() == "off"
    eng = LocusEngine(store_path=store, reranker=DenseReranker(encoder=bow))
    assert _call_tool("locus_status", {}, eng)["rerank"] == {
        "mode": "dense",
        "backend": "custom encoder",
        "model": "sentence-transformers/all-MiniLM-L6-v2",
    }

    class Other:
        model = "my-cross-encoder"

        def rerank(self, query, chunks):  # pragma: no cover - not called
            return chunks

    eng = LocusEngine(store_path=store, reranker=Other())
    assert _call_tool("locus_status", {}, eng)["rerank"] == {
        "mode": "custom",
        "reranker": "Other",
        "model": "my-cross-encoder",
    }


def test_cluster_nodes_are_reranked_too(fake_fastembed, store, tmp_path, monkeypatch):  # noqa: F811
    from .test_dense_lite import _FakeTextEmbedding

    monkeypatch.setattr(server, "_clusters", {})
    rr.set_mode("dense")
    reg = str(tmp_path / "cluster.json")
    out = _call_tool(
        "locus_add_node",
        {"name": "notes", "store_path": str(store), "cluster_path": reg},
        None,
        profile="full",
    )
    assert out.get("added") == "notes", out
    node = server._clusters[reg]._nodes["notes"]
    assert isinstance(node.reranker, LiteDenseReranker)

    res = _call_tool(
        "locus_cluster_retrieve", {"query": Q, "cluster_path": reg, "limit": 5}, None,
        profile="full",
    )
    assert "error" not in res, res
    assert _FakeTextEmbedding.loads == 1  # the node's search went through the re-rank

    # a registry read back from disk gets re-ranked nodes as well
    server._clusters.clear()
    server._get_cluster(reg)
    assert isinstance(server._clusters[reg]._nodes["notes"].reranker, LiteDenseReranker)

    rr.set_mode("off")
    server._clusters.clear()
    server._get_cluster(reg)
    assert server._clusters[reg]._nodes["notes"].reranker is None


def test_a_server_started_again_in_process_uses_the_new_mode(fake_fastembed, store, tmp_path, monkeypatch):  # noqa: F811
    """Copilot's review, 2026-12-13: main() run twice in one process kept the
    first run's cached engines and clusters, so the second --rerank was ignored."""
    import io

    monkeypatch.setattr(server, "_clusters", {})
    monkeypatch.setattr(server, "_engine_modes", {}, raising=False)
    monkeypatch.setattr(server, "_cluster_modes", {}, raising=False)
    reg = str(tmp_path / "cluster.json")
    _call_tool("locus_add_node", {"name": "n", "store_path": str(store), "cluster_path": reg},
               None, profile="full")

    def run(mode):
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))  # the server exits at once
        server.main(store_path=str(store), rerank=mode)
        return server._get_engine(str(store)), server._get_cluster(reg)._nodes["n"]

    eng, node = run("dense")
    assert isinstance(eng.reranker, LiteDenseReranker)
    assert isinstance(node.reranker, LiteDenseReranker)
    eng, node = run("off")
    assert eng.reranker is None and node.reranker is None
    eng, node = run("dense")
    assert isinstance(eng.reranker, LiteDenseReranker)
    assert isinstance(node.reranker, LiteDenseReranker)
