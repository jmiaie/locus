"""LlamaIndex adapter: :class:`LocusRetriever`, a ``BaseRetriever``.

Install with ``pip install "locus-rag[llamaindex]"``.

Usage::

    from locus import LocusEngine
    from locus.integrations.llamaindex import LocusRetriever

    engine = LocusEngine(store_path=".locus")
    retriever = LocusRetriever(engine=engine, limit=5)
    nodes = retriever.retrieve("how are JWT tokens validated?")
    nodes[0].node.metadata["doc_path"], nodes[0].score

Each result is a ``NodeWithScore`` whose ``TextNode`` has the chunk text, the
chunk id as ``id_``, and ``doc_path``, ``chunk_id``, ``score``,
``provenance``, ``entities`` and (with ``explain=True``, the default)
``explanation`` in ``metadata``.  Only ``doc_path`` and ``provenance`` are
shown to the LLM and the embedder; the rest is kept out of the prompt.  The
retriever never indexes.
"""

from __future__ import annotations

from typing import Any

from ._common import missing_extra, resolve_engine, search

try:
    from llama_index.core.retrievers import BaseRetriever
    from llama_index.core.schema import NodeWithScore, QueryBundle, TextNode
except ImportError as exc:  # pragma: no cover - exercised by test with a blocked import
    raise missing_extra("llama-index-core", "llamaindex", exc) from exc

__all__ = ["LocusRetriever"]

_HIDDEN_FROM_PROMPT = ["chunk_id", "score", "entities", "explanation"]


class LocusRetriever(BaseRetriever):
    """LlamaIndex retriever over a Locus store.

    Args:
        engine: an existing :class:`locus.LocusEngine`.
        store_path: open a ``LocusEngine`` on this store instead (never indexes).
        limit: number of results.
        explain: add Locus's plain-English ``explanation`` to each node.
        retrieve_kwargs: extra keyword arguments for ``LocusEngine.retrieve``.
        **kwargs: passed to ``llama_index`` ``BaseRetriever`` (for example
            ``callback_manager``).
    """

    def __init__(
        self,
        engine: Any = None,
        store_path: str | None = None,
        limit: int = 5,
        explain: bool = True,
        retrieve_kwargs: dict | None = None,
        **kwargs: Any,
    ) -> None:
        self.engine = resolve_engine(engine, store_path)
        self.limit = limit
        self.explain = explain
        self.retrieve_kwargs = dict(retrieve_kwargs or {})
        super().__init__(**kwargs)

    def _retrieve(self, query_bundle: QueryBundle) -> list[NodeWithScore]:
        nodes = []
        for item in search(
            self.engine, query_bundle.query_str, self.limit, self.explain, self.retrieve_kwargs
        ):
            content = item.pop("content")
            node = TextNode(
                text=content,
                id_=item["chunk_id"],
                metadata=item,
                excluded_llm_metadata_keys=[k for k in _HIDDEN_FROM_PROMPT if k in item],
                excluded_embed_metadata_keys=[k for k in _HIDDEN_FROM_PROMPT if k in item],
            )
            nodes.append(NodeWithScore(node=node, score=item["score"]))
        return nodes
