"""
First-run hints and score display helpers.

Small, dependency-free helpers used by the CLI and the MCP server to explain
silent outcomes: an index run that matched no files, and a retrieve against an
empty store. Also formats scores so that a positive score never displays as
``0.0000``. Nothing here changes indexing or ranking.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

from .memory.corpus import _EXCLUDE
from .memory.formats import DEFAULT_EXTENSIONS, default_extensions

# Plain-text formats Locus can read as UTF-8 and chunk usefully.
TEXT_LIKE_EXTENSIONS = DEFAULT_EXTENSIONS

EMPTY_STORE_CLI = "The store is empty; run: locus index <folder>"
EMPTY_STORE_MCP = "store is empty, call locus_index first"
EMPTY_STORE_READ_ONLY = "store is empty, and this server is read-only: build it from a shell with locus index <folder>"
NO_MATCH_CLI = "Try fewer or different words."
NO_MATCH_MCP = (
    "no match: no indexed text contains any of the query's words. Locus matches words, not "
    "meaning. Search once more with other words the notes may use for the same thing (synonyms, "
    "everyday and technical names); one matching word is enough. If that finds nothing too, the "
    "notes probably do not cover it."
)
NO_MATCH_FILTERED_MCP = (
    "no match: indexed text contains words of the query, but the filters, as_of or toc you "
    "passed removed every hit. Retry without them, or widen them."
)

_SCAN_LIMIT = 20000


# ---------------------------------------------------------------------------
# Scores
# ---------------------------------------------------------------------------

def _tiny(score: float) -> bool:
    return isinstance(score, (int, float)) and score > 0 and round(score, 4) == 0


def format_score(score: float) -> str:
    """``score`` with 4 decimals, or with two significant digits if 4 decimals would show 0.

    ``format_score(0.1234)`` -> ``"0.1234"``; ``format_score(1e-06)`` -> ``"0.000001"``.
    """
    if _tiny(score):
        digits = -math.floor(math.log10(score)) + 1
        text = f"{score:.{digits}f}".rstrip("0")
        return text
    return f"{score:.4f}"


def report_score(score: float) -> float:
    """``round(score, 4)``, except a positive score that would round to 0 keeps two significant digits."""
    if _tiny(score):
        return float(format_score(score))
    return round(score, 4)


# ---------------------------------------------------------------------------
# Index: zero files matched
# ---------------------------------------------------------------------------

def _scan_extensions(root: Path) -> tuple[int, dict[str, int]]:
    """Count files under *root* (tool directories skipped, links not followed) by lowercase extension."""
    total = 0
    counts: dict[str, int] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in _EXCLUDE]
        for name in filenames:
            total += 1
            ext = os.path.splitext(name)[1].lower() or "(no extension)"
            counts[ext] = counts.get(ext, 0) + 1
            if total >= _SCAN_LIMIT:
                return total, counts
    return total, counts


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def zero_match_hint(path: str | Path, pattern: str | None, *, mcp: bool = False,
                    skipped_binary: int = 0) -> str:
    """Explain why indexing *path* matched no files and what to try next.

    *pattern* None means the default file set (see :mod:`locus.memory.formats`).
    """
    root = Path(path)
    if not root.exists():
        return f"{path} does not exist."
    total, counts = _scan_extensions(root)
    what = "the default file types" if pattern is None else pattern
    head = f"0 files matched {what} in {path}."
    if skipped_binary:
        head += f" {_plural(skipped_binary, 'matching file')} looked binary and {'was' if skipped_binary == 1 else 'were'} skipped."
    if total == 0:
        return f"{head} The folder has no files."
    usable = default_extensions() if pattern is None else frozenset()
    text = sorted(
        ((n, ext) for ext, n in counts.items() if ext in TEXT_LIKE_EXTENSIONS and ext not in usable),
        key=lambda item: (-item[0], item[1]),
    )
    if not text:
        if skipped_binary:
            return head
        others = ", ".join(sorted(counts)[:5])
        return (f"{head} The folder has {_plural(total, 'file')} ({others}), none of a supported "
                f"text type. Supported by default: {', '.join(DEFAULT_EXTENSIONS)}.")
    n, ext = text[0]
    glob = f"**/*{ext}"
    how = f'pattern "{glob}"' if mcp else f"--pattern '{glob}'"
    found = ", ".join(_plural(c, e + " file") for c, e in text[:3])
    if len(text) > 3:
        found += " and other text files"
    if len(text) == 1:
        return f"{head} The folder has {found}; pass {how} to index {'it' if n == 1 else 'them'}."
    return (f"{head} The folder has {found}; index each type with its own pattern, "
            f"for example {how}.")


def index_hint(engine, path: str | Path, pattern: str | None, result: dict, *,
               mcp: bool = False) -> str | None:
    """A hint when indexing directory *path* matched 0 files, else None.

    Only globs again when the run added no chunks, so normal runs pay nothing.
    """
    root = Path(os.path.expanduser(os.fspath(path)))
    if root.is_file() or result.get("chunks"):
        return None
    if root.is_dir() and engine.corpus.iter_files(root, pattern):
        return None
    skipped = engine.corpus.last_skipped_binary if root.is_dir() else 0
    return zero_match_hint(root, pattern, mcp=mcp, skipped_binary=skipped)


# ---------------------------------------------------------------------------
# Retrieve: no results
# ---------------------------------------------------------------------------

def store_is_empty(engine) -> bool:
    return engine.corpus.doc_count() == 0


def no_result_hint(engine, query: str, *, read_only: bool = False) -> str | None:
    """What an MCP client should do next after a search that returned nothing.

    None when *query* holds no searchable word: there is nothing to reword.
    """
    if store_is_empty(engine):
        return EMPTY_STORE_READ_ONLY if read_only else EMPTY_STORE_MCP
    terms = engine.corpus.analyze(query)
    if not terms:
        return None
    return NO_MATCH_FILTERED_MCP if engine.corpus.search_bm25(terms, limit=1) else NO_MATCH_MCP
