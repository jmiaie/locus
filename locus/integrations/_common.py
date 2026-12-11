"""Framework-free helpers shared by the adapters.  Imports no framework."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def missing_extra(framework: str, extra: str, exc: ImportError) -> ImportError:
    """The ImportError an adapter raises when its framework is not installed."""
    return ImportError(
        f"{framework} is not installed. Install the Locus adapter extra with: "
        f'pip install "locus-rag[{extra}]"'
        + (f" ({exc})" if str(exc) else "")
    )


def resolve_engine(engine: Any = None, store_path: str | Path | None = None):
    """Return *engine*, or open a :class:`locus.LocusEngine` on *store_path*.

    Exactly one of the two must be given.  Opening a store never indexes.
    """
    if engine is not None and store_path is not None:
        raise ValueError("pass either engine or store_path, not both")
    if engine is not None:
        return engine
    if store_path is None:
        raise ValueError("pass an existing LocusEngine as engine, or a store_path")
    from ..core import LocusEngine

    return LocusEngine(store_path=store_path)


def search(
    engine: Any,
    query: str,
    limit: int = 5,
    explain: bool = True,
    retrieve_kwargs: dict | None = None,
) -> list[dict]:
    """Retrieve *query* and return one plain dict per result, best first.

    Keys: ``content``, ``doc_path``, ``chunk_id``, ``score``, ``provenance``,
    ``entities`` and, when *explain* is true, ``explanation`` (the narrative
    from :meth:`locus.LocusEngine.explain`).  The explanations for all results
    are computed in one :meth:`locus.LocusEngine.explain_many` batch.
    """
    chunks = engine.retrieve(query, limit=limit, **(retrieve_kwargs or {}))
    narratives: list[str | None] = [None] * len(chunks)
    if explain and chunks:
        explained = engine.explain_many([c.chunk_id for c in chunks], query=query)
        narratives = [e.get("narrative") if isinstance(e, dict) else None for e in explained]
    results = []
    for chunk, narrative in zip(chunks, narratives):
        item = {
            "content": chunk.content,
            "doc_path": chunk.doc_path,
            "chunk_id": chunk.chunk_id,
            "score": float(chunk.score),
            "provenance": chunk.provenance,
            "entities": list(chunk.entities),
        }
        if explain:
            item["explanation"] = narrative
        results.append(item)
    return results
