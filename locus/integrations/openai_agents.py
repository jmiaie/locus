"""OpenAI Agents SDK adapter: ready-made function tools over a Locus store.

Install with ``pip install "locus-rag[openai-agents]"``.

Usage::

    from agents import Agent
    from locus import LocusEngine
    from locus.integrations.openai_agents import locus_explain_tool, locus_search_tool

    engine = LocusEngine(store_path=".locus")
    agent = Agent(
        name="docs",
        instructions="Answer from the docs. Cite doc_path.",
        tools=[locus_search_tool(engine), locus_explain_tool(engine)],
    )

``locus_search`` returns a JSON list of passages with ``content``,
``doc_path``, ``chunk_id``, ``score``, ``provenance``, ``entities`` and (with
``explain=True``, the default) ``explanation``.  ``locus_explain`` returns the
explanation for one ``chunk_id``.  Neither tool indexes.
"""

from __future__ import annotations

import json
from typing import Any

from ._common import missing_extra, resolve_engine, search

try:
    from agents import FunctionTool, function_tool
except ImportError as exc:  # pragma: no cover - exercised by test with a blocked import
    raise missing_extra("openai-agents", "openai-agents", exc) from exc

__all__ = ["locus_search_tool", "locus_explain_tool"]


def locus_search_tool(
    engine: Any = None,
    *,
    store_path: str | None = None,
    limit: int = 5,
    explain: bool = True,
    retrieve_kwargs: dict | None = None,
    name: str = "locus_search",
) -> FunctionTool:
    """A function tool that searches a Locus store.

    The tool takes one argument, ``query``, and returns a JSON list of
    passages (best first).  *limit*, *explain* and *retrieve_kwargs* are fixed
    when the tool is built, so the model cannot change them.
    """
    engine = resolve_engine(engine, store_path)
    kwargs = dict(retrieve_kwargs or {})

    def locus_search(query: str) -> str:
        """Search the indexed documents. Returns a JSON list of passages with
        content, doc_path, score, provenance (why it matched) and explanation.

        Args:
            query: what to look for, in natural language or keywords.
        """
        return json.dumps(search(engine, query, limit, explain, kwargs), ensure_ascii=False)

    return function_tool(locus_search, name_override=name)


def locus_explain_tool(
    engine: Any = None,
    *,
    store_path: str | None = None,
    name: str = "locus_explain",
) -> FunctionTool:
    """A function tool that explains why one chunk matches a query.

    The tool takes ``chunk_id`` (from ``locus_search``) and ``query`` and
    returns the JSON from :meth:`locus.LocusEngine.explain`: the narrative,
    matched BM25 terms, entities and knowledge-graph context.
    """
    engine = resolve_engine(engine, store_path)

    def locus_explain(chunk_id: str, query: str) -> str:
        """Explain why a passage matches a query.

        Args:
            chunk_id: the chunk_id of a passage returned by locus_search.
            query: the query to explain the match against.
        """
        return json.dumps(engine.explain(chunk_id, query=query), ensure_ascii=False, default=str)

    return function_tool(locus_explain, name_override=name)
