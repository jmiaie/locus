"""
Document chunker — section-aware (default) or overlap word-count fallback.

Section-aware mode (default):
  - Splits at markdown heading boundaries (# / ## / ###)
  - Each heading + content becomes one chunk, with the heading prepended
  - Sections that exceed chunk_words are further split by word count
  - Falls back to word-count mode for documents with no headings

Word-count mode:
  - Rolling window of chunk_words with overlap_words overlap
  - Same behaviour as v0.1.0
"""

import hashlib
import re
import logging
from typing import Iterable
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

CHUNK_WORDS = 400
OVERLAP_WORDS = 50


@dataclass
class Chunk:
    id: str
    doc_path: str
    content: str
    start_word: int
    metadata: dict = field(default_factory=dict)


def _extract_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    fm_block = text[3:end].strip()
    body = text[end + 4:].strip()
    meta: dict = {}
    for line in fm_block.splitlines():
        if ":" in line:
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
    return meta, body


def _extract_links(text: str) -> list[str]:
    links = re.findall(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]", text)
    links += re.findall(r"\[(?:[^\]]+)\]\(([^)#)]+)\)", text)
    return [lnk.strip() for lnk in links if lnk.strip()]


# Capitalised function words ("The", "This", "When" at the start of a
# sentence) are not entities.  They were listed as entities of nearly every
# chunk and took slots in the 20-entity cap (2026-12-11 smoke test: "The").
# Same words as the "+english" analyzer's stop list in corpus.py; kept here
# as a literal so this module stays import-free of corpus.
_ENTITY_STOPWORDS = frozenset("""
a an the and or but in on at to for of with by from is are was were be been
being have has had do does did will would could should may might this that
these those it its as not no so if then than more i me my myself we our ours
ourselves you your yours yourself yourselves he him his himself she her hers
herself they them their theirs themselves what which who whom am about against
between into through during before after above below up down out off over
under again further once here there when where why how all any both each few
most other some such nor only own same too very can just now also onto upon via
""".split())


# Title-Case words that are usually section headers, not names.  Like words
# that appear only in a heading, they count as entities only when the text
# wiki-links them or uses them in its prose (once mid-sentence, or twice).
# Before this, a note headed "# Production" / "## Benchmarks" listed
# Production and Benchmarks as entities (2026-12-13 audit), and sentence-start
# words like "Eviction" or "Snapshots" did the same (2026-12-11 smoke test).
_SECTION_HEADER_WORDS = frozenset("""
overview introduction intro summary background context motivation goals goal
conclusion conclusions notes note references reference appendix details
usage installation install setup configuration config requirements
prerequisites examples example features feature benchmarks benchmark results
production staging development testing tests deployment architecture design
implementation performance eviction caching security monitoring metrics
escalation escalations snapshots snapshot status changelog roadmap
troubleshooting limitations license contributing steps decision decisions
consequences agenda actions risks issues questions tasks todo glossary
""".split())

