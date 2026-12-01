"""
Index-time context prefixes for contextual BM25.

Off unless a store is built with ``contextual=True``. The prefix is
extractive and deterministic: document title, heading path and an ISO
date from frontmatter. It is prepended to the text that is *indexed*;
the stored chunk text returned to callers stays the original passage.

An optional hook may append a sentence of its own (for example from an
LLM). The hook is never called unless the caller passes one, and a
failure falls back to the extractive prefix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "ChunkContext", "extractive_context", "clean_context", "document_title",
    "iso_date", "llm_context_hook",
]

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_CONTEXT_LIMIT = 600


@dataclass(frozen=True)
class ChunkContext:
    """What the extractive prefix (and an optional hook) can see."""

    doc_path: str
    title: str
    heading_path: str
    date: str
    content: str


def iso_date(value) -> str:
    """Leading ``YYYY-MM-DD`` in *value*, or ``""``."""
    if not value:
        return ""
    m = _ISO_DATE.search(str(value))
    return m.group(0) if m else ""


def document_title(doc_path: str, frontmatter: dict | None) -> str:
    """Frontmatter ``title``, otherwise the file stem with separators as spaces."""
    raw = str((frontmatter or {}).get("title") or "").strip()
    if raw:
        return raw
    return Path(doc_path).stem.replace("_", " ").replace("-", " ").strip()


def clean_context(text: str, limit: int = 400) -> str:
    """One line, trimmed. Empty if *text* is empty."""
    line = " ".join(str(text).split())
    return line[:limit].strip()


def extractive_context(info: ChunkContext) -> str:
    """``Title > Heading > Path | YYYY-MM-DD``, omitting anything that is empty.

    The title is not repeated when the heading path already starts with it.
    """
    title = (info.title or "").strip()
    path = (info.heading_path or "").strip()
    date = (info.date or "").strip()
    if title and path:
        loc = path if path.lower().startswith(title.lower()) else f"{title} > {path}"
    else:
        loc = title or path
    if date:
        loc = f"{loc} | {date}" if loc else date
    return clean_context(loc, _CONTEXT_LIMIT)


def llm_context_hook(client, max_chars: int = 400):
    """A ``context_hook`` that asks *client* for one situating sentence.

    *client* is anything with ``chat(messages, max_tokens=...) -> str``
    (``locus.llm.OpenAICompatibleClient``). The sentence is appended to the
    extractive prefix by the indexer; this function only produces the
    sentence. It is not used unless you pass the hook in.
    """

    def hook(info: ChunkContext) -> str:
        where = extractive_context(info) or info.doc_path
        excerpt = (info.content or "")[:1500]
        system = (
            "Write one short sentence that situates this excerpt in its document "
            "for a lexical search index. Use only the location line and the excerpt. "
            "Keep names, codes and numbers. Reply with the sentence only."
        )
        user = f"Location: {where}\n\nExcerpt:\n{excerpt}"
        return clean_context(
            client.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                max_tokens=80,
            ),
            max_chars,
        )

    return hook
