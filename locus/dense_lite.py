"""
Torch-free dense re-rank (``pip install "locus-rag[dense-lite]"``). Off by default.

:class:`LiteDenseReranker` is :class:`locus.dense.DenseReranker` with the
encoder swapped: the same ``all-MiniLM-L6-v2`` model, exported to ONNX and run
by `fastembed <https://github.com/qdrant/fastembed>`_ on ONNX Runtime (CPU).
No PyTorch, no CUDA wheels.  Windows, candidate pool, RRF fusion (k=60) and
``route`` behave exactly as in ``DenseReranker``:

    from locus.dense_lite import LiteDenseReranker
    engine = LocusEngine(".locus", reranker=LiteDenseReranker())
    engine.retrieve("any tips for my trip to Miami?")             # BM25 + dense
    engine.retrieve("any tips for my trip to Miami?", rerank=False)  # BM25 only

On LongMemEval-S its rankings matched ``DenseReranker``'s (see
``benchmarks/published/2026-12-11-dense-lite/``).

Vectors are never mixed with another model's: window embeddings live in the
reranker's own in-memory cache, and its cache key (``key()``) names the
backend and model, so cached results from ``DenseReranker`` are not reused.

Only ``fastembed`` is imported, and only when the model is first used; the
Locus core never imports this module.  Model weights (about 90 MB) download
from the Hugging Face Hub on first use into ``$FASTEMBED_CACHE_PATH`` (default
``~/.cache/fastembed``); after that, ``HF_HUB_OFFLINE=1`` works.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .dense import DEFAULT_MODEL, DenseReranker, _normalize

INSTALL_HINT = 'Torch-free dense re-ranking needs the optional extra: pip install "locus-rag[dense-lite]"'


def _cache_dir() -> str:
    return os.environ.get("FASTEMBED_CACHE_PATH") or str(Path.home() / ".cache" / "fastembed")


@dataclass
class LiteDenseReranker(DenseReranker):
    """``DenseReranker`` on fastembed (ONNX Runtime, CPU, no PyTorch)."""

    model: str = DEFAULT_MODEL

    def key(self) -> str:
        enc = "custom" if self.encoder is not None else f"fastembed:{self.model}"
        return f"dense|{enc}|{self.depth}|{self.window_words}|{self.stride_words}|{self.rrf_k}|{self.route}"

    def _load(self):
        if self._st is None:
            with self._lock:
                if self._st is None:
                    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
                    try:
                        from fastembed import TextEmbedding
                    except ImportError as e:
                        raise ImportError(INSTALL_HINT) from e
                    self._st = TextEmbedding(self.model, cache_dir=_cache_dir(), threads=self.threads)
        return self._st

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.encoder is not None:
            return super().encode(texts)
        vecs = self._load().embed(list(texts), batch_size=self.batch_size)
        return [_normalize([float(x) for x in v]) for v in vecs]