_ATX_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.*?)[ \t#]*$", re.MULTILINE)
_TITLE_WORD = re.compile(r"\b[A-Z][a-z]{2,}\b")


def _sentence_initial(text: str, start: int) -> bool:
    """True when the word at *start* opens a line, list item or sentence."""
    before = text[:start].rstrip(" \t").rstrip("*-+>•#").rstrip(" \t")
    return not before or before[-1] in ".!?:\n"


def _strip_prefix(text: str, prefix: str) -> str:
    """Remove *prefix* from the start of *text* once, ignoring whitespace differences.

    The chunker puts a chunk's title and heading (or its "A > B" heading
    path) in front of the body, joined by blank lines or, in word windows, by
    single spaces.  Only that exact prefix is removed, so body prose that
    happens to start with a heading word keeps it (Copilot review on #57).
    """
    tokens = prefix.split()
    if not tokens:
        return text
    m = re.match(r"\s*" + r"\s+".join(map(re.escape, tokens)) + r"(?=\s|$)", text)
    return text[m.end():] if m else text


def _extract_entities(
    text: str, headings: Iterable[str] = (), prefix: str = "", atx: bool = True,
) -> list[str]:
    """Quoted phrases and capitalised words that look like names.

    *headings* are the chunk's heading texts (its own and its ancestors');
    *prefix* is the heading text the chunker put in front of the body, which
    is removed once before counting prose.  With *atx* (direct calls on raw
    Markdown), ``#`` lines in *text* count as headings too; the chunker
    passes ``atx=False`` because its chunks hold no ``#`` lines, and word
    windows flatten newlines, so a ``#`` there does not end at a line break.
    A word that appears only in headings, or one of the common
    section-header words, is an entity only if it is wiki-linked
    (``[[...]]``) or used in the body prose: once mid-sentence or twice.
    """
    heads = [h.strip() for h in headings if h and h.strip()]
    body = text
    if atx:
        heads += [h for h in _ATX_HEADING.findall(text) if h.strip()]
        body = _ATX_HEADING.sub("", text)
    body = _strip_prefix(body, prefix)
    heading_words = {w for h in heads for w in _TITLE_WORD.findall(h)}
    linked = {w for lnk in re.findall(r"\[\[([^\]|]+)", text) for w in _TITLE_WORD.findall(lnk)}
    mid: dict[str, int] = {}
    total: dict[str, int] = {}
    for m in _TITLE_WORD.finditer(body):
        w = m.group(0)
        total[w] = total.get(w, 0) + 1
        if not _sentence_initial(body, m.start()):
            mid[w] = mid.get(w, 0) + 1

    def keep(w: str) -> bool:
        if w.lower() in _ENTITY_STOPWORDS:
            return False
        if w in heading_words or w.lower() in _SECTION_HEADER_WORDS:
            return w in linked or mid.get(w, 0) >= 1 or total.get(w, 0) >= 2
        return True

    entities = re.findall(r'"([^"]{3,40})"', body)
    entities += [w for w in _TITLE_WORD.findall(text) if keep(w)]
    return list(dict.fromkeys(entities))[:20]


def _span_text(text: str, chunk) -> str:
    """The chunk's span of *text* (line breaks intact), or its content if the span is unusable."""
    span = chunk.metadata.get("span") or ()
    if len(span) == 2 and 0 <= span[0] < span[1] <= len(text):
        return text[span[0]:span[1]]
    return chunk.content


def _split_sections(body: str) -> list[tuple[str, str]]:
    """Split body text into (heading, content) pairs at markdown headings."""
    return [(h, c) for h, c, _, _ in _split_sections_tree(body)]


def _split_sections_tree(body: str) -> list[tuple[str, str, list[str], int]]:
    """Like :func:`_split_sections`, plus each section's heading path and level.

    The path is the ancestor headings by level, then this heading. The level
    is 0 for the preamble before the first heading and 1–6 for ``#``–``######``.
    """
    return [sec[:4] for sec in _split_sections_located(body)]


def _split_sections_located(body: str) -> list[tuple[str, str, list[str], int, int, int]]:
    """Like :func:`_split_sections_tree`, plus where each section sits in *body*.

    The two extra items index ``body.splitlines()``: the heading's line, and
    the first line of the content (blank lines before it skipped).
    """
    lines = body.splitlines()
    sections: list[tuple[str, str, list[str], int, int, int]] = []
    heading_at = 0
    content_at = 0

    def close() -> None:
        raw = "\n".join(current_lines)
        skipped = raw[: len(raw) - len(raw.lstrip())].count("\n")
        sections.append((current_heading, raw.strip(), current_path, current_level,
                         heading_at, content_at + skipped))

    current_heading = ""
    current_level = 0
    current_path: list[str] = []
    current_lines: list[str] = []
    stack: list[tuple[int, str]] = []

    for at, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+.", line)
        if m:
            if current_lines or current_heading:
                close()
            level = len(m.group(1))
            current_heading = re.sub(r"^#{1,6}\s+", "", line).strip()
            current_level = level
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, current_heading))
            current_path = [h for _, h in stack]
            current_lines = []
            heading_at, content_at = at, at + 1
        else:
            current_lines.append(line)

    if current_lines or current_heading:
        close()

    return sections


def _source_lines(text: str, body: str) -> list[int]:
    """Line number in *text* (1-based, counting ``\\n``) of each ``body.splitlines()`` line.

    *body* is *text*, or what follows its frontmatter with the outer
    whitespace stripped, so it ends where *text* ends.
    """
    start = 0 if len(body) == len(text) else len(text.rstrip()) - len(body)
    line = text.count("\n", 0, start) + 1
    out = []
    for piece in body.splitlines(keepends=True):
        out.append(line)
        line += piece.count("\n")
    return out


def _line_span(lines_of: list[int], text: str, span) -> list[int]:
    """``[first, last]`` source line of *span* of *text*; ``lines_of[i]`` is where its line *i* came from."""
    first = text.count("\n", 0, span[0])
    last = text.count("\n", 0, max(span[0], span[1] - 1))
    return [lines_of[first], lines_of[last]]


