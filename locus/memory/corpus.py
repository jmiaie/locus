"""
Corpus — SQLite-backed document store with a lexical (BM25) index.

Two interchangeable index backends, both pure standard library:

* ``fts5`` (default) — a SQLite FTS5 inverted index ranked with FTS5's
  built-in ``bm25()``.  Query cost grows with the size of the matching
  posting lists, not with the corpus, so it stays fast at 100k+ chunks.
* ``legacy`` — the original ``term_index`` table scored in Python.  Used
  automatically when the interpreter's SQLite was built without FTS5, and
  selectable with ``LOCUS_INDEX_BACKEND=legacy``.

Both backends index the *same* term stream (:func:`analyze`; Porter-stemmed
by default, see ``ANALYZERS``) and use the
same BM25 formula (k1=1.2, b=0.75, FTS5's IDF), so they rank identically up
to floating-point rounding.  Ties are broken by index order (chunk rowid),
never by hash order, so results are reproducible run to run.

Stores written by Locus <= 1.0.0 (``term_index`` only) are migrated
in place to FTS5 the first time they are opened; see :meth:`Corpus.rebuild_index`
for an explicit clean re-index path.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Optional

from .._sqlite import ReadOnlyStoreError, add_column, connect
from .chunker import CHUNKING_DEFAULTS, Chunker, Chunk, Section, normalize_chunking
from .stemmer import stem

logger = logging.getLogger(__name__)

_UNSET = object()

_EXCLUDE = {".locus", ".palace", ".git", ".obsidian", "__pycache__", "node_modules"}

# Virtual-environment, tool-cache, editor and version-control folders.  With no
# pattern, only Markdown is taken from them (as before the default file set
# grew); the other default file types there are installed packages and tool
# output, not the user's documents.  An explicit pattern is not affected.
_DEFAULT_SKIP_DIRS = frozenset({
    ".venv", "venv", "site-packages", ".tox", ".nox", ".eggs",
    ".mypy_cache", ".pytest_cache", ".ruff_cache",
    ".idea", ".vscode", ".hg", ".svn",
})

STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "by", "from", "is", "are", "was", "were", "be", "been",
    "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "may", "might", "this", "that", "these", "those",
    "it", "its", "as", "not", "no", "so", "if", "then", "than", "more",
})

# Optional larger English stop-word list (function words: pronouns,
# auxiliaries, prepositions, conjunctions), used by the "+english" analyzers.
ENGLISH_STOPWORDS = STOPWORDS | frozenset("""
i me my myself we our ours ourselves you your yours yourself yourselves he him
his himself she her hers herself they them their theirs themselves what which
who whom am about against between into through during before after above below
up down out off over under again further once here there when where why how all
any both each few most other some such nor only own same too very can just now
also onto upon via
""".split())

# Lexical analyzers (how text becomes index terms).  The analyzer is stored in
# the index; opening a store with a different analyzer rebuilds the index from
# the stored chunk text (no source files are re-read).
#   plain           lower-case, \w tokens, Locus stop-words (Locus <= 1.1)
#   porter          plain + Porter stemming (locus.memory.stemmer)
#   porter+english  porter + the larger ENGLISH_STOPWORDS list
ANALYZERS = ("plain", "porter", "porter+english")
DEFAULT_ANALYZER = "porter+english"

# BM25 parameters.  FTS5's bm25() hard-codes k1=1.2, b=0.75; the legacy
# backend uses the same values so the two backends agree.
BM25_K1 = 1.2
BM25_B = 0.75

#: Stores with fewer documents than this are "tiny".  At tiny N the FTS5 IDF
#: ``log((N - n + 0.5) / (n + 0.5))`` is zero or negative for almost every
#: term (a term in 1 of 2 chunks scores log(1) = 0), so FTS5 floors it at
#: 1e-6 and exact matches come back with scores like 4e-6 that read as "no
#: match".  Tiny stores use the always-positive Lucene form
#: ``log(1 + (N - n + 0.5) / (n + 0.5))`` instead.  Stores with 3 or more
#: documents keep the FTS5 formula, so their scores and rankings are unchanged.
TINY_CORPUS_DOCS = 3


def bm25_idf(N: int, n: int, tiny: bool = False) -> float:
    """IDF for a term in *n* of *N* chunks (FTS5 form, or Lucene form when *tiny*)."""
    if tiny:
        return math.log(1.0 + (N - n + 0.5) / (n + 0.5))
    idf = math.log((N - n + 0.5) / (n + 0.5))
    return idf if idf > 0 else 1e-6

SCHEMA_VERSION = "2"
BACKENDS = ("fts5", "legacy")

_FTS_TOKENIZER = "ascii tokenchars '_'"


def tokenize(text: str) -> list[str]:
    """Plain tokens: lower-case, \\w runs, Locus stop-words removed, len > 1.

    Unstemmed.  Index terms come from :func:`analyze`, which may stem.
    """
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return [w for w in text.split() if w not in STOPWORDS and len(w) > 1]


def _env_analyzer() -> Optional[str]:
    env = os.environ.get("LOCUS_ANALYZER", "").strip().lower()
    if env and env not in ANALYZERS:
        logger.warning("Ignoring LOCUS_ANALYZER=%r; use one of %s", env, ANALYZERS)
        return None
    return env or None


def analyze(text: str, analyzer: str = "plain") -> list[str]:
    """Index/query terms for *text* under *analyzer* (see ``ANALYZERS``)."""
    if analyzer == "plain":
        return tokenize(text)
    if analyzer not in ANALYZERS:
        raise ValueError(f"Unknown analyzer {analyzer!r}; use one of {ANALYZERS}")
    terms = tokenize(text)
    if analyzer == "porter+english":
        terms = [t for t in terms if t not in ENGLISH_STOPWORDS]
    return [stem(t) for t in terms]


_FTS5_AVAILABLE: Optional[bool] = None


def _env_chunking() -> Optional[dict]:
    raw = os.environ.get("LOCUS_CHUNKING", "").strip()
    if not raw:
        return None
    try:
        return normalize_chunking(json.loads(raw))
    except (ValueError, TypeError) as e:
        raise ValueError(f"Invalid LOCUS_CHUNKING={raw!r}: {e}") from None


SYMLINK_MODES = (False, "inside", True)


def _symlink_mode(value=None):
    """Resolve the symlink policy: argument, else ``LOCUS_FOLLOW_SYMLINKS``, else False."""
    if value is None:
        value = os.environ.get("LOCUS_FOLLOW_SYMLINKS", "").strip().lower() or False
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("0", "false", "no", "off", "none", ""):
            return False
        if v in ("1", "true", "yes", "on", "all"):
            return True
        if v == "inside":
            return "inside"
        raise ValueError(f"follow_symlinks must be one of {SYMLINK_MODES}, got {value!r}")
    if value not in SYMLINK_MODES:
        raise ValueError(f"follow_symlinks must be one of {SYMLINK_MODES}, got {value!r}")
    return value


def iter_index_files(
    root: Path, pattern: str | None = None, follow_symlinks=None, skipped_binary: list | None = None,
) -> list[Path]:
    """
    Files under *root* matching *pattern* that should be indexed, sorted.

    With no *pattern* the default file set is used: every file whose
    extension (case-insensitive) is in :func:`locus.memory.formats.default_extensions`
    (Markdown, text, RST, AsciiDoc, HTML, common code and config; env
    ``LOCUS_INDEX_EXTENSIONS`` overrides it).  Inside virtual-environment,
    tool-cache and editor folders (``.venv``, ``site-packages``,
    ``.mypy_cache``, ``.vscode``, ...) the default set is Markdown only.  An
    explicit *pattern* applies as is.

    Binary files (a NUL byte in the first block) are left out, with or without
    a pattern; pass a list as *skipped_binary* to collect them.

    Tool directories (``.locus``, ``.git``, ...) are skipped.  Symlinks (the
    file itself or any directory between *root* and it) are handled by
    *follow_symlinks* (default ``LOCUS_FOLLOW_SYMLINKS`` or False):

    * ``False`` — skip them, so indexing never reads outside the tree.
    * ``"inside"`` — follow only links that resolve inside *root*.
    * ``True`` — follow every link (the behaviour before 1.2).
    """
    from .formats import MARKDOWN_EXTENSIONS, default_extensions, is_binary
    root = Path(root)
    mode = _symlink_mode(follow_symlinks)
    real_root = root.resolve()
    exts = default_extensions() if pattern is None else None
    out = []
    for f in root.glob("**/*" if pattern is None else pattern):
        if exts is not None and f.suffix.lower() not in exts:
            continue
        if any(ex in f.parts for ex in _EXCLUDE):
            continue
        if (exts is not None and f.suffix.lower() not in MARKDOWN_EXTENSIONS
                and not _DEFAULT_SKIP_DIRS.isdisjoint(f.relative_to(root).parts[:-1])):
            continue
        if mode is not True:
            linked = False
            cur = root
            for part in f.relative_to(root).parts:
                cur = cur / part
                if cur.is_symlink():
                    linked = True
                    break
            if linked:
                if mode is False:
                    logger.debug("Skipping symlink %s (follow_symlinks=False)", f)
                    continue
                try:
                    f.resolve().relative_to(real_root)
                except (ValueError, OSError, RuntimeError):
                    logger.debug("Skipping symlink %s: resolves outside %s", f, root)
                    continue
        if f.is_file():
            if is_binary(f):
                logger.debug("Skipping binary file %s", f)
                if skipped_binary is not None:
                    skipped_binary.append(f)
                continue
            out.append(f)
    return sorted(out)


def fts5_available() -> bool:
    """True if this Python's sqlite3 module was compiled with FTS5."""
    global _FTS5_AVAILABLE
    if _FTS5_AVAILABLE is None:
        try:
            conn = sqlite3.connect(":memory:")
            try:
                conn.execute("CREATE VIRTUAL TABLE _probe USING fts5(x)")
                _FTS5_AVAILABLE = True
            finally:
                conn.close()
        except sqlite3.OperationalError:
            _FTS5_AVAILABLE = False
    return _FTS5_AVAILABLE


