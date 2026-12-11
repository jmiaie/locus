"""LangChain adapter: :class:`LocusRetriever`, a ``BaseRetriever``.

Install with ``pip install "locus-rag[langchain]"``.

Usage::

    from locus import LocusEngine
    from locus.integrations.langchain import LocusRetriever

    engine = LocusEngine(store_path=".locus")
    retriever = LocusRetriever(engine=engine, limit=5)
    docs = retriever.invoke("how are JWT tokens validated?")
    docs[0].metadata["doc_path"], docs[0].metadata["provenance"]

Each ``Document`` has the chunk text as ``page_content`` and ``doc_path``,
``chunk_id``, ``score``, ``provenance``, ``entities`` and (with
``explain=True``, the default) ``explanation`` in ``metadata``.  The retriever
never indexes; index first with ``engine.index(...)`` or ``locus index``.
"""

from __future__ import annotations

from typing import Any

from ._common import missing_extra, resolve_engine, search

try:
    from langchain_core.callbacks import CallbackManagerForRetrieverRun
    from langchain_core.documents import Document
    from langchain_core.retrievers import BaseRetriever
    from pydantic import ConfigDict, Field, model_validator
except ImportError as exc:  # pragma: no cover - exercised by test with a blocked import
    raise missing_extra("langchain-core", "langchain", exc) from exc

__all__ = ["LocusRetriever"]


class LocusRetriever(BaseRetriever):
    """LangChain retriever over a Locus store.

    Args:
        engine: an existing :class:`locus.LocusEngine`.
        store_path: open a ``LocusEngine`` on this store instead (never indexes).
        limit: number of results.
        explain: add Locus's plain-English ``explanation`` to each result.
        retrieve_kwargs: extra keyword arguments for ``LocusEngine.retrieve``
            (for example ``{"filters": {"tags": ["auth"]}}``).
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    engine: Any = None
    store_path: str | None = None
    limit: int = 5
    explain: bool = True
    retrieve_kwargs: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def _open_engine(self) -> "LocusRetriever":
        self.engine = resolve_engine(self.engine, self.store_path)
        return self

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        documents = []
        for item in search(self.engine, query, self.limit, self.explain, self.retrieve_kwargs):
            content = item.pop("content")
            documents.append(Document(page_content=content, metadata=item))
        return documents