def _word_spans(text: str) -> list[tuple[int, int]]:
    """Character (start, end) of every whitespace-separated word in *text*."""
    return [m.span() for m in re.finditer(r"\S+", text)]


#: Chunking options (see :class:`Chunker`) and their defaults.
CHUNKING_DEFAULTS = {
    "chunk_words": CHUNK_WORDS,
    "overlap_words": OVERLAP_WORDS,
    "heading_context": False,
    "boundaries": "words",
}
BOUNDARIES = ("words", "lines")


def normalize_chunking(cfg: dict | None) -> dict:
    """Validate a chunking config and fill in the defaults."""
    cfg = dict(cfg or {})
    unknown = set(cfg) - set(CHUNKING_DEFAULTS)
    if unknown:
        raise ValueError(f"Unknown chunking option(s) {sorted(unknown)}; use {sorted(CHUNKING_DEFAULTS)}")
    out = {**CHUNKING_DEFAULTS, **cfg}
    out["chunk_words"] = int(out["chunk_words"])
    out["overlap_words"] = int(out["overlap_words"])
    out["heading_context"] = bool(out["heading_context"])
    if out["chunk_words"] < 1:
        raise ValueError("chunking.chunk_words must be >= 1")
    if not 0 <= out["overlap_words"] < out["chunk_words"]:
        raise ValueError("chunking.overlap_words must be >= 0 and < chunk_words")
    if out["boundaries"] not in BOUNDARIES:
        raise ValueError(f"chunking.boundaries must be one of {BOUNDARIES}")
    return out


@dataclass
class Section:
    """A parent unit: one heading section (or the whole body when it has none).

    ``level``, ``path`` and ``parent_id`` describe the heading tree. They are
    not written to the ``sections`` table; the opt-in ToC index reads them
    while a file is being indexed. Defaults keep ``Section(*row)`` working for
    the five stored columns.

    ``lines`` is the section's ``[first, last]`` line in the source file, or
    ``None`` when unknown (see :meth:`Chunker.chunk_text_with_sections`).
    """
    id: str
    doc_path: str
    ordinal: int
    heading: str
    content: str
    level: int = 0
    path: str = ""
    parent_id: str = ""
    lines: list[int] | None = None