def _default_backend() -> str:
    env = os.environ.get("LOCUS_INDEX_BACKEND", "").strip().lower()
    if env in BACKENDS:
        if env == "fts5" and not fts5_available():
            logger.warning("LOCUS_INDEX_BACKEND=fts5 but SQLite lacks FTS5; using legacy")
            return "legacy"
        return env
    return "fts5" if fts5_available() else "legacy"


def _fts_query(terms: Iterable[str]) -> str:
    # Terms come from analyze(): only \w characters, so quoting is safe.
    return " OR ".join(f'"{t}"' for t in terms)


class Corpus:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS chunks (
        id         TEXT PRIMARY KEY,
        doc_path   TEXT NOT NULL,
        content    TEXT NOT NULL,
        start_word INTEGER,
        metadata   TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_chunk_doc ON chunks(doc_path);

    CREATE TABLE IF NOT EXISTS term_index (
        term     TEXT NOT NULL,
        chunk_id TEXT NOT NULL,
        tf       REAL NOT NULL,
        PRIMARY KEY (term, chunk_id)
    );
    CREATE INDEX IF NOT EXISTS idx_term ON term_index(term);

    CREATE TABLE IF NOT EXISTS doc_stats (
        doc_path   TEXT PRIMARY KEY,
        word_count INTEGER,
        checksum   TEXT,
        indexed_at TEXT DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS sections (
        id       TEXT PRIMARY KEY,
        doc_path TEXT NOT NULL,
        ordinal  INTEGER NOT NULL,
        heading  TEXT,
        content  TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_section_doc ON sections(doc_path);

    CREATE TABLE IF NOT EXISTS toc_nodes (
        section_id TEXT PRIMARY KEY,
        doc_path   TEXT NOT NULL,
        ordinal    INTEGER NOT NULL,
        level      INTEGER NOT NULL,
        heading    TEXT,
        path       TEXT NOT NULL,
        parent_id  TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_toc_doc ON toc_nodes(doc_path);

    CREATE TABLE IF NOT EXISTS toc_terms (
        term       TEXT NOT NULL,
        section_id TEXT NOT NULL,
        PRIMARY KEY (term, section_id)
    );
    CREATE INDEX IF NOT EXISTS idx_toc_term ON toc_terms(term);

    CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT
    );
    """

    _FTS_SCHEMA = f"""
    CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(
        body, tokenize="{_FTS_TOKENIZER}"
    );
    CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts_row USING fts5vocab(chunk_fts, row);
    CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts_inst USING fts5vocab(chunk_fts, instance);
    """

    def __init__(
        self,
        store_path: Path,
        section_aware: bool = True,
        backend: Optional[str] = None,
        analyzer: Optional[str] = None,
        chunking: Optional[dict] = None,
        follow_symlinks=None,
        contextual: Optional[bool] = None,
        toc: Optional[bool] = None,
        context_hook=None,
        read_only: bool = False,
    ):
        self.store_path = Path(store_path)
        #: True opens the database with SQLite's ``mode=ro``: nothing is
        #: created, migrated or re-indexed (see :meth:`_open_read_only`).
        self.read_only = bool(read_only)
        #: Symlink policy for directory indexing (see :func:`iter_index_files`).
        self.follow_symlinks = _symlink_mode(follow_symlinks)
        #: Binary files left out by the last :meth:`iter_files` walk.
        self.last_skipped_binary = 0
        if not self.read_only:
            self.store_path.mkdir(parents=True, exist_ok=True)
        self.db_path = str(self.store_path / "corpus.sqlite3")
        self._reuse = threading.local()
        self._section_aware = section_aware
        if chunking is not None:
            self._requested_chunking = normalize_chunking(chunking)
        else:  # read-only uses what the store was built with, so the variable is not even read
            self._requested_chunking = None if self.read_only else _env_chunking()
        self.chunking: dict = dict(CHUNKING_DEFAULTS)
        self._chunker = Chunker(section_aware=section_aware)
        self._N_cache: Optional[int] = None
        self._avgdl_cache: Optional[float] = None
        self._chunk_stats_cache: Optional[tuple[int, float]] = None
        self._requested_backend = backend
        if analyzer is not None and analyzer not in ANALYZERS:
            raise ValueError(f"Unknown analyzer {analyzer!r}; use one of {ANALYZERS}")
        self._requested_analyzer = analyzer or _env_analyzer()
        self.analyzer: str = self._requested_analyzer or DEFAULT_ANALYZER
        self.backend: str = "legacy"
        # None keeps the mode stored with the index (off when the key is absent).
        # Passing False on a store that was built with the option on clears
        # checksums so the next index() rebuilds without it.
        self._contextual_request = contextual
        self._toc_request = toc
        self._context_hook = context_hook
        self.context_hook = context_hook
        self.contextual: bool = False
        self.contextual_mode: str = "off"
        self.toc: bool = False
        #: Bumped on every write; lets in-memory caches detect stale data.
        self.generation: int = 0
        #: False only for a store written by Locus <= 1.6 and opened read-only.
        self._section_lines = True
        if self.read_only:
            self._open_read_only()
        else:
            self._init_db()

    # ------------------------------------------------------------------
    # Schema, backend selection & migration
    # ------------------------------------------------------------------

    def _init_db(self) -> None:
        if self._requested_backend is not None and self._requested_backend not in BACKENDS:
            raise ValueError(f"Unknown index backend {self._requested_backend!r}; use one of {BACKENDS}")
        with sqlite3.connect(self.db_path) as conn:
            conn.executescript(self._SCHEMA)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(doc_stats)").fetchall()}
            if "checksum" not in cols:
                add_column(conn, "doc_stats", "checksum", "TEXT")
            ccols = {row[1] for row in conn.execute("PRAGMA table_info(chunks)").fetchall()}
            if "n_tokens" not in ccols:
                add_column(conn, "chunks", "n_tokens", "INTEGER")
            scols = {row[1] for row in conn.execute("PRAGMA table_info(sections)").fetchall()}
            for col in ("line_start", "line_end"):  # added after 1.6
                if col not in scols:
                    add_column(conn, "sections", col, "INTEGER")
            stored = self._meta_get(conn, "index_backend")
            # Stores written before analyzers existed were indexed "plain".
            meta_analyzer = self._meta_get(conn, "analyzer")
            stored_analyzer = meta_analyzer or "plain"
            has_chunks = conn.execute("SELECT 1 FROM chunks LIMIT 1").fetchone() is not None
            raw_chunking = self._meta_get(conn, "chunking")
            stored_chunking = normalize_chunking(json.loads(raw_chunking)) if raw_chunking else dict(CHUNKING_DEFAULTS)
            # Chunking: an explicit request (argument or LOCUS_CHUNKING) wins;
            # otherwise keep what the store was built with.  A change cannot be
            # applied from stored chunks, so the source files are re-chunked on
            # the next index() (their checksums are cleared here).
            self.chunking = self._requested_chunking or stored_chunking
            if self.chunking != stored_chunking and has_chunks:
                logger.warning("Chunking changed (%s -> %s); re-run index() to re-chunk documents",
                               stored_chunking, self.chunking)
                conn.execute("UPDATE doc_stats SET checksum = NULL")
            self._meta_set(conn, "chunking", json.dumps(self.chunking, sort_keys=True))
            self._apply_overlay(conn, bool(has_chunks))
        self._chunker = Chunker.from_config(self.chunking, section_aware=self._section_aware)

        want = self._requested_backend or _default_backend()
        if want == "fts5" and not fts5_available():
            logger.warning("SQLite FTS5 not available; falling back to legacy index backend")
            want = "legacy"

        if stored is None:
            # New store, or a store written by Locus <= 1.0.0 (legacy term_index).
            current = "legacy" if has_chunks else want
        else:
            current = stored

        if current == "fts5" and not fts5_available():
            # Store was built with FTS5 on another interpreter: rebuild legacy postings.
            logger.warning("Store uses FTS5 but this SQLite lacks it; rebuilding legacy index")
            current = "fts5-unavailable"

        self.backend = want
        if want == "fts5":
            with self._conn() as conn:
                conn.executescript(self._FTS_SCHEMA)
        # Analyzer: an explicit request (argument or LOCUS_ANALYZER) wins; otherwise
        # keep what the store was built with; stores from before analyzers
        # existed (no meta) are upgraded to DEFAULT_ANALYZER.
        if self._requested_analyzer is None and meta_analyzer in ANALYZERS:
            self.analyzer = meta_analyzer
        if (current != want or stored_analyzer != self.analyzer) and has_chunks:
            logger.info("Re-indexing Locus store %s/%s -> %s/%s",
                        current, stored_analyzer, want, self.analyzer)
            self.rebuild_index(backend=want, _from=current)
        with self._conn() as conn:
            self._meta_set(conn, "index_backend", want)
            self._meta_set(conn, "analyzer", self.analyzer)
            self._meta_set(conn, "schema_version", SCHEMA_VERSION)

    def _open_read_only(self) -> None:
        """Adopt the store's own settings, and change nothing.

        Everything :meth:`_init_db` would convert (backend, analyzer, chunking,
        contextual and ToC flags) stays as the store has it, whatever the
        arguments and environment ask for: applying a difference means writing.
        A store that needs a schema upgrade first is refused with the way out.
        """
        if not Path(self.db_path).is_file():
            raise ReadOnlyStoreError(
                f"No Locus store at {self.store_path.parent}, and read-only mode does not create one. "
                "Build it first with: locus --store <store> index <folder>"
            )
        with self._conn() as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            backend = self._meta_get(conn, "index_backend") if "meta" in tables else None
            analyzer = self._meta_get(conn, "analyzer") if "meta" in tables else None
            if backend not in BACKENDS or analyzer not in ANALYZERS or "sections" not in tables:
                raise ReadOnlyStoreError(
                    f"The store at {self.store_path.parent} was written by an older Locus and needs an "
                    "upgrade, which read-only mode does not do. Open it once without read-only, "
                    "for example with: locus --store <store> status"
                )
            if backend == "fts5" and not fts5_available():
                raise ReadOnlyStoreError(
                    "This store uses SQLite FTS5, which this Python's SQLite lacks; read-only mode "
                    "cannot rebuild the index for it."
                )
            raw_chunking = self._meta_get(conn, "chunking")
            self.chunking = normalize_chunking(json.loads(raw_chunking)) if raw_chunking else dict(CHUNKING_DEFAULTS)
            self.contextual_mode = self._meta_get(conn, "contextual") or "off"
            self.contextual = self.contextual_mode != "off"
            self.toc = self._meta_get(conn, "toc") == "1"
            scols = {r[1] for r in conn.execute("PRAGMA table_info(sections)")}
            self._section_lines = {"line_start", "line_end"} <= scols
        self.backend, self.analyzer = backend, analyzer
        self._chunker = Chunker.from_config(self.chunking, section_aware=self._section_aware)

    def reload(self) -> None:
        """Drop cached statistics, and in read-only mode re-read the store's settings.

        For a store another process re-indexed since it was opened.
        """
        if self.read_only:
            self._open_read_only()
        self._invalidate_stats()

    @staticmethod
    def _meta_get(conn: sqlite3.Connection, key: str) -> Optional[str]:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

    def _want_contextual_mode(self) -> Optional[str]:
        """Requested contextual mode, or None to keep whatever the store has."""
        if self._contextual_request is None and self._context_hook is None:
            return None
        enabled = bool(self._contextual_request)
        if self._context_hook is not None and self._contextual_request is not False:
            enabled = True
        if not enabled:
            return "off"
        return "hook" if self._context_hook is not None else "extractive"

    def _apply_overlay(self, conn: sqlite3.Connection, has_chunks: bool) -> None:
        """Persist contextual / ToC index flags.

        A missing meta key means off. When the caller did not request a mode
        (both arguments None), nothing is written, so opening a store to
        retrieve stays read-only. Turning a flag on or off with chunks already
        stored clears checksums; the next ``index()`` rebuilds.
        """
        stored_c = self._meta_get(conn, "contextual")
        want_c = self._want_contextual_mode()
        if want_c is None:
            self.contextual_mode = stored_c or "off"
        else:
            if (stored_c or "off") != want_c and has_chunks:
                logger.warning(
                    "Contextual indexing changed (%s -> %s); re-run index() to rebuild",
                    stored_c or "off", want_c,
                )
                conn.execute("UPDATE doc_stats SET checksum = NULL")
            if stored_c != want_c:
                self._meta_set(conn, "contextual", want_c)
            self.contextual_mode = want_c
        self.contextual = self.contextual_mode != "off"
        self.context_hook = self._context_hook

        stored_t = self._meta_get(conn, "toc")
        if self._toc_request is None:
            self.toc = (stored_t or "0") == "1"
        else:
            want_t = "1" if self._toc_request else "0"
            if (stored_t or "0") != want_t and has_chunks:
                logger.warning("ToC index changed; re-run index() to rebuild the heading tree")
                conn.execute("UPDATE doc_stats SET checksum = NULL")
            if stored_t != want_t:
                self._meta_set(conn, "toc", want_t)
            self.toc = want_t == "1"

    def set_overlay(self, *, contextual: Optional[bool] = None, toc: Optional[bool] = None,
                    context_hook=_UNSET) -> None:
        """Change index-time contextual BM25 / ToC flags on an open store.

        ``context_hook`` is only replaced when it is passed. A hook implies
        ``contextual=True`` unless ``contextual=False`` is passed in the same call.
        """
        if contextual is not None:
            self._contextual_request = bool(contextual)
        if context_hook is not _UNSET:
            if context_hook is not None and not callable(context_hook):
                raise TypeError("context_hook must be callable")
            self._context_hook = context_hook
            if context_hook is not None and contextual is not False:
                self._contextual_request = True
        if toc is not None:
            self._toc_request = bool(toc)
        with self._conn() as conn:
            has_chunks = conn.execute("SELECT 1 FROM chunks LIMIT 1").fetchone() is not None
            self._apply_overlay(conn, bool(has_chunks))
        self._invalidate_stats()

    def analyze(self, text: str) -> list[str]:
        """Terms for *text* under this store's analyzer (use for queries too)."""
        return analyze(text, self.analyzer)

    def rebuild_index(
        self,
        backend: Optional[str] = None,
        _from: Optional[str] = None,
        analyzer: Optional[str] = None,
    ) -> dict:
        """
        Rebuild the lexical index from the stored chunk text.

        Used for automatic migration of pre-1.1 stores and available as an
        explicit clean re-index path (``locus reindex``).  The chunk table is
        the source of truth, so no source files need to be re-read.
        Returns ``{"backend": ..., "chunks": n}``.
        """
        backend = backend or self.backend
        if analyzer is not None:
            if analyzer not in ANALYZERS:
                raise ValueError(f"Unknown analyzer {analyzer!r}; use one of {ANALYZERS}")
            self.analyzer = analyzer
        if backend == "fts5" and not fts5_available():
            raise RuntimeError("SQLite FTS5 is not available in this Python build")
        with self._conn() as conn:
            if backend == "fts5":
                conn.executescript(self._FTS_SCHEMA)
                conn.execute("DELETE FROM chunk_fts")
            else:
                conn.execute("DELETE FROM term_index")
            n = 0
            cur = conn.execute("SELECT rowid, id, content, metadata FROM chunks ORDER BY rowid")
            batch_fts: list[tuple[int, str]] = []
            batch_terms: list[tuple[str, str, float]] = []
            batch_len: list[tuple[int, int]] = []
            for rowid, cid, content, metadata in cur.fetchall():
                try:
                    meta = json.loads(metadata or "{}")
                except (TypeError, ValueError):
                    meta = {}
                terms = self.analyze(self._indexed_text(content, meta))
                batch_len.append((len(terms), rowid))
                if backend == "fts5":
                    batch_fts.append((rowid, " ".join(terms)))
                else:
                    batch_terms.extend(self._term_rows(cid, terms))
                n += 1
            conn.executemany("UPDATE chunks SET n_tokens = ? WHERE rowid = ?", batch_len)
            if backend == "fts5":
                conn.executemany("INSERT INTO chunk_fts(rowid, body) VALUES (?, ?)", batch_fts)
                # Legacy postings are superseded; drop them to reclaim space.
                conn.execute("DELETE FROM term_index")
            else:
                conn.executemany(
                    "INSERT OR REPLACE INTO term_index (term, chunk_id, tf) VALUES (?, ?, ?)",
                    batch_terms,
                )
                try:
                    conn.execute("DELETE FROM chunk_fts")
                except sqlite3.OperationalError:
                    pass  # no FTS5 table / module
            self._meta_set(conn, "index_backend", backend)
            self._meta_set(conn, "analyzer", self.analyzer)
        self.backend = backend
        self._invalidate_stats()
        return {"backend": backend, "analyzer": self.analyzer, "chunks": n, "migrated_from": _from}

    def _conn(self) -> sqlite3.Connection:
        return connect(self.db_path, self.read_only)

    def __getstate__(self) -> dict:
        # The per-thread connection slot cannot be pickled or deep-copied and
        # means nothing in a copy: a copy starts with no connection held.
        state = self.__dict__.copy()
        state.pop("_reuse", None)
        return state

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        self._reuse = threading.local()

    def _read_conn(self) -> sqlite3.Connection:
        """Connection for a read: the one :meth:`reuse_connection` holds for this
        thread, else a new one."""
        return getattr(self._reuse, "conn", None) or self._conn()

    @contextmanager
    def reuse_connection(self):
        """Serve this thread's point lookups from one connection for the block.

        Each lookup otherwise opens its own connection, which is most of the
        cost of a burst of small reads.  The connection is thread-local, so
        concurrent callers never share one, and only read methods opt in:
        paths that set pragmas on or close their connection keep ``_conn()``.
        Re-entrant.
        """
        if getattr(self._reuse, "conn", None) is not None:
            yield
            return
        conn = self._conn()
        self._reuse.conn = conn
        try:
            yield
        finally:
            self._reuse.conn = None
            conn.close()

    def _invalidate_stats(self) -> None:
        self.generation += 1
        self._N_cache = None
        self._avgdl_cache = None
        self._chunk_stats_cache = None

    # ------------------------------------------------------------------
    # Indexing
    # ------------------------------------------------------------------

    @staticmethod
    def _file_checksum(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _stored_checksum(self, doc_path: str, conn: sqlite3.Connection | None = None) -> Optional[str]:
        if conn is None:
            with self._conn() as c:
                return self._stored_checksum(doc_path, c)
        row = conn.execute(
            "SELECT checksum FROM doc_stats WHERE doc_path = ?", (doc_path,)
        ).fetchone()
        return row[0] if row else None

    def add_file(self, path: Path, base_path: Path = None, force: bool = False) -> int:
        """
        Index a file. Returns number of chunks added.
        Skips unchanged files (checksum dedup) unless force=True.
        """
        with self._conn() as conn:
            added = self._add_file(conn, Path(path), base_path=base_path, force=force)
        self._invalidate_stats()
        return added

    def _add_file(
        self,
        conn: sqlite3.Connection,
        path: Path,
        base_path: Path | None = None,
        force: bool = False,
    ) -> int:
        try:
            raw = path.read_bytes()
        except OSError as e:
            logger.warning("Could not read %s: %s", path, e)
            return 0
        chunks, sections = self._chunker.chunk_file_with_sections(path, base_path=base_path, raw=raw)
        if not chunks:
            return 0
        # Hash the bytes that were chunked, not the file again: citations say
        # which version of the file the indexed text came from.
        checksum = hashlib.sha256(raw).hexdigest()
        return self._store_doc(conn, chunks[0].doc_path, chunks, sections, checksum, force)

    def add_text(self, text: str, doc_id: str, force: bool = False) -> int:
        """Index *text* as the document *doc_id* (no file is read or written).

        The extension of *doc_id* picks the conversion, as for files (see
        :func:`locus.memory.formats.convert_text`).  Unchanged text is skipped
        (checksum dedup) unless *force*; changed text replaces the document.
        Returns the number of chunks added.
        """
        from .formats import convert_text
        doc = convert_text(text, Path(doc_id).suffix)
        chunks, sections = self._chunker.chunk_text_with_sections(
            doc.text, source=doc_id, markdown=doc.markdown, lines=doc.lines)
        checksum = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
        with self._conn() as conn:
            if not chunks:
                # Empty or too-short text: drop an earlier version instead of keeping stale chunks.
                self._remove_doc_conn(conn, doc_id)
                added = 0
            else:
                added = self._store_doc(conn, doc_id, chunks, sections, checksum, force)
        self._invalidate_stats()
        return added

    def _store_doc(
        self, conn: sqlite3.Connection, doc_id: str, chunks: list, sections: list,
        checksum: Optional[str], force: bool,
    ) -> int:
        if not force and checksum is not None and checksum == self._stored_checksum(doc_id, conn):
            self._backfill_lines(conn, doc_id, chunks, sections)
            return 0

        self._remove_doc_conn(conn, doc_id)
        # Chunk ids hash (source, section); a repeated heading yields a repeated
        # id.  Keep the last occurrence (same as the old INSERT OR REPLACE).
        unique: dict[str, Chunk] = {}
        for chunk in chunks:
            unique.pop(chunk.id, None)
            unique[chunk.id] = chunk
        if self.contextual:
            self._apply_context(list(unique.values()), sections)
        for chunk in unique.values():
            self._store_chunk_conn(conn, chunk)
        if self.toc:
            self._store_toc(conn, sections)
        conn.executemany(
            "INSERT OR REPLACE INTO sections (id, doc_path, ordinal, heading, content, line_start, line_end) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(sec.id, sec.doc_path, sec.ordinal, sec.heading, sec.content, *(sec.lines or (None, None)))
             for sec in sections],
        )

        word_count = sum(len(c.content.split()) for c in unique.values())
        conn.execute(
            "INSERT OR REPLACE INTO doc_stats (doc_path, word_count, checksum) VALUES (?, ?, ?)",
            (doc_id, word_count, checksum),
        )
        return len(unique)

    def _backfill_lines(
        self, conn: sqlite3.Connection, doc_id: str, chunks: list[Chunk], sections: list[Section],
    ) -> None:
        """Add source lines to an unchanged document that was indexed by Locus <= 1.6.

        Only the line numbers are written, and only where the stored text is
        the text just chunked: ids, postings and extracted triples stay as they
        are, so an upgrade needs one normal ``index`` run and not a rebuild.
        """
        first = conn.execute("SELECT metadata FROM chunks WHERE doc_path = ? LIMIT 1", (doc_id,)).fetchone()
        if first is None or "lines" in json.loads(first[0] or "{}"):
            return
        fresh = {c.id: c for c in chunks}
        rows = conn.execute(
            "SELECT rowid, id, content, metadata FROM chunks WHERE doc_path = ?", (doc_id,)
        ).fetchall()
        for rowid, cid, content, metadata in rows:
            chunk = fresh.get(cid)
            same = chunk is not None and chunk.content == content
            meta = json.loads(metadata or "{}")
            meta["lines"] = chunk.metadata.get("lines") if same else None
            conn.execute("UPDATE chunks SET metadata = ? WHERE rowid = ?",
                         (json.dumps(meta, sort_keys=True), rowid))
        conn.executemany(
            "UPDATE sections SET line_start = ?, line_end = ? WHERE id = ? AND content = ?",
            [(*sec.lines, sec.id, sec.content) for sec in sections if sec.lines],
        )

    def iter_files(self, path: Path, pattern: str | None = None, follow_symlinks=None) -> list[Path]:
        """Files under *path* matching *pattern*, or the default file set (see :func:`iter_index_files`).

        Sets :attr:`last_skipped_binary` to the number of binary files left out.
        """
        skipped: list[Path] = []
        files = iter_index_files(Path(path), pattern,
                                 self.follow_symlinks if follow_symlinks is None else follow_symlinks,
                                 skipped_binary=skipped)
        self.last_skipped_binary = len(skipped)
        return files

    def add_directory(self, path: Path, pattern: str | None = None) -> int:
        total, _ = self.add_directory_changed(path, pattern=pattern)
        return total

    def add_directory_changed(
        self, path: Path, pattern: str | None = None, batch_size: int = 500,
    ) -> tuple[int, list[Path]]:
        """Index a directory; return (chunks added, files that changed)."""
        path = Path(path)
        total = 0
        changed: list[Path] = []
        conn = self._conn()
        try:
            conn.execute("PRAGMA synchronous = NORMAL")
            pending = 0
            for f in self.iter_files(path, pattern):
                n = self._add_file(conn, f, base_path=path)
                if n:
                    total += n
                    changed.append(f)
                    pending += 1
                if pending >= batch_size:
                    conn.commit()
                    pending = 0
            conn.commit()
        finally:
            conn.close()
        self._invalidate_stats()
        return total, changed

    def remove_file(self, doc_path: str) -> int:
        with self._conn() as conn:
            n = self._remove_doc_conn(conn, doc_path)
        self._invalidate_stats()
        return n

    def _remove_doc(self, doc_path: str) -> int:  # backwards-compatible alias
        return self.remove_file(doc_path)

    def _remove_doc_conn(self, conn: sqlite3.Connection, doc_path: str) -> int:
        rows = conn.execute(
            "SELECT rowid, id FROM chunks WHERE doc_path = ?", (doc_path,)
        ).fetchall()
        conn.execute("DELETE FROM doc_stats WHERE doc_path = ?", (doc_path,))
        conn.execute("DELETE FROM sections WHERE doc_path = ?", (doc_path,))
        conn.execute(
            "DELETE FROM toc_terms WHERE section_id IN (SELECT section_id FROM toc_nodes WHERE doc_path = ?)",
            (doc_path,),
        )
        conn.execute("DELETE FROM toc_nodes WHERE doc_path = ?", (doc_path,))
        if not rows:
            return 0
        if self.backend == "fts5":
            conn.executemany("DELETE FROM chunk_fts WHERE rowid = ?", [(r[0],) for r in rows])
        else:
            conn.executemany("DELETE FROM term_index WHERE chunk_id = ?", [(r[1],) for r in rows])
        conn.execute("DELETE FROM chunks WHERE doc_path = ?", (doc_path,))
        return len(rows)

    @staticmethod
    def _term_rows(chunk_id: str, terms: list[str]) -> list[tuple[str, str, float]]:
        freq: dict[str, int] = {}
        for t in terms:
            freq[t] = freq.get(t, 0) + 1
        total = len(terms)
        # tf stored normalised (count / chunk length), as in Locus <= 1.0.0
        return [(t, chunk_id, c / total) for t, c in sorted(freq.items())]

    @staticmethod
    def _indexed_text(content: str, metadata: dict | None = None) -> str:
        """Text that goes into the lexical index.

        With contextual BM25 the extractive (or hook) prefix is part of the
        indexed text and is not part of ``chunk.content``.
        """
        prefix = (metadata or {}).get("context") or ""
        if prefix:
            return f"{prefix}\n{content}"
        return content

    def _apply_context(self, chunks: list[Chunk], sections: list[Section]) -> None:
        """Set ``metadata['context']`` on each chunk. Stored content is unchanged."""
        # Imported here so corpus can load without initialising the retrieval package.
        from ..retrieval.context import (
            ChunkContext, clean_context, document_title, extractive_context, iso_date,
        )
        by_id = {s.id: s for s in sections}
        for chunk in chunks:
            sec = by_id.get(chunk.metadata.get("parent_id"))
            info = ChunkContext(
                doc_path=chunk.doc_path,
                title=document_title(chunk.doc_path, chunk.metadata.get("frontmatter") or {}),
                heading_path=sec.path if sec else "",
                date=iso_date(chunk.metadata.get("date")),
                content=chunk.content,
            )
            prefix = extractive_context(info)
            if self.context_hook is not None:
                try:
                    extra = clean_context(self.context_hook(info) or "")
                except Exception:
                    logger.warning(
                        "context hook failed for %s; keeping the extractive prefix",
                        chunk.doc_path, exc_info=True,
                    )
                    extra = ""
                if extra and extra not in prefix:
                    prefix = clean_context(f"{prefix} {extra}".strip(), limit=600)
            if prefix:
                chunk.metadata["context"] = prefix

    def _store_toc(self, conn: sqlite3.Connection, sections: list[Section]) -> None:
        rows = []
        term_rows = []
        for sec in sections:
            if not sec.path:
                continue
            rows.append((sec.id, sec.doc_path, sec.ordinal, sec.level, sec.heading, sec.path, sec.parent_id or ""))
            for term in dict.fromkeys(self.analyze(sec.path)):
                term_rows.append((term, sec.id))
        if rows:
            conn.executemany(
                "INSERT OR REPLACE INTO toc_nodes "
                "(section_id, doc_path, ordinal, level, heading, path, parent_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        if term_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO toc_terms (term, section_id) VALUES (?, ?)",
                term_rows,
            )

    def _store_chunk_conn(self, conn: sqlite3.Connection, chunk: Chunk) -> None:
        terms = self.analyze(self._indexed_text(chunk.content, chunk.metadata))
        cur = conn.execute(
            "INSERT OR REPLACE INTO chunks (id, doc_path, content, start_word, metadata, n_tokens) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (chunk.id, chunk.doc_path, chunk.content, chunk.start_word,
             json.dumps(chunk.metadata, sort_keys=True), len(terms)),
        )
        if not terms:
            return
        if self.backend == "fts5":
            conn.execute(
                "INSERT INTO chunk_fts(rowid, body) VALUES (?, ?)",
                (cur.lastrowid, " ".join(terms)),
            )
        else:
            conn.executemany(
                "INSERT OR REPLACE INTO term_index (term, chunk_id, tf) VALUES (?, ?, ?)",
                self._term_rows(chunk.id, terms),
            )

    def _store_chunk(self, chunk: Chunk) -> None:  # kept for API compatibility
        with self._conn() as conn:
            self._store_chunk_conn(conn, chunk)
        self._invalidate_stats()

    # ------------------------------------------------------------------
    # BM25 search
    # ------------------------------------------------------------------

    def search_bm25(
        self, terms: list[str], limit: int = 10, section_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        """
        Rank chunks for the (already analysed, see :meth:`analyze`) query
        *terms* with BM25.

        *section_ids* restricts the ranking to chunks whose parent section is
        in that set (ToC-constrained retrieval). ``None`` searches the whole
        index, which is the default path. An empty list matches nothing.

        Returns ``[(chunk_id, score), ...]`` sorted by score descending, ties
        broken by index order (chunk rowid; files are indexed in sorted path
        order).  Read-only and deterministic.
        """
        if not terms or limit <= 0:
            return []
        if section_ids is not None and not section_ids:
            return []
        if self.backend == "fts5":
            if self.is_tiny():
                return self._search_fts5_tiny(terms, limit, section_ids)
            return self._search_fts5(terms, limit, section_ids)
        return self._search_legacy(terms, limit, section_ids)

    def is_tiny(self) -> bool:
        """True when the store has fewer than :data:`TINY_CORPUS_DOCS` documents."""
        return self.doc_count() < TINY_CORPUS_DOCS

    def _search_fts5_tiny(
        self, terms: list[str], limit: int, section_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        """FTS5 match set rescored with the tiny-store IDF (see :data:`TINY_CORPUS_DOCS`).

        A tiny store has only a handful of chunks, so every match is fetched
        and rescored with :meth:`score_terms`; ties keep index order.
        """
        n = max(limit, self.chunk_count())
        ranked = self._search_fts5(terms, n, section_ids)
        if not ranked:
            return []
        per_term = self.score_terms(terms, [cid for cid, _ in ranked])
        total: dict[str, float] = {}
        # Sum over the query as written, repeats included: FTS5 and the legacy
        # backend both count a repeated query term once per occurrence.
        for t in terms:
            for cid, v in per_term.get(t, {}).items():
                total[cid] = total.get(cid, 0.0) + v
        order = self.chunk_order([cid for cid, _ in ranked])
        rescored = [(cid, total.get(cid, sc)) for cid, sc in ranked]
        rescored.sort(key=lambda x: (-x[1], order.get(x[0], 0)))
        return rescored[:limit]

    _FTS_TOPK = (
        "SELECT rowid, -bm25(chunk_fts) AS s FROM chunk_fts "
        "WHERE chunk_fts MATCH ? ORDER BY s DESC, rowid LIMIT ?"
    )

    def _fill_section_filter(self, conn: sqlite3.Connection, section_ids: list[str]) -> None:
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS _sec (id TEXT PRIMARY KEY)")
        conn.execute("DELETE FROM _sec")
        conn.executemany("INSERT OR IGNORE INTO _sec (id) VALUES (?)", [(s,) for s in section_ids])

    def _search_fts5(
        self, terms: list[str], limit: int, section_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        """Top-*limit* chunks by FTS5 ``bm25()``; ties broken by index order (rowid)."""
        with self._conn() as conn:
            if section_ids is None:
                rows = conn.execute(self._FTS_TOPK, (_fts_query(terms), limit)).fetchall()
            else:
                self._fill_section_filter(conn, section_ids)
                rows = conn.execute(
                    "SELECT chunk_fts.rowid, -bm25(chunk_fts) AS s FROM chunk_fts "
                    "WHERE chunk_fts MATCH ? AND rowid IN ("
                    "  SELECT c.rowid FROM chunks c "
                    "  JOIN _sec s ON s.id = json_extract(c.metadata, '$.parent_id')"
                    ") ORDER BY s DESC, chunk_fts.rowid LIMIT ?",
                    (_fts_query(terms), limit),
                ).fetchall()
            if not rows:
                return []
            ph = ",".join("?" * len(rows))
            ids = dict(conn.execute(
                f"SELECT rowid, id FROM chunks WHERE rowid IN ({ph})", [r[0] for r in rows]
            ).fetchall())
        return [(ids[r[0]], float(r[1])) for r in rows if r[0] in ids]

    def _chunk_stats(self, conn: sqlite3.Connection) -> tuple[int, float]:
        if self._chunk_stats_cache is None:
            missing = conn.execute(
                "SELECT rowid, content FROM chunks WHERE n_tokens IS NULL"
            ).fetchall()
            if missing and self.read_only:
                # Cannot store the counts here; work them out for this process.
                sizes = [r[0] for r in conn.execute("SELECT n_tokens FROM chunks WHERE n_tokens > 0")]
                sizes += [n for n in (len(self.analyze(c)) for _, c in missing) if n]
                self._chunk_stats_cache = (len(sizes), sum(sizes) / len(sizes) if sizes else 0.0)
                return self._chunk_stats_cache
            if missing:
                conn.executemany(
                    "UPDATE chunks SET n_tokens = ? WHERE rowid = ?",
                    [(len(self.analyze(c)), r) for r, c in missing],
                )
                conn.commit()
            n, avg = conn.execute(
                "SELECT COUNT(*), AVG(n_tokens) FROM chunks WHERE n_tokens > 0"
            ).fetchone()
            self._chunk_stats_cache = (n or 0, float(avg or 0.0))
        return self._chunk_stats_cache

    def _chunks_in_sections(self, conn: sqlite3.Connection, section_ids: list[str]) -> set[str]:
        self._fill_section_filter(conn, section_ids)
        return {
            r[0] for r in conn.execute(
                "SELECT c.id FROM chunks c "
                "JOIN _sec s ON s.id = json_extract(c.metadata, '$.parent_id')"
            )
        }

    def _search_legacy(
        self, terms: list[str], limit: int, section_ids: list[str] | None = None,
    ) -> list[tuple[str, float]]:
        tiny = self.is_tiny()
        with self._conn() as conn:
            N, avgdl = self._chunk_stats(conn)
            if N == 0 or avgdl == 0:
                return []
            allowed = self._chunks_in_sections(conn, section_ids) if section_ids is not None else None
            if allowed is not None and not allowed:
                return []
            scores: dict[str, float] = {}
            order: dict[str, int] = {}
            for term in terms:
                rows = conn.execute(
                    "SELECT t.chunk_id, t.tf, c.n_tokens, c.rowid FROM term_index t "
                    "JOIN chunks c ON c.id = t.chunk_id WHERE t.term = ?",
                    (term,),
                ).fetchall()
                if not rows:
                    continue
                n = len(rows)
                idf = bm25_idf(N, n, tiny)
                for cid, tf_norm, dl, rowid in rows:
                    if allowed is not None and cid not in allowed:
                        continue
                    order[cid] = rowid
                    dl = dl or 0
                    tf = round(tf_norm * dl) if dl else 1
                    denom = tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl)
                    scores[cid] = scores.get(cid, 0.0) + idf * tf * (BM25_K1 + 1) / denom
        ranked = sorted(scores.items(), key=lambda x: (-x[1], order[x[0]]))
        return ranked[:limit]

    def toc_term_stats(self, terms: list[str]) -> tuple[dict[str, int], int]:
        """``({term: section count}, total heading nodes)`` for *terms*."""
        terms = list(dict.fromkeys(terms))
        if not terms:
            return {}, 0
        with self._conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM toc_nodes").fetchone()[0] or 0
            if not total:
                return {}, 0
            ph = ",".join("?" * len(terms))
            df = {
                r[0]: r[1] for r in conn.execute(
                    f"SELECT term, COUNT(*) FROM toc_terms WHERE term IN ({ph}) GROUP BY term",
                    terms,
                )
            }
        return df, int(total)

    def toc_scope(self, terms: list[str], doc_cap: int = 50) -> list[tuple]:
        """Heading-tree nodes for documents whose path contains any of *terms*.

        Each row is ``(section_id, doc_path, ordinal, level, heading, path,
        parent_id, frozenset[str])``. Empty when the store has no ToC or
        nothing matches. At most *doc_cap* documents, the ones that share the
        most distinct query terms, ties broken by path.
        """
        terms = list(dict.fromkeys(terms))
        if not terms or doc_cap < 1:
            return []
        with self._conn() as conn:
            if conn.execute("SELECT 1 FROM toc_nodes LIMIT 1").fetchone() is None:
                return []
            ph = ",".join("?" * len(terms))
            docs = [r[0] for r in conn.execute(
                f"SELECT n.doc_path, COUNT(DISTINCT t.term) AS c "
                f"FROM toc_terms t JOIN toc_nodes n ON n.section_id = t.section_id "
                f"WHERE t.term IN ({ph}) "
                f"GROUP BY n.doc_path ORDER BY c DESC, n.doc_path LIMIT ?",
                [*terms, doc_cap],
            ).fetchall()]
            if not docs:
                return []
            ph2 = ",".join("?" * len(docs))
            node_rows = conn.execute(
                f"SELECT section_id, doc_path, ordinal, level, heading, path, parent_id "
                f"FROM toc_nodes WHERE doc_path IN ({ph2}) ORDER BY doc_path, ordinal",
                docs,
            ).fetchall()
            termmap: dict[str, set[str]] = {r[0]: set() for r in node_rows}
            ids = list(termmap)
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                ph3 = ",".join("?" * len(part))
                for sid, term in conn.execute(
                    f"SELECT section_id, term FROM toc_terms WHERE section_id IN ({ph3})", part
                ):
                    termmap[sid].add(term)
        return [(*row, frozenset(termmap.get(row[0], ()))) for row in node_rows]

    # ------------------------------------------------------------------
    # Retrieval helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_chunk(row: tuple) -> Chunk:
        return Chunk(
            id=row[0], doc_path=row[1], content=row[2],
            start_word=row[3], metadata=json.loads(row[4] or "{}"),
        )

    def get_chunk(self, chunk_id: str) -> Optional[Chunk]:
        with self._read_conn() as conn:
            row = conn.execute(
                "SELECT id, doc_path, content, start_word, metadata "
                "FROM chunks WHERE id = ?",
                (chunk_id,),
            ).fetchone()
        return self._row_to_chunk(row) if row else None

    def get_chunks_batch(self, chunk_ids: list[str]) -> dict[str, Chunk]:
        """Fetch multiple chunks in a single query."""
        if not chunk_ids:
            return {}
        out: dict[str, Chunk] = {}
        ids = list(chunk_ids)
        with self._conn() as conn:
            for i in range(0, len(ids), 900):
                part = ids[i:i + 900]
                ph = ",".join("?" * len(part))
                for r in conn.execute(
                    f"SELECT id, doc_path, content, start_word, metadata "
                    f"FROM chunks WHERE id IN ({ph})",
                    part,
                ).fetchall():
                    out[r[0]] = self._row_to_chunk(r)
        return out

    def get_chunks_for_doc(self, doc_path: str) -> list[Chunk]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, doc_path, content, start_word, metadata "
                "FROM chunks WHERE doc_path = ? ORDER BY start_word, rowid",
                (doc_path,),
            ).fetchall()
        return [self._row_to_chunk(r) for r in rows]

    def first_chunks(self, doc_paths: list[str]) -> dict[str, Chunk]:
        """First chunk (by position) of each document, in one query."""
        if not doc_paths:
            return {}
        out: dict[str, Chunk] = {}
        paths = list(dict.fromkeys(doc_paths))
        with self._conn() as conn:
            for i in range(0, len(paths), 900):
                part = paths[i:i + 900]
                ph = ",".join("?" * len(part))
                for r in conn.execute(
                    f"SELECT id, doc_path, content, start_word, metadata FROM chunks "
                    f"WHERE doc_path IN ({ph}) ORDER BY doc_path, start_word, rowid",
                    part,
                ).fetchall():
                    if r[1] not in out:
                        out[r[1]] = self._row_to_chunk(r)
        return out

    def get_sections(self, section_ids: list[str]) -> dict[str, Section]:
        """Parent sections by id (see :class:`~locus.memory.chunker.Section`)."""
        out: dict[str, Section] = {}
        ids = list(dict.fromkeys(section_ids))
        with self._conn() as conn:
            for i in range(0, len(ids), 900):
                part = ids[i:i + 900]
                ph = ",".join("?" * len(part))
                for r in conn.execute(
                    f"SELECT id, doc_path, ordinal, heading, content FROM sections WHERE id IN ({ph})", part
                ).fetchall():
                    out[r[0]] = Section(*r)
        return out

    def doc_sections(self, doc_paths: list[str]) -> dict[str, list[Section]]:
        """All sections of each document, in document order."""
        out: dict[str, list[Section]] = {}
        paths = list(dict.fromkeys(doc_paths))
        with self._conn() as conn:
            for i in range(0, len(paths), 900):
                part = paths[i:i + 900]
                ph = ",".join("?" * len(part))
                for r in conn.execute(
                    f"SELECT id, doc_path, ordinal, heading, content FROM sections "
                    f"WHERE doc_path IN ({ph}) ORDER BY doc_path, ordinal", part
                ).fetchall():
                    out.setdefault(r[1], []).append(Section(*r))
        return out

    def score_terms(self, terms: list[str], chunk_ids: list[str]) -> dict[str, dict[str, float]]:
        """
        Per-term BM25 contribution for each of *chunk_ids*:
        ``{term: {chunk_id: score}}`` (chunks without the term are absent).

        Uses the same formula and corpus statistics as :meth:`search_bm25`, so
        summing a chunk's per-term scores reproduces its query score.  Used by
        weighted (e.g. RM3-expanded) queries, which FTS5 cannot express.
        """
        terms = list(dict.fromkeys(terms))
        ids = list(dict.fromkeys(chunk_ids))
        if not terms or not ids:
            return {}
        out: dict[str, dict[str, float]] = {}
        tiny = self.is_tiny()
        with self._conn() as conn:
            rowid_of: dict[int, str] = {}
            for i in range(0, len(ids), 900):
                part = ids[i:i + 900]
                ph = ",".join("?" * len(part))
                for rowid, cid in conn.execute(f"SELECT rowid, id FROM chunks WHERE id IN ({ph})", part):
                    rowid_of[rowid] = cid
            if not rowid_of:
                return {}
            if self.backend == "fts5":
                # Same formula and statistics as FTS5's bm25(), computed from the
                # candidates' stored term streams: one query for all candidates
                # instead of one MATCH per term (which scans whole posting lists).
                N, avgdl = self._chunk_stats(conn)
                if N == 0 or avgdl == 0:
                    return {}
                idf: dict[str, float] = {}
                for t in terms:
                    row = conn.execute("SELECT doc FROM chunk_fts_row WHERE term = ?", (t,)).fetchone()
                    if row and row[0]:
                        idf[t] = bm25_idf(N, row[0], tiny)
                if not idf:
                    return {}
                rowids = sorted(rowid_of)
                for i in range(0, len(rowids), 900):
                    part = rowids[i:i + 900]
                    ph = ",".join("?" * len(part))
                    for rowid, body in conn.execute(
                        f"SELECT rowid, body FROM chunk_fts WHERE rowid IN ({ph})", part
                    ).fetchall():
                        toks = body.split()
                        dl = len(toks)
                        if not dl:
                            continue
                        tf: dict[str, int] = {}
                        for w in toks:
                            if w in idf:
                                tf[w] = tf.get(w, 0) + 1
                        norm = BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl)
                        for t, c in tf.items():
                            out.setdefault(t, {})[rowid_of[rowid]] = idf[t] * c * (BM25_K1 + 1) / (c + norm)
                return out
            N, avgdl = self._chunk_stats(conn)
            if N == 0 or avgdl == 0:
                return {}
            wanted = set(rowid_of.values())
            for t in terms:
                rows = conn.execute(
                    "SELECT t.chunk_id, t.tf, c.n_tokens FROM term_index t "
                    "JOIN chunks c ON c.id = t.chunk_id WHERE t.term = ?", (t,),
                ).fetchall()
                if not rows:
                    continue
                n = len(rows)
                idf = bm25_idf(N, n, tiny)
                scores: dict[str, float] = {}
                for cid, tf_norm, dl in rows:
                    if cid not in wanted:
                        continue
                    dl = dl or 0
                    tf = round(tf_norm * dl) if dl else 1
                    scores[cid] = idf * tf * (BM25_K1 + 1) / (tf + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl))
                if scores:
                    out[t] = scores
        return out

    def chunk_order(self, chunk_ids: list[str]) -> dict[str, int]:
        """Index order (rowid) of each chunk, for deterministic tie-breaking."""
        out: dict[str, int] = {}
        ids = list(dict.fromkeys(chunk_ids))
        with self._conn() as conn:
            for i in range(0, len(ids), 900):
                part = ids[i:i + 900]
                ph = ",".join("?" * len(part))
                out.update({cid: r for r, cid in conn.execute(
                    f"SELECT rowid, id FROM chunks WHERE id IN ({ph})", part)})
        return out

    def doc_frontmatter(self, doc_paths: list[str]) -> dict[str, dict]:
        """Frontmatter of each document (from its first chunk), cached per write generation."""
        cache = getattr(self, "_fm_cache", None)
        if cache is None or cache[0] != self.generation:
            cache = (self.generation, {})
            self._fm_cache = cache
        store = cache[1]
        missing = [p for p in dict.fromkeys(doc_paths) if p not in store]
        if missing:
            for p, ch in self.first_chunks(missing).items():
                store[p] = dict(ch.metadata.get("frontmatter") or {})
            for p in missing:
                store.setdefault(p, {})
        return {p: store[p] for p in doc_paths}

    def supersedes_index(self) -> dict[str, list[dict]]:
        """``{superseded doc_path: [frontmatter of each doc that supersedes it]}`` (cached).

        Built from every document's ``supersedes`` frontmatter field (a doc
        path, or several separated by commas).
        """
        cache = getattr(self, "_sup_cache", None)
        if cache is not None and cache[0] == self.generation:
            return cache[1]
        index: dict[str, list[dict]] = {}
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT doc_path, metadata FROM chunks ORDER BY doc_path, start_word, rowid"
            ).fetchall()
        seen: set[str] = set()
        for doc_path, meta in rows:
            if doc_path in seen:
                continue
            seen.add(doc_path)
            try:
                fm = json.loads(meta or "{}").get("frontmatter") or {}
            except ValueError:
                fm = {}
            for target in str(fm.get("supersedes") or "").split(","):
                target = target.strip().strip("'\"")
                if target:
                    index.setdefault(target, []).append(fm)
        self._sup_cache = (self.generation, index)
        return index

    def iter_chunk_links(self):
        """Yield the ``links`` metadata list of every chunk (one query)."""
        with self._conn() as conn:
            rows = conn.execute("SELECT metadata FROM chunks ORDER BY doc_path, rowid").fetchall()
        for (meta,) in rows:
            try:
                links = json.loads(meta or "{}").get("links", [])
            except ValueError:
                links = []
            if links:
                yield links

    def index_term(self, word: str) -> str:
        """The index term for a single *word* under this store's analyzer."""
        w = word.lower()
        return w if self.analyzer == "plain" else stem(w)

    def get_posting_list(self, term: str) -> dict[str, float]:
        """``{chunk_id: normalised tf}`` for every chunk containing *term*.

        *term* is a plain word; it is mapped to its index term (e.g. stemmed).
        """
        return self._posting_list(self.index_term(term))

    def chunks_containing(self, term: str, chunk_ids: list[str]) -> set[str]:
        """Which of *chunk_ids* contain the already-analysed index *term*.

        Asks the index only about the given chunks.  Reading the term's whole
        posting list to answer this costs time and memory in proportion to the
        corpus, and returns one row per posting: with several threads doing
        that at once the interpreter lock changes hands on every row and
        throughput falls below that of a single thread.
        """
        if not chunk_ids:
            return set()
        found: set[str] = set()
        with self._read_conn() as conn:
            for i in range(0, len(chunk_ids), 500):
                part = chunk_ids[i:i + 500]
                ph = ",".join("?" * len(part))
                if self.backend == "fts5":
                    rows = conn.execute(
                        f"SELECT c.id FROM chunks c WHERE c.id IN ({ph}) AND c.rowid IN "
                        "(SELECT rowid FROM chunk_fts WHERE chunk_fts MATCH ?)",
                        [*part, _fts_query([term])],
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT chunk_id FROM term_index WHERE term = ? AND chunk_id IN ({ph})",
                        [term, *part],
                    ).fetchall()
                found.update(r[0] for r in rows)
        return found

    def _posting_list(self, term: str) -> dict[str, float]:
        """Posting list for an already-analysed index *term*."""
        if self.backend == "fts5":
            with self._read_conn() as conn:
                rows = conn.execute(
                    "SELECT c.id, COUNT(*), c.n_tokens FROM chunk_fts_inst v "
                    "JOIN chunks c ON c.rowid = v.doc WHERE v.term = ? "
                    "GROUP BY v.doc ORDER BY c.id",
                    (term,),
                ).fetchall()
            return {r[0]: (r[1] / r[2] if r[2] else 0.0) for r in rows}
        with self._read_conn() as conn:
            rows = conn.execute(
                "SELECT chunk_id, tf FROM term_index WHERE term = ? ORDER BY chunk_id", (term,)
            ).fetchall()
        return {r[0]: r[1] for r in rows}

    def term_chunk_frequency(self, term: str) -> int:
        """Number of chunks containing *term* (document frequency)."""
        term = self.index_term(term)
        with self._conn() as conn:
            if self.backend == "fts5":
                row = conn.execute("SELECT doc FROM chunk_fts_row WHERE term = ?", (term,)).fetchone()
                return int(row[0]) if row else 0
            return conn.execute(
                "SELECT COUNT(*) FROM term_index WHERE term = ?", (term,)
            ).fetchone()[0]

    def doc_count(self) -> int:
        if self._N_cache is None:
            with self._conn() as conn:
                self._N_cache = conn.execute(
                    "SELECT COUNT(*) FROM doc_stats"
                ).fetchone()[0]
        return self._N_cache

    def chunk_count(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]

    def avg_doc_length(self) -> float:
        if self._avgdl_cache is None:
            with self._conn() as conn:
                result = conn.execute(
                    "SELECT AVG(word_count) FROM doc_stats"
                ).fetchone()[0]
            self._avgdl_cache = result or 0.0
        return self._avgdl_cache

    def list_docs(self) -> list[str]:
        with self._conn() as conn:
            return [
                r[0]
                for r in conn.execute("SELECT doc_path FROM doc_stats ORDER BY doc_path").fetchall()
            ]

    def citations(self, hits: list) -> list[dict]:
        """Where each retrieval hit's text came from, one dict per hit, in order.

        ``path``, ``line_start`` / ``line_end`` (1-based, inclusive) and
        ``content_sha256`` have the names OMPA's citations use.  ``basis`` is
        ``"indexed"``: hash and lines describe the version of the file that was
        indexed, which is the version the returned text is from.  Locus does not
        look at the file again, so to learn whether it changed since, hash it
        and compare.  ``indexed_at`` is when that version was indexed (UTC).

        A value is ``None`` when it is not known: lines for HTML and RST (their
        text is converted first) and for documents last indexed by Locus <= 1.6; the
        hash after an index option changed and before the next ``index``; both
        when the document was replaced while the query ran.
        """
        out = []
        with self._read_conn() as conn:
            conn.execute("BEGIN")  # one snapshot, so a hash never pairs with another version's lines
            for hit in hits:
                lines = self._hit_lines(conn, hit)
                row = conn.execute(
                    "SELECT checksum, indexed_at FROM doc_stats WHERE doc_path = ?", (hit.doc_path,)
                ).fetchone() if lines is not False else None
                start, end = lines or (None, None)
                sha, at = row or (None, None)
                out.append({
                    "path": hit.doc_path,
                    "line_start": start,
                    "line_end": end,
                    "content_sha256": sha,
                    "indexed_at": f"{at.replace(' ', 'T')}+00:00" if at else None,
                    "basis": "indexed",
                })
                for span in hit.spans:
                    chunk = conn.execute(
                        "SELECT metadata FROM chunks WHERE id = ?", (span["chunk_id"],)
                    ).fetchone() if row else None
                    at_lines = json.loads(chunk[0] or "{}").get("lines") if chunk else None
                    span["line_start"], span["line_end"] = at_lines or (None, None)
        return out

    def _hit_lines(self, conn: sqlite3.Connection, hit) -> "tuple[int, int] | None | bool":
        """Source lines of *hit*, None if unknown, False if the store no longer holds its text."""
        row = conn.execute("SELECT content, metadata FROM chunks WHERE id = ?", (hit.chunk_id,)).fetchone()
        if row:
            if row[0] != hit.content:
                return False
            lines = json.loads(row[1] or "{}").get("lines")
            return tuple(lines) if lines else None
        # A parent result: one section, or every section of the document.
        cols = "content, line_start, line_end" if self._section_lines else "content, NULL, NULL"
        by, key = ("doc_path", hit.doc_path) if hit.chunk_id.startswith("doc:") else ("id", hit.chunk_id)
        rows = conn.execute(f"SELECT {cols} FROM sections WHERE {by} = ? ORDER BY ordinal", (key,)).fetchall()
        if "\n\n".join(r[0] for r in rows) != hit.content:
            return False
        if not rows or any(r[1] is None for r in rows):
            return None
        return rows[0][1], rows[-1][2]

    def doc_index_times(self, doc_paths: list[str] | None = None) -> dict[str, Optional[str]]:
        """``{doc_path: indexed_at}`` for the given docs (all docs if None)."""
        with self._conn() as conn:
            if doc_paths is None:
                rows = conn.execute("SELECT doc_path, indexed_at FROM doc_stats").fetchall()
            else:
                rows = []
                paths = list(dict.fromkeys(doc_paths))
                for i in range(0, len(paths), 900):
                    part = paths[i:i + 900]
                    ph = ",".join("?" * len(part))
                    rows += conn.execute(
                        f"SELECT doc_path, indexed_at FROM doc_stats WHERE doc_path IN ({ph})", part
                    ).fetchall()
        return {r[0]: r[1] for r in rows}

    def stats(self) -> dict:
        return {
            "doc_count": self.doc_count(),
            "chunk_count": self.chunk_count(),
            "avg_doc_length": round(self.avg_doc_length(), 1),
            "index_backend": self.backend,
            "analyzer": self.analyzer,
        }

    # ------------------------------------------------------------------
    # Inspection helpers
    # ------------------------------------------------------------------

    def top_terms(self, limit: int = 20) -> list[dict]:
        """Return the *limit* most frequent terms across the entire corpus.

        Each entry: ``{"term": str, "doc_count": int, "total_tf": float}``
        where ``doc_count`` is the number of chunks containing the term.
        """
        if self.backend == "fts5":
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT term, doc FROM chunk_fts_row ORDER BY doc DESC, cnt DESC, term LIMIT ?",
                    (limit,),
                ).fetchall()
            out = []
            for term, doc in rows:
                total_tf = sum(self._posting_list(term).values())
                out.append({"term": term, "doc_count": int(doc), "total_tf": round(total_tf, 4)})
            return out
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT term,
                       COUNT(DISTINCT chunk_id) AS doc_count,
                       SUM(tf)                  AS total_tf
                FROM   term_index
                GROUP  BY term
                ORDER  BY doc_count DESC, total_tf DESC, term
                LIMIT  ?
                """,
                (limit,),
            ).fetchall()
        return [
            {"term": r[0], "doc_count": r[1], "total_tf": round(r[2], 4)}
            for r in rows
        ]

    def inspect_doc_terms(self, doc_path: str, limit: int = 20) -> list[dict]:
        """Return the top terms for a single document.

        Each entry: ``{"term": str, "chunk_count": int, "total_tf": float}``.
        Computed from the stored chunk text, so it is backend-independent.
        """
        chunk_count: dict[str, int] = {}
        total_tf: dict[str, float] = {}
        for chunk in self.get_chunks_for_doc(doc_path):
            terms = self.analyze(chunk.content)
            if not terms:
                continue
            freq: dict[str, int] = {}
            for t in terms:
                freq[t] = freq.get(t, 0) + 1
            for t, c in freq.items():
                chunk_count[t] = chunk_count.get(t, 0) + 1
                total_tf[t] = total_tf.get(t, 0.0) + c / len(terms)
        ranked = sorted(chunk_count, key=lambda t: (-chunk_count[t], -total_tf[t], t))[:limit]
        return [
            {"term": t, "chunk_count": chunk_count[t], "total_tf": round(total_tf[t], 4)}
            for t in ranked
        ]
