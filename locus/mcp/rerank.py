"""Opt-in dense (embedding) re-rank for the MCP and HTTP servers.

Off by default. ``--rerank dense`` (or ``LOCUS_MCP_RERANK=dense``) makes every
engine the server opens use :class:`locus.dense_lite.LiteDenseReranker`
(fastembed, no PyTorch) or, when only ``sentence-transformers`` is installed,
:class:`locus.dense.DenseReranker`. Both run ``all-MiniLM-L6-v2`` and rank the
same way (see ``benchmarks/published/2026-12-11-dense-lite/``).

Why opt-in: the extra installs about 188 MB (``locus-rag[dense-lite]``) and the
model downloads 87 MB on first use, and the first search on a new corpus embeds
every candidate document (about 7 s on 4 CPU threads). The default install keeps
BM25 only, with no model and no network access.

Turning it on checks that one of the two packages is installed and fails at
startup with the install command if not; it imports neither and downloads
nothing until the first search.
"""

from __future__ import annotations

import importlib.util
import os
import sys

RERANK_ENV = "LOCUS_MCP_RERANK"
RERANK_MODES = ("off", "dense")
INSTALL_HINT = (
    'Dense re-rank needs an optional extra: pip install "locus-rag[dense-lite]" '
    '(no PyTorch) or "locus-rag[dense]"'
)

# The mode the running server was started with; engines opened later use it.
_mode: str = "off"


def resolve_rerank(value: str | None) -> str:
    """The rerank mode from a flag value, else ``$LOCUS_MCP_RERANK``, else ``off``.

    Raises ValueError for an unknown name, naming the allowed ones.
    """
    if value is None:
        value = os.environ.get(RERANK_ENV) or "off"
    mode = value.strip().lower()
    if mode not in RERANK_MODES:
        raise ValueError(
            f"unknown rerank mode {value!r} (from --rerank or {RERANK_ENV}); "
            f"use one of: {', '.join(RERANK_MODES)}"
        )
    return mode


def _installed(module: str) -> bool:
    if sys.modules.get(module) is not None:
        return True
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def backend(mode: str) -> str | None:
    """``"fastembed"`` or ``"sentence-transformers"`` for ``dense``, None for ``off``.

    Raises RuntimeError with the install command when neither is installed.
    """
    if mode == "off":
        return None
    if _installed("fastembed"):
        return "fastembed"
    if _installed("sentence_transformers"):
        return "sentence-transformers"
    raise RuntimeError(INSTALL_HINT)


def set_mode(mode: str) -> str:
    """Check ``mode`` (and its package) and make it the server's mode; returns it."""
    mode = resolve_rerank(mode)
    backend(mode)
    global _mode
    _mode = mode
    return mode


def get_mode() -> str:
    return _mode


def make_reranker(mode: str | None = None):
    """A new reranker for one engine, or None when the mode is ``off``."""
    mode = _mode if mode is None else mode
    which = backend(mode)
    if which is None:
        return None
    if which == "fastembed":
        from ..dense_lite import LiteDenseReranker

        return LiteDenseReranker()
    from ..dense import DenseReranker

    return DenseReranker()


def describe(mode: str | None = None) -> dict:
    """What ``locus_status`` reports about re-ranking."""
    mode = _mode if mode is None else mode
    if mode == "off":
        return {"mode": "off"}
    from ..dense import DEFAULT_MODEL

    return {"mode": mode, "backend": backend(mode), "model": DEFAULT_MODEL}


def describe_reranker(reranker) -> dict:
    """What ``locus_status`` reports for an engine: its actual reranker.

    Read from the engine, not the server-wide setting, so an engine built by
    other code (``make_server(LocusEngine(..., reranker=...))``) is reported
    as it is.
    """
    if reranker is None:
        return {"mode": "off"}
    from ..dense import DenseReranker
    from ..dense_lite import LiteDenseReranker

    if isinstance(reranker, LiteDenseReranker):
        which = "custom encoder" if reranker.encoder is not None else "fastembed"
        return {"mode": "dense", "backend": which, "model": reranker.model}
    if isinstance(reranker, DenseReranker):
        which = "custom encoder" if reranker.encoder is not None else "sentence-transformers"
        return {"mode": "dense", "backend": which, "model": reranker.model}
    out = {"mode": "custom", "reranker": type(reranker).__name__}
    model = getattr(reranker, "model", None)
    if isinstance(model, str):
        out["model"] = model
    return out


def startup_hint(mode: str | None = None) -> str | None:
    """One stderr line when re-rank is on, or None."""
    mode = _mode if mode is None else mode
    if mode == "off":
        return None
    return (
        f"locus: dense re-rank on ({backend(mode)}, all-MiniLM-L6-v2). The first search "
        "downloads the model once (87 MB) and embeds the candidate documents of a new "
        "corpus, which can take several seconds."
    )