class Chunker:
    """
    Split documents into retrieval chunks.

    chunk_words / overlap_words: window size and overlap for sections (or
    heading-less bodies) longer than *chunk_words*.

    heading_context: prefix every chunk with its heading path
    (``"Spec > 03 30 00 > Slabs"``), so windows cut from the middle of a long
    section still carry the section's title.  Off by default (the original
    behaviour: only the first window of a section contains its heading).

    boundaries: ``"words"`` (fixed windows, the original behaviour) or
    ``"lines"`` (window ends snap back to the nearest line/paragraph break in
    the second half of the window, so chunks do not cut sentences or
    conversation turns in two when a break exists).

    Every chunk records its parent section (``metadata["parent_id"]``) and the
    character span of its text inside that section (``metadata["span"]``), so
    retrieval can return the enclosing section or document with the matched
    passages cited (``LocusEngine.retrieve(..., parent="section")``).  It also
    records the lines of that text in the source file (``metadata["lines"]``).
    """

    def __init__(
        self,
        chunk_words: int = CHUNK_WORDS,
        overlap_words: int = OVERLAP_WORDS,
        section_aware: bool = True,
        heading_context: bool = False,
        boundaries: str = "words",
    ):
        cfg = normalize_chunking({
            "chunk_words": chunk_words, "overlap_words": overlap_words,
            "heading_context": heading_context, "boundaries": boundaries,
        })
        self.chunk_words = cfg["chunk_words"]
        self.overlap_words = cfg["overlap_words"]
        self.heading_context = cfg["heading_context"]
        self.boundaries = cfg["boundaries"]
        self.section_aware = section_aware

    @classmethod
    def from_config(cls, cfg: dict | None, section_aware: bool = True) -> "Chunker":
        return cls(section_aware=section_aware, **normalize_chunking(cfg))

    def config(self) -> dict:
        return {"chunk_words": self.chunk_words, "overlap_words": self.overlap_words,
                "heading_context": self.heading_context, "boundaries": self.boundaries}

    def chunk_file(self, path: Path, base_path: Path = None) -> list[Chunk]:
        return self.chunk_file_with_sections(path, base_path)[0]

    def chunk_file_with_sections(
        self, path: Path, base_path: Path = None, raw: bytes | None = None,
    ) -> tuple[list[Chunk], list[Section]]:
        """Chunk the file at *path*; pass its bytes as *raw* if you already read them."""
        from .formats import decode_document, load_text
        try:
            doc = load_text(path) if raw is None else decode_document(raw, Path(path).suffix)
        except Exception as e:
            logger.warning("Could not read %s: %s", path, e)
            return [], []
        doc_id = (
            str(path.relative_to(base_path)).replace("\\", "/")
            if base_path
            else str(path).replace("\\", "/")
        )
        return self.chunk_text_with_sections(
            doc.text, source=doc_id, markdown=doc.markdown, lines=doc.lines)

    def chunk_text(self, text: str, source: str = "") -> list[Chunk]:
        return self.chunk_text_with_sections(text, source)[0]

    def chunk_text_with_sections(
        self, text: str, source: str = "", markdown: bool = True, lines: bool = True,
    ) -> tuple[list[Chunk], list[Section]]:
        """Chunk *text*.  ``markdown=False`` (plain text, code) skips frontmatter
        and ``#`` headings and uses word windows only.

        Each chunk's ``metadata["lines"]`` is the ``[first, last]`` line of
        *text* it covers.  Pass ``lines=False`` when *text* was converted from
        a format whose lines do not match it (HTML, RST); it is then ``None``.
        """
        if markdown:
            meta, body = _extract_frontmatter(text)
            has_headings = bool(re.search(r"^#{1,6}\s+.", body, re.MULTILINE))
        else:
            meta, body, has_headings = {}, text, False
        source_lines = _source_lines(text, body)
        sections: list[Section] = []
        chunks: list[Chunk] = []

        def locate(sec: Section, full: str, lines_of: list[int], found: list[Chunk]) -> None:
            """Record the source lines of *sec* (its text is *full*) and of its chunks."""
            if lines and full:
                sec.lines = _line_span(lines_of, full, (0, len(full)))
            for c in found:
                c.metadata["lines"] = _line_span(lines_of, full, c.metadata["span"]) if lines else None

        if self.section_aware and has_headings:
            # level -> section id of the nearest kept ancestor. An empty id is a
            # heading that produced no chunk (too short); children skip past it.
            ancestor: list[tuple[int, str]] = []
            # Headings with no text of their own (typically a document title
            # right above its first subheading), waiting to be joined to the
            # next section.  On its own such a heading became a chunk that
            # could never answer a question, yet it ranked first on its title
            # words, ahead of the section that held the answer (2026-12-11
            # smoke test; the demo's incident note did the same).  Joining
            # keeps the title words, IDs such as "INC-07" included, searchable.
            pending: list[str] = []
            pending_at: list[int] = []
            tree = _split_sections_located(body)
            for i, (heading, content, hpath, level, heading_at, content_at) in enumerate(tree):
                if not content.strip() and not heading:
                    continue
                if (heading and not content.strip() and not self.heading_context
                        and i + 1 < len(tree)):
                    pending.append(heading)
                    pending_at.append(heading_at)
                    while ancestor and ancestor[-1][0] >= level:
                        ancestor.pop()
                    ancestor.append((level, ""))
                    continue
                full = f"{heading}\n\n{content}".strip() if heading else content.strip()
                joined = list(pending)
                # Source line of every line of ``full``: a heading, the blank
                # line after it, then the content, which is contiguous.
                heads_at = [*pending_at, *([heading_at] if heading else [])]
                lines_of = [source_lines[at] for at in heads_at for _ in range(2)]
                lines_of += source_lines[content_at:content_at + content.count("\n") + 1]
                if pending:
                    full = "\n\n".join([*pending, full])
                    pending, pending_at = [], []
                sec = self._section(source, len(sections), heading, full)
                sec.level = level
                sec.path = " > ".join(p for p in hpath if p)
                for lv, sid in reversed(ancestor):
                    if lv < level and sid:
                        sec.parent_id = sid
                        break
                n_before = len(chunks)
                if len(full.split()) <= self.chunk_words and not self.heading_context:
                    if len(full) < 10:
                        while ancestor and ancestor[-1][0] >= level:
                            ancestor.pop()
                        ancestor.append((level, ""))
                        continue
                    cid = hashlib.sha256(f"{source}:section:{heading}".encode()).hexdigest()[:16]
                    chunks.append(self._chunk(cid, source, full, 0, meta, heading, sec, (0, len(full))))
                elif self.heading_context:
                    body_text = content.strip()
                    prefix = " > ".join(hpath) if hpath else heading
                    offset = len(full) - len(body_text)
                    chunks.extend(self._windows(body_text, source, meta, heading, sec,
                                                prefix=prefix, offset=offset,
                                                single_id=f"{source}:section:{heading}"))
                else:
                    chunks.extend(self._windows(full, source, meta, heading, sec))
                heads = [*joined, *hpath, heading]
                for c in chunks[n_before:]:
                    # Read the chunk's span of the section text, not c.content: word
                    # windows join words with spaces, which hides line starts such as
                    # "- Snapshots run nightly" (Copilot review on #57).  With
                    # heading_context the span is the body only (the path is not in it).
                    prefix = ""
                    if not self.heading_context and c.start_word == 0:
                        prefix = "\n\n".join([*joined, heading])  # title + heading open the first chunk
                    c.metadata["entities"] = _extract_entities(
                        _span_text(full, c), heads, prefix=prefix, atx=False)
                locate(sec, full, lines_of, chunks[n_before:])
                kept = len(chunks) > n_before
                if kept:
                    sections.append(sec)
                while ancestor and ancestor[-1][0] >= level:
                    ancestor.pop()
                ancestor.append((level, sec.id if kept else ""))
            return chunks, sections

        stripped = body.strip()
        sec = self._section(source, 0, "", stripped)
        chunks = self._windows(stripped, source, meta, "", sec)
        for c in chunks:  # line starts survive in the original span, not in the window text
            c.metadata["entities"] = _extract_entities(_span_text(stripped, c), atx=False)
        first = body[: len(body) - len(body.lstrip())].count("\n")
        base = source_lines[0] if source_lines else 1
        locate(sec, stripped, [base + first + i for i in range(stripped.count("\n") + 1)], chunks)
        return chunks, ([sec] if chunks else [])

    # ------------------------------------------------------------------

    @staticmethod
    def _section(source: str, ordinal: int, heading: str, content: str) -> Section:
        sid = hashlib.sha256(f"{source}:parent:{ordinal}".encode()).hexdigest()[:16]
        return Section(id=sid, doc_path=source, ordinal=ordinal, heading=heading, content=content)

    @staticmethod
    def _chunk(cid, source, content, start_word, meta, section, sec: Section, span) -> Chunk:
        return Chunk(
            id=cid,
            doc_path=source,
            content=content,
            start_word=start_word,
            metadata={
                "frontmatter": meta,
                "links": _extract_links(content),
                "entities": _extract_entities(content, atx=False),
                "date": meta.get("date"),
                "tags": meta.get("tags", ""),
                "section": section,
                "parent_id": sec.id,
                "span": [span[0], span[1]],
            },
        )

    def _window_bounds(self, text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """Word-index windows [start, end) covering *spans*."""
        n = len(spans)
        cw, ov = self.chunk_words, self.overlap_words
        if self.boundaries == "words":
            step = max(1, cw - ov)
            return [(s, min(s + cw, n)) for s in range(0, n, step)]
        # "lines": end each window at the last line break inside its second half.
        breaks = [i for i in range(1, n) if "\n" in text[spans[i - 1][1]:spans[i][0]]]
        out: list[tuple[int, int]] = []
        start = 0
        while start < n:
            end = min(start + cw, n)
            if end < n:
                lo = start + max(1, cw // 2)
                cands = [b for b in breaks if lo <= b <= end]
                if cands:
                    end = cands[-1]
            out.append((start, end))
            if end >= n:
                break
            start = max(start + 1, end - ov)
        return out

    def _windows(
        self, text: str, source: str, meta: dict, base_section: str, sec: Section,
        prefix: str = "", offset: int = 0, single_id: str | None = None,
    ) -> list[Chunk]:
        spans = _word_spans(text)
        if not spans:
            return []
        words = [text[a:b] for a, b in spans]
        bounds = self._window_bounds(text, spans)
        chunks: list[Chunk] = []
        for start, end in bounds:
            body = " ".join(words[start:end])
            content = f"{prefix}\n\n{body}" if prefix else body
            if len(content.strip()) < 10:
                continue
            if single_id is not None and len(bounds) == 1:
                key = single_id
            else:
                key = f"{source}:{base_section}:{start}"
            cid = hashlib.sha256(key.encode()).hexdigest()[:16]
            span = (offset + spans[start][0], offset + spans[end - 1][1])
            chunks.append(self._chunk(cid, source, content, start, meta, base_section, sec, span))
        return chunks
