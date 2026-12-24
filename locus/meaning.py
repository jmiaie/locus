"""
Optional meaning-based candidates. Off by default.

When enabled, a local embedding model can contribute notes that BM25 never
found. A note is kept only when its cosine score is at least ``CUTOFF``.
Notes below that cutoff are not returned, so a question the store does not
cover can still come back empty.

The default model is ``BAAI/bge-small-en-v1.5`` (MIT), run locally through
the optional ``fastembed`` extra. No query or note text is sent anywhere
after the model is on disk. Vectors are stored in the Locus store and
updated only for notes whose text changed. A different model name or
revision drops the old vectors instead of mixing them.
"""

from __future__ import annotations

import hashlib
import math
import os
import struct
from pathlib import Path

from ._sqlite import connect

MODEL = "BAAI/bge-small-en-v1.5"
MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
MODEL_LICENSE = "MIT"
CUTOFF = 0.65
INSTALL_HINT = (
    'Meaning candidates need the optional extra: pip install "locus-rag[dense-lite]"'
)

_ENCODER = None


def _cache_dir() -> str:
    return os.environ.get("FASTEMBED_CACHE_PATH") or str(Path.home() / ".cache" / "fastembed")


def _normalize(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / n for x in vec]


def encode(texts: list[str]) -> list[list[float]]:
    """Embed *texts* locally. Raises ImportError with an install hint if needed."""
    global _ENCODER
    if not texts:
        return []
    if _ENCODER is None:
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        try:
            from fastembed import TextEmbedding
        except ImportError as e:
            raise ImportError(INSTALL_HINT) from e
        try:
            _ENCODER = TextEmbedding(MODEL, cache_dir=_cache_dir(), threads=4)
        except Exception as e:
            raise RuntimeError(
                f"Could not load the local meaning model {MODEL}: {e}"
            ) from e
    return [_normalize([float(x) for x in v]) for v in _ENCODER.embed(texts)]


def _pack(vec: list[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def _unpack(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


class MeaningIndex:
    """Document vectors for one store."""

    def __init__(self, store_path: str | Path, read_only: bool = False):
        self.store_path = Path(store_path)
        self.read_only = bool(read_only)
        self.db_path = self.store_path / "meaning.sqlite3"
        self._memory: dict[str, tuple[str, list[float]]] = {}
        self._loaded: dict[str, list[float]] | None = None
        self._docs_key: tuple | None = None

    def _connect(self):
        schema = (
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);"
            "CREATE TABLE IF NOT EXISTS vectors ("
            "doc_path TEXT PRIMARY KEY, content_sha TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL);"
        )
        if self.read_only:
            return connect(self.db_path, True, schema)
        self.store_path.mkdir(parents=True, exist_ok=True)
        conn = connect(self.db_path, False)
        conn.executescript(schema)
        return conn

    def _ensure_model(self, conn) -> None:
        row = dict(conn.execute("SELECT key, value FROM meta").fetchall()) if self._has_meta(conn) else {}
        if row.get("model") == MODEL and row.get("revision") == MODEL_REVISION:
            return
        if self.read_only:
            return
        conn.execute("DELETE FROM vectors")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('model', ?)", (MODEL,))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('revision', ?)", (MODEL_REVISION,))
        conn.commit()

    @staticmethod
    def _has_meta(conn) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        return bool(row)

    def sync(self, docs: dict[str, str]) -> None:
        """Store vectors for *docs* ``{path: text}``. Unchanged notes are kept."""
        key = tuple(sorted((path, hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()) for path, text in docs.items()))
        if self._docs_key == key and self._loaded is not None:
            return
        conn = self._connect()
        try:
            self._ensure_model(conn)
            existing = {}
            if self._has_meta(conn):
                existing = {
                    path: sha
                    for path, sha in conn.execute("SELECT doc_path, content_sha FROM vectors")
                }
            stale = [path for path in existing if path not in docs]
            changed = []
            shas = {}
            for path, text in docs.items():
                sha = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
                shas[path] = sha
                if existing.get(path) != sha:
                    changed.append(path)
            if self.read_only:
                for path in changed:
                    self._memory[path] = (shas[path], encode([docs[path]])[0])
                for path in list(self._memory):
                    if path not in docs:
                        del self._memory[path]
                self._loaded = None
                self._docs_key = key
                return
            if stale:
                conn.executemany("DELETE FROM vectors WHERE doc_path = ?", [(p,) for p in stale])
            if changed:
                vectors = encode([docs[p] for p in changed])
                conn.executemany(
                    "INSERT OR REPLACE INTO vectors(doc_path, content_sha, dim, vec) VALUES (?, ?, ?, ?)",
                    [(p, shas[p], len(v), _pack(v)) for p, v in zip(changed, vectors)],
                )
            conn.commit()
            self._loaded = None
            self._docs_key = key
        finally:
            conn.close()

    def search(self, query: str, allowed: set[str] | None = None, limit: int = 5) -> list[tuple[str, float]]:
        """Documents whose cosine score is at least ``CUTOFF``, best first."""
        q = encode([query])[0]
        if self._loaded is None:
            conn = self._connect()
            try:
                rows = []
                if self._has_meta(conn):
                    rows = conn.execute("SELECT doc_path, vec FROM vectors").fetchall()
            finally:
                conn.close()
            self._loaded = {path: _unpack(blob) for path, blob in rows}
            for path, (_sha, vec) in self._memory.items():
                self._loaded[path] = vec
        scored = []
        try:
            import numpy as np
        except ImportError:
            np = None
        if np is not None and self._loaded:
            paths = [p for p in self._loaded if allowed is None or p in allowed]
            if paths:
                mat = np.asarray([self._loaded[p] for p in paths], dtype=np.float32)
                scores = mat @ np.asarray(q, dtype=np.float32)
                for path, score in zip(paths, scores.tolist()):
                    if score >= CUTOFF:
                        scored.append((path, float(score)))
        else:
            for path, vec in self._loaded.items():
                if allowed is not None and path not in allowed:
                    continue
                score = sum(a * b for a, b in zip(q, vec))
                if score >= CUTOFF:
                    scored.append((path, float(score)))
        scored.sort(key=lambda kv: (-kv[1], kv[0]))
        return scored[:limit]

    def drop(self, doc_path: str) -> None:
        self._memory.pop(doc_path, None)
        self._loaded = None
        self._docs_key = None
        if self.read_only or not self.db_path.exists():
            return
        conn = self._connect()
        try:
            conn.execute("DELETE FROM vectors WHERE doc_path = ?", (doc_path,))
            conn.commit()
        finally:
            conn.close()
