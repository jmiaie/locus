"""
Retrieve-then-read loop.

Calls :meth:`LocusEngine.retrieve` (the same retrieval the other tools use),
reads the passages, and optionally issues another query. The step count is
bounded. With no LLM, the only refinement is identifier-like tokens found in
the passages and absent from the question (``ZX-9``, ``AB-41``): a second
search for that token is how a follow-up fact that does not share the
question's words can enter the list. The lists are fused with RRF, so the
original query is never discarded.

Pass ``llm=callable`` to replace the heuristic. The callable is
``llm(question, hits) -> str | None``; None (or ``DONE``) stops the loop.
Nothing here opens a network connection unless that callable does.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from ..hints import report_score
from .fusion import rrf_fuse

__all__ = ["ReadStep", "ReadResult", "retrieve_read", "heuristic_next", "MAX_STEPS"]

MAX_STEPS = 8
_IDENT = re.compile(r"\b[A-Z][A-Z0-9]{1,8}-\d{1,6}\b")


@dataclass
class ReadStep:
    step: int
    query: str
    chunk_ids: list[str]
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ReadResult:
    chunks: list = field(default_factory=list)
    steps: list[ReadStep] = field(default_factory=list)
    llm_used: bool = False

    def to_dict(self) -> dict:
        return {
            "llm_used": self.llm_used,
            "steps": [s.to_dict() for s in self.steps],
            "results": [
                {
                    "chunk_id": c.chunk_id,
                    "doc_path": c.doc_path,
                    "score": report_score(c.score),
                    "provenance": c.provenance,
                    "content": c.content,
                    "citation": c.citation,
                }
                for c in self.chunks
            ],
        }


def heuristic_next(question: str, hits, limit_tokens: int = 3) -> str | None:
    """Identifier tokens in the top passages that the question did not already use."""
    question_upper = question.upper()
    found: list[str] = []
    for hit in hits[:3]:
        for match in _IDENT.finditer(hit.content or ""):
            token = match.group(0)
            if token.upper() in question_upper or token in found:
                continue
            found.append(token)
            if len(found) >= limit_tokens:
                return " ".join(found)
    return " ".join(found) if found else None


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


def retrieve_read(engine, query: str, *, limit: int = 5, max_steps: int = 3, llm=None, **kwargs):
    """Run up to *max_steps* retrieve-then-read rounds and fuse them with RRF.

    Inner retrieves are read-only (``track=False``). Pass ``track=True`` to
    record the fused list once. *max_steps* is clamped to ``MAX_STEPS``.
    ``max_steps < 1`` raises ``ValueError``. Other keyword arguments are
    forwarded to ``engine.retrieve`` (mode, filters, toc, ...).
    """
    if max_steps < 1:
        raise ValueError("max_steps must be >= 1")
    max_steps = min(int(max_steps), MAX_STEPS)
    track = bool(kwargs.pop("track", False))
    kwargs.pop("use_cache", None)
    limit = max(0, int(limit))
    steps: list[ReadStep] = []
    lists: list[list] = []
    seen: set[str] = set()
    current = (query or "").strip()
    for i in range(max_steps):
        key = _norm(current)
        if not key or key in seen:
            break
        seen.add(key)
        hits = engine.retrieve(current, limit=limit, use_cache=True, track=False, **kwargs)
        nxt = None
        note = "max steps"
        if i + 1 < max_steps:
            if llm is not None:
                try:
                    raw = llm(query, hits)
                except Exception as exc:
                    note = f"llm error: {exc.__class__.__name__}"
                    raw = None
                if isinstance(raw, str) and raw.strip() and raw.strip().upper() != "DONE":
                    nxt = " ".join(raw.split())[:300]
                    note = f"llm: {nxt}"
                elif not note.startswith("llm error"):
                    note = "llm: done"
            else:
                nxt = heuristic_next(query, hits)
                note = f"next: {nxt}" if nxt else "stop"
            if nxt:
                if not engine.corpus.analyze(nxt) or _norm(nxt) in seen:
                    nxt = None
                    note = "stop"
        steps.append(ReadStep(step=i, query=current, chunk_ids=[h.chunk_id for h in hits], note=note))
        lists.append(hits)
        if not nxt:
            break
        current = nxt
    if not lists:
        fused: list = []
    elif len(lists) == 1:
        fused = list(lists[0][:limit])
    else:
        fused = rrf_fuse(lists, limit=limit)
    if track and fused:
        engine._track(fused, label="read")
    return ReadResult(chunks=fused, steps=steps, llm_used=llm is not None)
