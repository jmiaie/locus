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

# Plain-text formats Locus can read as UTF-8 and chunk usefully.
TEXT_LIKE_EXTENSIONS = (
    ".md", ".markdown", ".txt", ".rst", ".adoc", ".html", ".htm",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".rb",
    ".c", ".h", ".cpp", ".sh", ".sql", ".yaml", ".yml", ".toml", ".json",
)

EMPTY_STORE_CLI = "The store is empty; run: locus index <folder>"
EMPTY_STORE_MCP = "store is empty, call locus_index first"
NO_MATCH_CLI = "Try fewer or different words."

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


def zero_match_hint(path: str | Path, pattern: str, *, mcp: bool = False) -> str:
    """Explain why indexing *path* with *pattern* matched no files and what to try next."""
    root = Path(path)
    if not root.exists():
        return f"{path} does not exist."
    total, counts = _scan_extensions(root)
    head = f"0 files matched {pattern} in {path}."
    if total == 0:
        return f"{head} The folder has no files."
    text = sorted(
        ((n, ext) for ext, n in counts.items() if ext in TEXT_LIKE_EXTENSIONS),
        key=lambda item: (-item[0], item[1]),
    )
    if not text:
        others = ", ".join(sorted(counts)[:5])
        return (f"{head} The folder has {_plural(total, 'file')} ({others}), "
                "none of them Markdown or another plain-text format.")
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


def index_hint(engine, path: str | Path, pattern: str, result: dict, *, mcp: bool = False) -> str | None:
    """A hint when indexing directory *path* matched 0 files, else None.

    Only globs again when the run added no chunks, so normal runs pay nothing.
    """
    root = Path(path)
    if root.is_file() or result.get("chunks"):
        return None
    if root.is_dir() and engine.corpus.iter_files(root, pattern):
        return None
    return zero_match_hint(root, pattern, mcp=mcp)


# ---------------------------------------------------------------------------
# Retrieve: empty store
# ---------------------------------------------------------------------------

def store_is_empty(engine) -> bool:
    return engine.corpus.doc_count() == 0
