"""
File formats Locus indexes by default, and stdlib-only text extraction.

The default file set (used when no ``pattern`` is given) covers Markdown,
plain text, reStructuredText, AsciiDoc, HTML and common code and config
files.  ``LOCUS_INDEX_EXTENSIONS`` narrows or widens it, for example
``LOCUS_INDEX_EXTENSIONS=md`` restores the Markdown-only default of
Locus <= 1.3.

Extraction by type:

* Markdown (``.md``, ``.markdown``) and any type not listed below: read as
  is, exactly as before (frontmatter, ``#`` headings, links, tags).
* reStructuredText: underlined (and over-and-underlined) section titles
  become Markdown headings, so section-aware chunking works.
* AsciiDoc: ``= Title`` / ``== Section`` lines become Markdown headings.
* HTML: visible text via :mod:`html.parser`; ``<script>``, ``<style>`` and
  similar are dropped, ``<title>`` and ``<h1>``..``<h6>`` become headings,
  entities are unescaped.
* Plain text, code and config: read as is, with Markdown structure turned
  off.  A ``#`` line in Python, shell or YAML is a comment, not a heading,
  and a leading ``---`` in YAML is not frontmatter, so these files are
  chunked by word windows.  Code and config files also skip prose triple
  extraction, since relation patterns on source code only add noise.

Binary files (a NUL byte in the first 8 KiB) are skipped by the directory
walk and counted.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

MARKDOWN_EXTENSIONS = (".md", ".markdown")
DOC_EXTENSIONS = (".txt", ".rst", ".adoc")
HTML_EXTENSIONS = (".html", ".htm")
CODE_EXTENSIONS = (
    ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".rb",
    ".c", ".h", ".cpp", ".sh", ".sql", ".yaml", ".yml", ".toml", ".json",
)

#: Extensions indexed when no pattern is given (lowercase, compared case-insensitively).
DEFAULT_EXTENSIONS: tuple[str, ...] = MARKDOWN_EXTENSIONS + DOC_EXTENSIONS + HTML_EXTENSIONS + CODE_EXTENSIONS

ENV_EXTENSIONS = "LOCUS_INDEX_EXTENSIONS"

_BINARY_PROBE = 8192


def default_extensions() -> frozenset[str]:
    """The default file set: ``LOCUS_INDEX_EXTENSIONS`` if set, else :data:`DEFAULT_EXTENSIONS`.

    The variable takes extensions separated by commas or spaces, with or
    without the dot: ``md``, ``md,txt``, ``.md .rst``.
    """
    raw = os.environ.get(ENV_EXTENSIONS, "").strip()
    if not raw:
        return frozenset(DEFAULT_EXTENSIONS)
    exts = {("." + e.lstrip(".")).lower() for e in re.split(r"[,\s]+", raw) if e.strip(".")}
    return frozenset(exts) if exts else frozenset(DEFAULT_EXTENSIONS)


def describe_default() -> str:
    """Short text for hints: the extensions the default file set matches."""
    return ", ".join(sorted(default_extensions()))


def is_binary(path: Path) -> bool:
    """True if the first block of *path* contains a NUL byte (unreadable files count as not binary)."""
    try:
        with open(path, "rb") as fh:
            return b"\x00" in fh.read(_BINARY_PROBE)
    except OSError:
        return False


@dataclass
class Document:
    """Text to index for one file."""
    text: str
    markdown: bool = True   # honour frontmatter and ``#`` headings
    prose: bool = True      # run KG prose / tag extraction
    lines: bool = True      # line N of ``text`` is line N of the source file


def load_text(path: Path) -> Document:
    """Read *path* (UTF-8, errors replaced) and convert it by extension.

    Raises ``OSError`` if the file cannot be read.  Markdown and unknown
    types come back exactly as ``Path.read_text`` returns them.
    """
    return decode_document(Path(path).read_bytes(), Path(path).suffix)


def decode_document(raw: bytes, ext: str) -> Document:
    """The document in *raw*, the bytes of a file with extension *ext*.

    Split from :func:`load_text` so indexing can hash the same bytes it chunks:
    reading the file twice let an edit in between pair one version's text with
    the other version's SHA-256.
    """
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    lone_cr = "\r" in text  # a line break to Python, not to ``sed`` or an editor
    doc = convert_text(text.replace("\r", "\n"), ext)
    if lone_cr:
        doc.lines = False
    return doc


def convert_text(text: str, ext: str) -> Document:
    """Convert *text* as :func:`load_text` would for a file with extension *ext*."""
    ext = ext.lower()
    if ext in HTML_EXTENSIONS:
        return Document(html_to_text(text), lines=False)
    if ext == ".rst":
        return Document(rst_to_markdown(text), lines=False)
    if ext == ".adoc":
        return Document(adoc_to_markdown(text))
    if ext == ".txt":
        return Document(text, markdown=False)
    if ext in CODE_EXTENSIONS:
        return Document(text, markdown=False, prose=False)
    return Document(text)


# ---------------------------------------------------------------------------
# reStructuredText
# ---------------------------------------------------------------------------

_RST_ADORN = re.compile(r"""^([=\-~^"'`*+#:.<>_!$%&(),/;?@\[\]\\{|}])\1{2,}\s*$""")


def rst_to_markdown(text: str) -> str:
    """Turn RST section titles into ``#`` headings; other lines are kept as is.

    A title is a non-indented text line followed by an adornment line (one
    punctuation character repeated, at least as long as the title), with an
    optional matching overline.  Levels follow the order in which adornment
    styles first appear, as RST defines them.
    """
    lines = text.split("\n")
    out: list[str] = []
    styles: list[tuple[str, bool]] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        # Over-and-underline:  ====\nTitle\n====
        if (_RST_ADORN.match(line) and i + 2 < n and lines[i + 1].strip()
                and not _RST_ADORN.match(lines[i + 1])
                and lines[i + 2].rstrip() == line.rstrip()
                and len(line.rstrip()) >= len(lines[i + 1].strip())):
            title = lines[i + 1].strip()
            out.append(_rst_heading(title, (line[0], True), styles))
            i += 3
            continue
        # Underline only:  Title\n=====
        if (line.strip() and not line[:1].isspace() and not _RST_ADORN.match(line)
                and i + 1 < n and _RST_ADORN.match(lines[i + 1])
                and len(lines[i + 1].rstrip()) >= len(line.rstrip())):
            out.append(_rst_heading(line.strip(), (lines[i + 1][0], False), styles))
            i += 2
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def _rst_heading(title: str, style: tuple[str, bool], styles: list) -> str:
    if style not in styles:
        styles.append(style)
    level = min(styles.index(style) + 1, 6)
    return f"{'#' * level} {title}"


# ---------------------------------------------------------------------------
# AsciiDoc
# ---------------------------------------------------------------------------

_ADOC_TITLE = re.compile(r"^(={1,6})\s+(\S.*)$")


def adoc_to_markdown(text: str) -> str:
    """Turn AsciiDoc ``= Title`` / ``== Section`` lines into ``#`` headings."""
    out = []
    for line in text.split("\n"):
        m = _ADOC_TITLE.match(line)
        out.append(f"{'#' * len(m.group(1))} {m.group(2).strip()}" if m else line)
    return "\n".join(out)


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

_SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}
_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt",
    "figcaption", "figure", "footer", "form", "header", "hr", "li", "main",
    "nav", "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot", "th",
    "thead", "tr", "ul",
}
_HEADINGS = {f"h{i}": i for i in range(1, 7)}


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.h1_texts: list[str] = []
        self._skip = 0
        self._in_title = False
        self._heading: int | None = None
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
            return
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if tag in _HEADINGS:
            self._heading = _HEADINGS[tag]
            self._buf = []
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
            return
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag in _HEADINGS and self._heading is not None:
            text = " ".join("".join(self._buf).split())
            if text:
                self.parts.append(f"\n\n{'#' * self._heading} {text}\n\n")
                if self._heading == 1:
                    self.h1_texts.append(text)
            self._heading = None
            self._buf = []
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        if self._heading is not None:
            self._buf.append(data)
        else:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Visible text of an HTML document, with headings as ``#`` lines."""
    parser = _HTMLText()
    parser.feed(html)
    parser.close()
    raw = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in raw.split("\n")]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    title = " ".join(parser.title.split())
    if title and title not in parser.h1_texts:
        body = f"# {title}\n\n{body}" if body else f"# {title}"
    return body
