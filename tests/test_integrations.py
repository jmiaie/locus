"""Framework adapters in locus.integrations.

Each adapter test skips when its framework is not installed (the CI job
installs only ``.[dev]``).  The import-isolation and missing-extra tests run
everywhere.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
import subprocess
import sys

import pytest

from locus import LocusEngine

QUERY = "how are JWT tokens validated?"
FRAMEWORK_MODULES = ("langchain_core", "llama_index", "agents", "openai")


@pytest.fixture()
def engine(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "auth.md").write_text("# Auth\n\nJWT tokens are validated on every request by the gateway.\n")
    (notes / "billing.md").write_text("# Billing\n\nInvoices are sent on the first of the month.\n")
    (notes / "deploy.md").write_text("# Deploy\n\nProduction deploys require a green CI run.\n")
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(notes)
    return eng


def _assert_auth_metadata(meta: dict, explain: bool = True) -> None:
    assert meta["doc_path"] == "auth.md"
    assert meta["provenance"] == "bm25"
    assert isinstance(meta["chunk_id"], str) and meta["chunk_id"]
    assert meta["score"] > 0
    if explain:
        assert "auth.md" in meta["explanation"]
        assert "jwt" in meta["explanation"].lower()
    else:
        assert "explanation" not in meta


# ---------------------------------------------------------------------------
# Zero-dependency core
# ---------------------------------------------------------------------------

def test_importing_locus_does_not_import_frameworks():
    code = (
        "import sys, locus, locus.integrations\n"
        f"bad = [m for m in {FRAMEWORK_MODULES!r} if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_core_dependencies_stay_empty():
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        pytest.skip("tomllib needs Python 3.11+")
    from pathlib import Path

    data = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    project = data["project"]
    assert project["dependencies"] == []
    extras = project["optional-dependencies"]
    assert extras["langchain"][0].startswith("langchain-core")
    assert extras["llamaindex"][0].startswith("llama-index-core")
    assert extras["openai-agents"][0].startswith("openai-agents")


@pytest.mark.parametrize(
    "module, blocked, extra",
    [
        ("locus.integrations.langchain", "langchain_core", "langchain"),
        ("locus.integrations.llamaindex", "llama_index", "llamaindex"),
        ("locus.integrations.openai_agents", "agents", "openai-agents"),
    ],
)
def test_missing_framework_names_the_extra(monkeypatch, module, blocked, extra):
    for name in list(sys.modules):
        if name == blocked or name.startswith(blocked + ".") or name == module:
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, blocked, None)  # makes "import <blocked>" fail
    with pytest.raises(ImportError) as info:
        importlib.import_module(module)
    assert f'pip install "locus-rag[{extra}]"' in str(info.value)


def test_engine_or_store_path_required():
    from locus.integrations._common import resolve_engine

    with pytest.raises(ValueError):
        resolve_engine()
    with pytest.raises(ValueError):
        resolve_engine(engine=object(), store_path="x")


# ---------------------------------------------------------------------------
# LangChain
# ---------------------------------------------------------------------------

def test_langchain_retriever(engine):
    pytest.importorskip("langchain_core")
    from langchain_core.documents import Document
    from langchain_core.retrievers import BaseRetriever

    from locus.integrations.langchain import LocusRetriever

    retriever = LocusRetriever(engine=engine, limit=3)
    assert isinstance(retriever, BaseRetriever)
    docs = retriever.invoke(QUERY)
    assert docs and all(isinstance(d, Document) for d in docs)
    assert "JWT tokens are validated" in docs[0].page_content
    _assert_auth_metadata(docs[0].metadata)

    adocs = asyncio.run(retriever.ainvoke(QUERY))
    assert [d.metadata["chunk_id"] for d in adocs] == [d.metadata["chunk_id"] for d in docs]


def test_langchain_retriever_from_store_path_and_no_explain(engine):
    pytest.importorskip("langchain_core")
    from locus.integrations.langchain import LocusRetriever

    retriever = LocusRetriever(store_path=str(engine.store_path), explain=False)
    docs = retriever.invoke(QUERY)
    _assert_auth_metadata(docs[0].metadata, explain=False)


# ---------------------------------------------------------------------------
# LlamaIndex
# ---------------------------------------------------------------------------

def test_llamaindex_retriever(engine):
    pytest.importorskip("llama_index.core")
    from llama_index.core.retrievers import BaseRetriever
    from llama_index.core.schema import MetadataMode, NodeWithScore

    from locus.integrations.llamaindex import LocusRetriever

    retriever = LocusRetriever(engine=engine, limit=3)
    assert isinstance(retriever, BaseRetriever)
    nodes = retriever.retrieve(QUERY)
    assert nodes and all(isinstance(n, NodeWithScore) for n in nodes)
    top = nodes[0]
    assert top.score == top.node.metadata["score"]
    assert top.node.node_id == top.node.metadata["chunk_id"]
    _assert_auth_metadata(top.node.metadata)
    llm_text = top.node.get_content(metadata_mode=MetadataMode.LLM)
    assert "doc_path: auth.md" in llm_text and "explanation" not in llm_text

    anodes = asyncio.run(retriever.aretrieve(QUERY))
    assert [n.node.node_id for n in anodes] == [n.node.node_id for n in nodes]


# ---------------------------------------------------------------------------
# OpenAI Agents SDK
# ---------------------------------------------------------------------------

def _invoke(tool, args: dict) -> str:
    from agents.tool_context import ToolContext

    raw = json.dumps(args)
    # ToolContext gained tool_name / tool_arguments after openai-agents 0.1.
    wanted = {"tool_name": tool.name, "tool_call_id": "test", "tool_arguments": raw}
    params = inspect.signature(ToolContext).parameters
    ctx = ToolContext(context=None, **{k: v for k, v in wanted.items() if k in params})
    return asyncio.run(tool.on_invoke_tool(ctx, raw))


def test_openai_agents_search_and_explain_tools(engine):
    pytest.importorskip("agents")
    from agents import FunctionTool

    from locus.integrations.openai_agents import locus_explain_tool, locus_search_tool

    search = locus_search_tool(engine, limit=3)
    assert isinstance(search, FunctionTool)
    assert search.name == "locus_search"
    assert search.params_json_schema["required"] == ["query"]
    passages = json.loads(_invoke(search, {"query": QUERY}))
    assert "JWT tokens are validated" in passages[0]["content"]
    _assert_auth_metadata(passages[0])

    explain = locus_explain_tool(engine)
    assert explain.name == "locus_explain"
    explained = json.loads(_invoke(explain, {"chunk_id": passages[0]["chunk_id"], "query": "JWT"}))
    assert explained["doc_path"] == "auth.md"
    assert "jwt" in explained["bm25_matched_terms"]
