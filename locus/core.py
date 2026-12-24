"""
LocusEngine — main orchestrator for Locus vectorless RAG.

Retrieval is two-stage, no embeddings required:

  Stage 1 — BM25 (SQLite FTS5 inverted index; pure-Python fallback).
  Stage 2 — optional re-rank of the BM25 candidate pool with five signals:
      KG             — entity expansion via the temporal knowledge graph
      LinkWalk       — wikilink graph traversal from the top BM25 hits
      Structural     — frontmatter date / tag / type matching
      Recency        — frontmatter date (newest first)
      LinkPopularity — inbound wikilink count
    fused with the BM25 ranking by weighted Reciprocal Rank Fusion.

Optional, off by default (no behaviour change unless enabled):
  - ``reranker=`` a second-stage reranker, e.g. ``locus.rerank.CrossEncoderReranker``
    or ``locus.dense.DenseReranker`` (local embeddings fused with BM25 by RRF;
    ``pip install "locus-rag[dense]"``).
  - ``temporal=True`` — date-aware ranking: documents whose frontmatter
    ``date`` lies in a window the query refers to ("two weeks ago", "last
    Friday") are boosted (see :mod:`locus.retrieval.temporal`).
  - ``contextual=True`` — at index time, prepend a short extractive context
    line (title, heading path, date) to the BM25 text. Returned chunk text
    is unchanged. An optional ``context_hook`` may append a sentence; it is
    never required. See :mod:`locus.retrieval.context`.
  - ``toc=True`` — index a heading tree and, by default, run BM25 inside the
    sections whose headings the query distinguishes, falling back to flat
    BM25. ``retrieve(..., toc=False)`` forces the flat path. See
    :mod:`locus.retrieval.toc`.
  - :meth:`retrieve_read` — bounded retrieve-then-read loop. Heuristic with
    no LLM; pass ``llm=`` to use a caller-provided model.

``mode="bm25"`` (the default) returns stage 1 only.  On the public BEIR
SciFact and NFCorpus test sets the stage-2 re-rank did not significantly
beat BM25 (see ``benchmarks/README.md``), so it is opt-in:
``retrieve(..., mode="hybrid")`` or ``LocusEngine(retrieval_mode="hybrid")``
or ``LOCUS_RETRIEVAL_MODE=hybrid``.  Passing ``as_of`` without a mode
selects ``hybrid``, because the temporal filter only acts on KG signals.

Retrieval is deterministic (ties broken by chunk id / doc path) and
read-only unless ``track=True`` is passed, which records hits in the
hot-context bulletin and the token budget.
"""

import logging
import os
import threading
import time
from pathlib import Path
from typing import Iterator

from ._sqlite import ReadOnlyStoreError
from .memory.corpus import TINY_CORPUS_DOCS, Corpus
from .memory.knowledge_graph import TemporalKG
from .memory.entity_resolver import EntityResolver
from .retrieval.bm25 import BM25Retriever, ScoredChunk
from .retrieval.equivalents import chunk_equivalents
from .retrieval.kg_retrieval import KGRetriever, kg_source_scores
from .retrieval.link_walker import LinkWalker
from .retrieval.structural import StructuralRetriever, score_frontmatter
from .retrieval.recency import RecencyRetriever
from .retrieval.link_popularity import LinkPopularityRetriever
from .retrieval.reranker import LocusReranker, RerankerWeights
from .context.packer import ContextPacker, PackedContext
from .retrieval.fusion import rrf_fuse
from .retrieval.filters import MetadataFilter
from .retrieval.prf import RM3Config
from .retrieval.temporal import parse_doc_date, parse_relative_windows, time_window_boost, to_date
from .retrieval.classifier import classify_query, INTENT_WEIGHTS, QueryIntent
from .retrieval.streaming import StreamingConfig, StreamingRetriever
from .retrieval.toc import TOC_K, constrained_bm25, matching_sections
from .retrieval.agentic import ReadResult, retrieve_read
from .context.bulletin import ContextBulletin
from .context.budget import ContextBudget
from .hooks import LocusHooks
from .reasoning import LocusReasoner
from .query_expander import QueryExpander
from .similarity import DocSimilarity
from .diff import CorpusDiff
from .annotations import AnnotationStore
from .feedback import RelevanceFeedback

logger = logging.getLogger(__name__)

_UNSET = object()

__version__ = "1.7.0"

# Fixed weights appended after intent weights: [structural, recency]
_STRUCTURAL_WEIGHT  = 1.0
_RECENCY_WEIGHT     = 0.3


#: Largest inline document ``index_text`` accepts (5 MB of UTF-8).
MAX_INLINE_BYTES = 5 * 1024 * 1024


def validate_virtual_path(virtual_path: str) -> str:
    """Return *virtual_path* if it is a safe relative document key, else raise ValueError.

    Rules (strict on purpose, since the key is chosen by a remote caller):
    a non-empty string of at most 512 characters, ``/`` separators only, no
    leading ``/`` or ``~``, no ``:`` (drive letters, URL schemes), no
    backslash, no control characters, and no empty, ``.`` or ``..`` segment.
    """
    if not isinstance(virtual_path, str) or not virtual_path.strip():
        raise ValueError("virtual_path must be a non-empty relative path such as notes/meeting.md")
    p = virtual_path
    if len(p) > 512:
        raise ValueError("virtual_path is longer than 512 characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in p):
        raise ValueError("virtual_path must not contain control characters")
    if "\\" in p:
        raise ValueError("virtual_path must use / as the separator, not a backslash")
    if p.startswith(("/", "~")) or ":" in p:
        raise ValueError("virtual_path must be relative: no leading / or ~, no drive letter or scheme")
    parts = p.split("/")
    if any(part in ("", ".", "..") or part != part.strip() for part in parts):
        raise ValueError("virtual_path must not contain empty, . or .. segments or padded names")
    return p


def _recency_damping(doc_count: int) -> float:
    """Scale for the recency weight: ``doc_count / TINY_CORPUS_DOCS`` below it, else 1.

    Recency ranks documents against each other, so in a store with 1 or 2
    documents it says almost nothing about relevance; full weight there let
    it outvote BM25 on near ties.  It still counts (and still shows in
    provenance), just less, until the store has 3 documents.
    """
    if doc_count >= TINY_CORPUS_DOCS:
        return 1.0
    return max(doc_count, 1) / TINY_CORPUS_DOCS
_LINK_POP_WEIGHT    = 0.2

_CACHE_MAX_SIZE     = 256

#: Retrieval modes.  "bm25" = first stage only; "hybrid" = BM25 + re-rank.
RETRIEVAL_MODES = ("bm25", "hybrid")
EXPANSIONS = (None, "rm3")
PARENTS = (None, "section", "doc")
DEFAULT_RETRIEVAL_MODE = "bm25"
#: Stage-2 signals, in fusion order.
RERANK_SIGNALS = ("kg", "links", "structural", "recency", "link_pop")
#: BM25 candidates re-ranked in hybrid mode (at least ``limit``).
#: Selected on BEIR dev splits (SciFact train, NFCorpus dev) from {40, 100, 200}.
RERANK_DEPTH = 100
#: Candidate chunks examined by the optional date-aware (temporal) ranking.
TEMPORAL_DEPTH = 300
#: Heading nodes opened by ``retrieve(..., toc=True)`` before BM25.
TOC_SECTIONS = TOC_K
#: Multiplier on all stage-2 signal weights relative to BM25.  Selected on the
#: same dev splits from {0.1, 0.25, 0.5, 1.0}; larger values hurt nDCG there.
#: Corpora rich in wikilinks/frontmatter may prefer a larger value.
RERANK_ALPHA = 0.1


def _today():
    import datetime
    return datetime.date.today()


def _default_mode() -> str:
    env = os.environ.get("LOCUS_RETRIEVAL_MODE", "").strip().lower()
    return env if env in RETRIEVAL_MODES else DEFAULT_RETRIEVAL_MODE


def _display_frontmatter(fm: dict) -> dict:
    """Frontmatter as a reader expects it: an inline list ``[a, b]`` as a list.

    The chunker's frontmatter reader keeps every value as text, so ``explain``
    showed ``tags: "[smoke-test, runbook]"`` while tag filters already read it
    as two tags (2026-12-11 smoke test).  Display only; the stored value and
    filtering are unchanged.
    """
    out: dict = {}
    for key, value in (fm or {}).items():
        if isinstance(value, str) and value.startswith("[") and value.endswith("]"):
            items = [v.strip().strip("'\"") for v in value[1:-1].split(",")]
            out[key] = [v for v in items if v]
        else:
            out[key] = value
    return out


def result_metadata(fm: dict) -> dict:
    """``date`` and ``tags`` from a document's frontmatter, for search results.

    Only keys the document has are returned.  ``tags`` is a list in written
    order, split the way tag filters split it (``a, b``, ``[a, b]``, ``#a #b``),
    with quotes and ``#`` removed and case kept.
    """
    import re as _re
    out: dict = {}
    date = (fm or {}).get("date")
    if date not in (None, ""):
        out["date"] = str(date).strip().strip("'\"")
    raw = (fm or {}).get("tags")
    if raw not in (None, "", []):
        items = raw if isinstance(raw, (list, tuple)) else _re.split(r"[,\s]+", str(raw).strip().strip("[]"))
        tags = [str(t).strip().strip("'\"#") for t in items]
        tags = list(dict.fromkeys(t for t in tags if t))
        if tags:
            out["tags"] = tags
    return out


def expand_home(path: str | os.PathLike) -> Path:
    """Expand a leading ``~`` the way a shell would.

    Works on the string, so an explicit relative path such as ``./~/.locus``
    keeps naming a folder called ``~`` (``Path`` would drop the ``./`` first).
    """
    return Path(os.path.expanduser(os.fspath(path)))


class LocusEngine:
    """
    Vectorless RAG engine.

    Usage:
        engine = LocusEngine(store_path=".locus")
        engine.index("./my-docs")
        chunks = engine.retrieve("how does the auth system work?")
        context = engine.format_context(chunks)
    """

    def __init__(
        self,
        store_path: str | Path = ".locus",
        retrieval_mode: str | None = None,
        index_backend: str | None = None,
        analyzer: str | None = None,
        rerank_depth: int = RERANK_DEPTH,
        rerank_alpha: float = RERANK_ALPHA,
        chunking: dict | None = None,
        rm3: "RM3Config | dict | None" = None,
        reranker=None,
        follow_symlinks=None,
        temporal: bool = False,
        temporal_depth: int = TEMPORAL_DEPTH,
        contextual: bool | None = None,
        toc: bool | None = None,
        context_hook=None,
        read_only: bool = False,
        meaning: bool = False,
    ):
        """
        chunking: chunk size/overlap/heading-context/boundary options (see
        :class:`locus.memory.chunker.Chunker`); stored with the index.  Also
        settable with ``LOCUS_CHUNKING='{"chunk_words": 200}'``.
        rm3: default options for ``retrieve(..., expansion="rm3")``.
        follow_symlinks: symlinks met while indexing a directory: False
        (default; skip), ``"inside"`` (only links resolving inside the indexed
        directory) or True (follow all).  Also ``LOCUS_FOLLOW_SYMLINKS``.
        reranker: optional second-stage reranker, e.g.
        ``locus.rerank.CrossEncoderReranker`` (``pip install "locus[rerank]"``);
        when set, ``retrieve`` reranks by default (``rerank=False`` to skip).
        A reranker with a ``bind(engine)`` method is bound to this engine
        (``locus.dense.DenseReranker`` uses it to read full document text).
        temporal: default for ``retrieve(..., temporal=)`` (off).  Date-aware
        ranking over the top *temporal_depth* candidate chunks; see
        :mod:`locus.retrieval.temporal`.
        contextual: index-time context prefix (see :mod:`locus.retrieval.context`).
        ``None`` (default) leaves the store as it was built — off for a new
        store — and does not rewrite it. ``True`` / ``False`` turn it on or
        off; the next ``index()`` rebuilds changed files.
        context_hook: optional ``callable(ChunkContext) -> str`` appended to
        the extractive prefix. Implies ``contextual=True`` unless you pass
        ``contextual=False``. Never called when contextual indexing is off.
        toc: ``True`` builds the heading tree at index time and makes
        ``retrieve`` use it unless a call passes ``toc=False``. ``None``
        leaves the stored tree alone and keeps flat BM25 as the retrieve
        default. See :mod:`locus.retrieval.toc`.
        read_only: open an existing store without changing it. Its databases
        are opened with SQLite's ``mode=ro``, methods that write raise
        :class:`ReadOnlyStoreError`, and index settings are the store's own
        (``index_backend``, ``analyzer``, ``chunking``, ``contextual`` and the
        building side of ``toc`` are ignored). A missing store, or one that
        needs an upgrade first, raises :class:`ReadOnlyStoreError`. When another
        process re-indexes the store, the next :meth:`retrieve` sees it.
        """
        # A leading ~ is expanded here: Windows cmd, older PowerShell and MCP client configs pass it through literally.
        self.store_path = expand_home(store_path)
        self.read_only = bool(read_only)
        if not self.read_only:
            self.store_path.mkdir(parents=True, exist_ok=True)
        mode = retrieval_mode or _default_mode()
        if mode not in RETRIEVAL_MODES:
            raise ValueError(f"retrieval_mode must be one of {RETRIEVAL_MODES}, got {mode!r}")
        self.retrieval_mode = mode
        self.rerank_depth = int(rerank_depth)
        self.rerank_alpha = float(rerank_alpha)
        # Serialises index_text and forget so two replacements of one document
        # (e.g. concurrent HTTP requests) never interleave corpus and KG writes.
        self._doc_write_lock = threading.RLock()

        # Entity resolver must be initialised before KG (transparent alias lookups)
        self.resolver = EntityResolver(self.store_path / "resolver.sqlite3", read_only=self.read_only)

        self.corpus = Corpus(
            self.store_path / "corpus", section_aware=True, backend=index_backend, analyzer=analyzer,
            chunking=chunking, follow_symlinks=follow_symlinks,
            contextual=contextual, toc=toc, context_hook=context_hook, read_only=self.read_only,
        )
        self.contextual = self.corpus.contextual
        # Retrieve uses the tree only when this engine was asked to (toc=True)
        # or a call passes toc=True. Indexing the tree does not by itself
        # change retrieve().
        self.use_toc = toc is True
        self.toc_sections = TOC_SECTIONS
        self.rm3 = RM3Config.from_value(rm3)
        self.reranker = reranker
        if reranker is not None and callable(getattr(reranker, "bind", None)):
            reranker.bind(self)
        self.meaning = bool(meaning)
        from .meaning import MeaningIndex
        self._meaning = MeaningIndex(self.store_path, read_only=self.read_only)
        self.temporal = bool(temporal)
        self.temporal_depth = int(temporal_depth)
        if self.temporal_depth < 1:
            raise ValueError("temporal_depth must be >= 1")
        self.kg = TemporalKG(str(self.store_path / "kg.sqlite3"), resolver=self.resolver,
                             read_only=self.read_only)
        self.bulletin = ContextBulletin(
            archive_path=self.store_path / "archive",
            db_path=self.store_path / "bulletin.sqlite3",
            read_only=self.read_only,
        )
        self.budget = ContextBudget()

        # Retrieval signals
        self._bm25 = BM25Retriever(self.corpus)
        self._kg_ret = KGRetriever(self.kg, self.corpus)
        self._walker = LinkWalker(self.corpus)
        self._structural = StructuralRetriever(self.corpus)
        self._recency = RecencyRetriever(self.corpus)
        self._link_pop = LinkPopularityRetriever(self.corpus)
        self._reranker = LocusReranker(self.corpus, kg=self.kg)
        self._packer = ContextPacker()
        self._hooks = LocusHooks()
        self._reasoner = LocusReasoner(self.kg)
        self._expander = QueryExpander(self.kg, self.resolver)
        self._similarity = DocSimilarity(self.corpus)
        self._diff = CorpusDiff(self.corpus)
        self.annotations = AnnotationStore(self.store_path / "annotations.sqlite3", read_only=self.read_only)
        self.feedback = RelevanceFeedback(self.store_path / "feedback.sqlite3", read_only=self.read_only)
        self._reranker.feedback = self.feedback

        # Query result cache — invalidated on corpus changes
        self._query_cache: dict[str, list[ScoredChunk]] = {}
        self._cache_hits: int = 0
        self._cache_misses: int = 0
        self._disk_state = self._read_disk_state()

    # ------------------------------------------------------------------
    # Read-only mode
    # ------------------------------------------------------------------

    def _require_writable(self, operation: str) -> None:
        if self.read_only:
            raise ReadOnlyStoreError(f"{operation} changes the store, and this engine is read-only")

    def _read_disk_state(self) -> tuple:
        """Modification time and size of each database file (read-only engines only)."""
        if not self.read_only:
            return ()
        state = []
        for name in ("corpus/corpus.sqlite3", "kg.sqlite3", "resolver.sqlite3", "bulletin.sqlite3"):
            try:
                st = (self.store_path / name).stat()
                state.append((st.st_mtime_ns, st.st_size))
            except OSError:
                state.append(None)
        return tuple(state)

    def refresh(self) -> bool:
        """Drop everything held in memory if another process changed the store.

        A read-only engine never indexes, so its store is always updated from
        outside, and its result cache would otherwise serve the old version for
        as long as the process runs. Costs four ``stat`` calls. Does nothing on
        a writable engine. Returns True when something was dropped.
        """
        state = self._read_disk_state()
        if state == self._disk_state:
            return False
        self.corpus.reload()
        self.contextual = self.corpus.contextual
        self.resolver._cache.clear()
        self.bulletin._load()
        # In this order: a search that began before now sees the new state and
        # keeps its result out of the cache, or stores it and has it cleared here.
        self._disk_state = state
        self._invalidate_cache()
        return True

    # ------------------------------------------------------------------
    # Indexing
    # ------------------------------------------------------------------

    def set_hooks(self, hooks: "LocusHooks") -> None:
        """Replace the engine's hook registry."""
        self._hooks = hooks

    def set_index_options(self, *, contextual: bool | None = None, toc: bool | None = None,
                          context_hook=_UNSET) -> None:
        """Turn contextual BM25 or the heading tree on or off for the next ``index()``.

        Does not change the default of ``retrieve`` (pass ``toc=`` there).
        A hook implies contextual indexing unless ``contextual=False``.
        Changing a flag clears checksums when the store already has documents.
        """
        self._require_writable("set_index_options")
        kwargs = {}
        if contextual is not None:
            kwargs["contextual"] = contextual
        if toc is not None:
            kwargs["toc"] = toc
        if context_hook is not _UNSET:
            kwargs["context_hook"] = context_hook
        self.corpus.set_overlay(**kwargs)
        self.contextual = self.corpus.contextual
        self._invalidate_cache()

    def _fire(self, event: str, **data) -> None:
        self._hooks.fire(event, self, **data)

    def index(self, path: str | Path, pattern: str | None = None) -> dict:
        """
        Index a file or directory (incremental).

        With no *pattern*, a directory is indexed with the default file set
        (Markdown, text, RST, AsciiDoc, HTML, code and config files; see
        :mod:`locus.memory.formats`).  Pass ``pattern="**/*.md"`` (or set
        ``LOCUS_INDEX_EXTENSIONS=md``) for the Markdown-only default of
        Locus <= 1.3.  Binary files are skipped; when any are, the result has
        a ``skipped_binary`` count.

        Unchanged files are skipped (checksum dedup).  For new or changed
        files the chunks, the FTS5 postings and the KG triples extracted from
        that file are replaced in place; facts added with ``add_fact`` are
        never touched.  Returns counts of files, chunks added and KG triples
        extracted in this call.
        """
        self._require_writable("index")
        path = expand_home(path)
        self._fire("pre_index", path=str(path), pattern=pattern)
        if path.is_file():
            from .memory.formats import is_binary
            if is_binary(path):
                result = {"files": 1, "chunks": 0, "triples": 0, "skipped_binary": 1}
                self._fire("post_index", result=result)
                return result
            chunks = self.corpus.add_file(path)
            triples = self.kg.replace_from_files([path]) if chunks else 0
            self._invalidate_cache()
            result = {"files": 1, "chunks": chunks, "triples": triples}
            self._fire("post_index", result=result)
            if self.meaning or self._meaning.db_path.exists():
                self._sync_meaning()
            return result

        chunks, changed = self.corpus.add_directory_changed(path, pattern=pattern)
        triples = self.kg.replace_from_files(changed, base_path=path) if changed else 0
        self._invalidate_cache()
        result = {
            "files": self.corpus.doc_count(),
            "chunks": chunks,
            "triples": triples,
        }
        if self.corpus.last_skipped_binary:
            result["skipped_binary"] = self.corpus.last_skipped_binary
        self._fire("post_index", result=result)
        if self.meaning or self._meaning.db_path.exists():
            self._sync_meaning()
        return result

    def __getstate__(self) -> dict:
        # A lock cannot be pickled or deep-copied; a copy gets its own.
        state = self.__dict__.copy()
        state.pop("_doc_write_lock", None)
        return state

    def __setstate__(self, state: dict) -> None:
        self.__dict__.update(state)
        self._doc_write_lock = threading.RLock()

    def index_text(self, content: str, virtual_path: str) -> dict:
        """Index *content* as the document *virtual_path*; no file is read or written.

        For callers that cannot write to this machine's disk, such as a remote
        agent on the HTTP MCP server.  *virtual_path* must be a relative path
        (see :func:`validate_virtual_path`) and becomes the document's
        ``doc_path``: retrieve cites it, and ``forget(virtual_path)`` removes
        the chunks, the extracted triples and the bulletin entries.  Indexing
        the same path again replaces the document (unchanged text is skipped).
        The extension picks the conversion, as for files: ``.md`` (and no
        extension) is Markdown, ``.txt`` plain text, ``.html``/``.rst``/``.adoc``
        are converted, code files get no prose triples.  A file indexed from a
        folder is stored under its path relative to that folder, so the same
        relative path replaces that document too.
        """
        from .memory.formats import convert_text
        self._require_writable("index_text")
        doc_id = validate_virtual_path(virtual_path)
        if not isinstance(content, str):
            raise ValueError("content must be a string")
        if len(content.encode("utf-8", errors="replace")) > MAX_INLINE_BYTES:
            raise ValueError(f"content is larger than {MAX_INLINE_BYTES} bytes; index it from a file instead")
        self._fire("pre_index", path=doc_id, pattern=None)
        triples = 0
        with self._doc_write_lock:
            chunks = self.corpus.add_text(content, doc_id)
            replaced = chunks > 0 or not self.corpus.get_chunks_for_doc(doc_id)
            if replaced:  # new, changed or emptied text (unchanged text is skipped above)
                doc = convert_text(content, Path(doc_id).suffix)
                triples = self.kg.replace_from_text(doc.text if (chunks and doc.prose) else "", doc_id)
                # The bulletin holds copies of the old chunks' text; drop them so a
                # prompt never gets the replaced version.
                self.bulletin.forget_doc(doc_id)
            self._invalidate_cache()
        result = {"files": 1, "chunks": chunks, "triples": triples, "doc": doc_id}
        self._fire("post_index", result=result)
        if self.meaning or self._meaning.db_path.exists():
            self._sync_meaning()
        return result

    def forget(self, doc_path: str) -> dict:
        """Remove a document's chunks, postings and its auto-extracted KG triples."""
        self._require_writable("forget")
        doc_path = self._doc_key(doc_path)
        self._fire("pre_forget", doc_path=doc_path)
        with self._doc_write_lock:
            removed = self.corpus.remove_file(doc_path)
            triples = self.kg.remove_extracted(doc_path)
            bulletin = self.bulletin.forget_doc(doc_path)
            self._meaning.drop(doc_path)
        self._invalidate_cache()
        result = {"removed_chunks": removed, "removed_triples": triples, "doc": doc_path}
        if bulletin:
            result["removed_bulletin_entries"] = bulletin
        self._fire("post_forget", result=result)
        return result

    def sync(self, path: str | Path, pattern: str | None = None) -> dict:
        """Drop every indexed document and re-index *path* from scratch."""
        self._require_writable("sync")
        for doc in self.corpus.list_docs():
            self.corpus.remove_file(doc)
            self.kg.remove_extracted(doc)
        self._invalidate_cache()
        return self.index(path, pattern=pattern)

    def reindex(self, backend: str | None = None, analyzer: str | None = None) -> dict:
        """Rebuild the lexical index from stored chunks (no file reads).

        Clean re-index / migration path, e.g. ``reindex(backend="fts5")``
        after upgrading a store created by Locus <= 1.0.0.
        """
        self._require_writable("reindex")
        result = self.corpus.rebuild_index(backend=backend, analyzer=analyzer)
        self._invalidate_cache()
        return result

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def retrieve(
        self,
        query: str,
        limit: int = 5,
        as_of: str = None,
        use_links: bool = True,
        intent: QueryIntent = None,
        use_cache: bool = True,
        mode: str | None = None,
        track: bool = False,
        signals: tuple[str, ...] | list[str] | None = None,
        filters: "MetadataFilter | dict | None" = None,
        expansion: str | None = None,
        parent: str | None = None,
        rm3: "RM3Config | dict | None" = None,
        rerank: bool | None = None,
        temporal: bool | None = None,
        reference_date=None,
        toc: bool | None = None,
        meaning: bool | None = None,
    ) -> list[ScoredChunk]:
        """
        Retrieve the top *limit* chunks for *query*.

        expansion: ``"rm3"`` expands the query with RM3 pseudo-relevance
        feedback before BM25 (LLM-free; options from *rm3* or the engine's
        ``rm3``).  Applies to the BM25 stage of both modes.  Off by default.

        parent: ``"section"`` or ``"doc"`` returns the enclosing section or
        whole document of the matched chunks instead of the chunks themselves
        (small-to-big / parent-child retrieval).  Each result's ``spans`` cite
        the matched passages inside its ``content``; its score is its best
        chunk's.  ``limit`` counts parents.

        rerank: rerank the top candidates with the engine's ``reranker``
        (default: on when the engine has one).  Raises if True without one.

        temporal: date-aware ranking (default: the engine's ``temporal``, off).
        Relative time references in *query* ("3 weeks ago", "last Tuesday",
        "yesterday", "last weekend", "last week", "last month") are resolved
        against *reference_date* (``date``/``datetime`` or ``"YYYY-MM-DD"``;
        default today) and documents whose frontmatter ``date`` falls in that
        window are boosted by RRF.  Duration ranges ("past few months") are
        ignored.  Queries without such a reference are unaffected.

        toc: constrain BM25 to sections picked from the heading tree, then
        fall back to flat BM25 when the tree does not discriminate or the
        constrained search is empty (see :mod:`locus.retrieval.toc`).
        ``None`` uses the engine default (``toc=True`` at construction, off
        otherwise). Requires the store to have been indexed with the tree;
        otherwise this is flat BM25. Not combined with ``expansion="rm3"``.

        filters: restrict results by document metadata: path glob, type, tags,
        date range, point-in-time ``as_of`` (respects ``supersedes``) and custom
        frontmatter fields; see :mod:`locus.retrieval.filters`.  Applied after
        ranking with a deepening candidate pool, so scores are unchanged and up
        to *limit* matches are always returned when they exist.

        mode:
          - ``"bm25"``   — BM25 only (default; see module docstring).
          - ``"hybrid"`` — BM25 candidate pool re-ranked with KG, link walk,
            structural, recency and link-popularity signals via weighted RRF.
          - ``None``     — the engine default, or ``"hybrid"`` when *as_of*
            is given.

        intent (hybrid only) is auto-classified unless overridden:
          - KG-first:   entity/factual queries (e.g. "who is Alice?")
          - BM25-first: procedural/narrative (e.g. "how does auth work?")
          - Balanced:   default

        track: when True, record the returned chunks in the hot-context
        bulletin and the token budget (the only writes retrieval performs).

        signals (hybrid only): subset of ``RERANK_SIGNALS`` to use; all by default.

        Each result's ``citation`` holds its source path, line range and the
        SHA-256 of the indexed version of the file (``Corpus.citations``).

        Results are cached in memory by all arguments that affect ranking and
        invalidated on index/forget/sync.  Ordering is deterministic.
        """
        if track:
            self._require_writable("track=True")
        self.refresh()
        if mode is None:
            mode = "hybrid" if as_of else self.retrieval_mode
        if mode not in RETRIEVAL_MODES:
            raise ValueError(f"mode must be one of {RETRIEVAL_MODES}, got {mode!r}")
        if mode == "hybrid" and intent is None:
            intent = classify_query(query)
        sig = tuple(RERANK_SIGNALS if signals is None else [s for s in RERANK_SIGNALS if s in signals])
        if not use_links:
            sig = tuple(s for s in sig if s != "links")
        mfilter = MetadataFilter.from_value(filters)
        if expansion not in EXPANSIONS:
            raise ValueError(f"expansion must be one of {EXPANSIONS}, got {expansion!r}")
        if parent not in PARENTS:
            raise ValueError(f"parent must be one of {PARENTS}, got {parent!r}")
        rm3cfg = RM3Config.from_value(rm3) if rm3 is not None else self.rm3
        if rerank and self.reranker is None:
            raise ValueError("rerank=True needs LocusEngine(reranker=...), see locus.rerank")
        rr = self.reranker if (rerank is None or rerank) else None
        if temporal is None:
            temporal = self.temporal
        toc_on = self.use_toc if toc is None else bool(toc)
        if expansion is not None:
            toc_on = False
        windows = []
        if temporal:
            ref = to_date(reference_date) if reference_date is not None else _today()
            windows = parse_relative_windows(query, ref)

        key = None
        fused: list[ScoredChunk] | None = None
        if use_cache:
            key = self._cache_key(
                query, limit, as_of, use_links, intent.value if intent else "-", mode, sig,
            ) + (("|f:" + mfilter.key()) if mfilter else "") + (
                f"|x:rm3:{rm3cfg.key()}" if expansion else "") + (f"|p:{parent}" if parent else "") + (
                f"|r:{rr.key()}" if rr is not None else "") + (
                f"|t:{self.temporal_depth}:" + ";".join(f"{a}/{b}" for a, b in windows) if windows else "") + (
                f"|toc:{self.toc_sections}" if toc_on else "") + (
                "|meaning" if (self.meaning if meaning is None else meaning) else "")
            if key in self._query_cache:
                self._cache_hits += 1
                fused = self._query_cache[key]
            else:
                self._cache_misses += 1

        if fused is None:
            disk_state = self._disk_state
            self._fire("pre_retrieve", query=query, limit=limit)
            if mode == "bm25":
                def base(n: int) -> list[ScoredChunk]:
                    if toc_on:
                        constrained = constrained_bm25(self, query, n, k=self.toc_sections)
                        if constrained is not None:
                            return constrained
                    return self._bm25.search(query, limit=n, expansion=expansion, rm3=rm3cfg)
            else:
                section_ids = matching_sections(self.corpus, query, k=self.toc_sections) if toc_on else None

                def base(n: int) -> list[ScoredChunk]:
                    return self._hybrid(query, limit=n, as_of=as_of, intent=intent, signals=sig,
                                        expansion=expansion, rm3=rm3cfg, section_ids=section_ids)
            if rr is not None:
                first = base

                def base(n: int) -> list[ScoredChunk]:
                    pool = first(max(n, rr.depth))
                    return rr.rerank(query, pool, limit=n)
            if windows:
                untimed = base

                def base(n: int) -> list[ScoredChunk]:
                    pool = untimed(max(n, self.temporal_depth))
                    dates = self._doc_dates(pool)
                    if not any(d is not None and any(lo <= d <= hi for lo, hi in windows) for d in dates.values()):
                        return untimed(n)  # nothing dated in the window: exactly the untimed ranking
                    return time_window_boost(pool, windows, dates, n)
            if parent:
                def fetch(n: int) -> list[ScoredChunk]:
                    return self._parents(base, n, parent)
            else:
                fetch = base
            meaning_on = self.meaning if meaning is None else bool(meaning)
            if meaning_on:
                inner = fetch

                def fetch(n: int) -> list[ScoredChunk]:
                    return self._meaning_merge(query, inner(n), n, mfilter)
            fused = self._apply_filter(fetch, limit, mfilter) if mfilter else fetch(limit)
            for hit, citation in zip(fused, self.corpus.citations(fused)):
                hit.citation = citation
            if use_cache and disk_state == self._disk_state:
                if len(self._query_cache) >= _CACHE_MAX_SIZE:
                    oldest = next(iter(self._query_cache))
                    del self._query_cache[oldest]
                self._query_cache[key] = fused
            self._fire("post_retrieve", query=query, result_count=len(fused))

        if track:
            self._track(fused, label=mode)
        return list(fused)

    def _doc_texts(self) -> dict[str, str]:
        gen = getattr(self.corpus, "generation", None)
        cached = getattr(self, "_meaning_texts", None)
        if cached and cached[0] == gen:
            return cached[1]
        texts = {}
        for path in self.corpus.list_docs():
            chunks = self.corpus.get_chunks_for_doc(path)
            texts[path] = "\n\n".join(c.content for c in chunks)
        self._meaning_texts = (gen, texts)
        return texts

    def _sync_meaning(self) -> None:
        self._meaning.sync(self._doc_texts())

    def _meaning_merge(self, query: str, hits: list[ScoredChunk], limit: int, mfilter) -> list[ScoredChunk]:
        """Put meaning candidates ahead of BM25 hits when they clear the cutoff."""
        self._sync_meaning()
        allowed = None
        if mfilter is not None:
            verdict = self.filter_matches(self.corpus.list_docs(), mfilter)
            allowed = {path for path, ok in verdict.items() if ok}
        dense = self._meaning.search(query, allowed=allowed, limit=max(limit, 5))
        if not dense:
            return hits
        seen = set()
        out: list[ScoredChunk] = []
        by_path = {}
        for hit in hits:
            by_path.setdefault(hit.doc_path, hit)
        for path, score in dense:
            chunk = by_path.get(path)
            if chunk is None:
                stored = self.corpus.get_chunks_for_doc(path)
                if not stored:
                    continue
                chunk = stored[0]
                out.append(ScoredChunk(
                    chunk.id, path, score, chunk.content, "meaning",
                    chunk.metadata.get("entities", []),
                ))
            else:
                out.append(chunk)
            seen.add(path)
        for hit in hits:
            if hit.doc_path not in seen:
                out.append(hit)
                seen.add(hit.doc_path)
        return out[: max(limit, len(out))]

    def _doc_dates(self, chunks: list[ScoredChunk]) -> dict:
        """``{doc_path: date | None}`` from each document's frontmatter ``date``."""
        fms = self.corpus.doc_frontmatter(list(dict.fromkeys(c.doc_path for c in chunks)))
        return {p: parse_doc_date(fm.get("date")) for p, fm in fms.items()}

    def filter_matches(self, doc_paths: list[str], filters: "MetadataFilter | dict | None") -> dict[str, bool]:
        """``{doc_path: passes}`` for *filters* (see :mod:`locus.retrieval.filters`)."""
        f = MetadataFilter.from_value(filters)
        if f is None:
            return {p: True for p in doc_paths}
        fms = self.corpus.doc_frontmatter(list(doc_paths))
        sup = self.corpus.supersedes_index() if f.as_of else {}
        return {p: f.matches(p, fms.get(p, {}), lambda q: sup.get(q, ())) for p in fms}

    def _apply_filter(self, fetch, limit: int, f: MetadataFilter) -> list[ScoredChunk]:
        """Filter ranked results, deepening the pool until *limit* pass or none are left."""
        if limit <= 0:
            return []
        depth = max(limit * 4, 50)
        verdict: dict[str, bool] = {}
        while True:
            ranked = fetch(depth)
            new = [c.doc_path for c in ranked if c.doc_path not in verdict]
            if new:
                verdict.update(self.filter_matches(new, f))
            kept = [c for c in ranked if verdict.get(c.doc_path)]
            if len(kept) >= limit or len(ranked) < depth:
                return kept[:limit]
            depth *= 4

    def _parents(self, base, limit: int, level: str) -> list[ScoredChunk]:
        """Group ranked chunks into their parent sections/documents (deepening the pool)."""
        if limit <= 0:
            return []
        depth = max(limit * 4, 20)
        while True:
            ranked = base(depth)
            groups: dict[str, list[ScoredChunk]] = {}
            meta = self.corpus.get_chunks_batch([c.chunk_id for c in ranked])
            pid_of: dict[str, str] = {}
            for c in ranked:
                m = meta.get(c.chunk_id)
                pid = (m.metadata.get("parent_id") if m else None) or ("chunk:" + c.chunk_id)
                key = ("doc:" + c.doc_path) if level == "doc" else pid
                pid_of[c.chunk_id] = pid
                groups.setdefault(key, []).append(c)
            if len(groups) >= limit or len(ranked) < depth:
                break
            depth *= 4
        keys = list(groups)[:limit]
        sections = self.corpus.get_sections(
            [pid for k in keys for c in groups[k] for pid in [pid_of[c.chunk_id]] if not pid.startswith("chunk:")]
        )
        doc_secs = self.corpus.doc_sections([groups[k][0].doc_path for k in keys]) if level == "doc" else {}
        out: list[ScoredChunk] = []
        for k in keys:
            members = groups[k]
            best = members[0]
            # Parent text and the offset of each section inside it.
            if level == "doc" and doc_secs.get(best.doc_path):
                secs = doc_secs[best.doc_path]
                parts, offs, pos = [], {}, 0
                for sec in secs:
                    offs[sec.id] = pos
                    parts.append(sec.content)
                    pos += len(sec.content) + 2
                content, pid = "\n\n".join(parts), "doc:" + best.doc_path
            else:
                sec = sections.get(pid_of[best.chunk_id])
                content = sec.content if sec else best.content
                offs = {sec.id: 0} if sec else {}
                pid = sec.id if sec else best.chunk_id
            spans = []
            ents: list[str] = []
            for c in members:
                m = meta.get(c.chunk_id)
                sp = m.metadata.get("span") if m else None
                base_off = offs.get(pid_of[c.chunk_id])
                if sp and base_off is not None:
                    start, end = base_off + sp[0], base_off + sp[1]
                else:  # store indexed before parents were recorded: cite the chunk itself
                    i = content.find(c.content)
                    start, end = (i, i + len(c.content)) if i >= 0 else (0, len(content))
                spans.append({"chunk_id": c.chunk_id, "start": start, "end": end, "score": c.score})
                ents.extend(e for e in c.entities if e not in ents)
            out.append(ScoredChunk(pid, best.doc_path, best.score, content,
                                   best.provenance + "+parent", ents, spans))
        return out

    def _track(self, chunks: list[ScoredChunk], label: str = "") -> None:
        """Record retrieved chunks in the bulletin and token budget (writes)."""
        self._require_writable("track=True")
        total_tokens = 0
        for chunk in chunks:
            self.bulletin.record_hit(
                chunk.chunk_id,
                content=chunk.content,
                doc_path=chunk.doc_path,
                base_score=chunk.score,
                provenance=chunk.provenance,
            )
            total_tokens += self.budget.estimate_tokens(chunk.content)
        if total_tokens:
            check = self.budget.record(total_tokens)
            if check.status.value in ("critical", "warning", "trend"):
                logger.warning("Budget [%s]: %s", label, check.message)

    def _hybrid(
        self,
        query: str,
        limit: int,
        as_of: str | None,
        intent: QueryIntent,
        signals: tuple[str, ...] = RERANK_SIGNALS,
        expansion: str | None = None,
        rm3: RM3Config | None = None,
        section_ids: list[str] | None = None,
    ) -> list[ScoredChunk]:
        """BM25 candidate pool re-ranked by the stage-2 signals (read-only)."""
        pool_limit = max(limit, self.rerank_depth)
        pool = self._bm25.search(
            query, limit=pool_limit, expansion=expansion, rm3=rm3, section_ids=section_ids,
        )
        if section_ids and not pool:
            pool = self._bm25.search(query, limit=pool_limit, expansion=expansion, rm3=rm3)
        if not pool:
            return []
        # Best-ranked pool chunk per document: doc-level signals vote for it.
        doc_chunk: dict[str, ScoredChunk] = {}
        for c in pool:
            doc_chunk.setdefault(c.doc_path, c)

        def as_signal(doc_scores: list[tuple[str, float]], provenance: str) -> list[ScoredChunk]:
            out = []
            for doc, score in doc_scores:
                c = doc_chunk[doc]
                out.append(ScoredChunk(c.chunk_id, c.doc_path, score, c.content, provenance, c.entities))
            return out

        lists: list[list[ScoredChunk]] = [pool]
        iw = INTENT_WEIGHTS[intent]  # [bm25, kg, link]
        weights: list[float] = [iw[0]]
        a = self.rerank_alpha
        meta: dict | None = None

        def pool_meta() -> dict:
            nonlocal meta
            if meta is None:
                meta = self.corpus.get_chunks_batch([c.chunk_id for c in doc_chunk.values()])
            return meta

        if "kg" in signals:
            ks = kg_source_scores(self.kg, query, as_of=as_of)
            ranked = sorted(((d, ks[d]) for d in doc_chunk if d in ks), key=lambda x: (-x[1], x[0]))
            lists.append(as_signal(ranked, "kg"))
            weights.append(a * iw[1])
        if "links" in signals:
            walked = self._walker.walk(pool[:3], depth=2, limit=len(doc_chunk))
            ranked = []
            seen: set[str] = set()
            for w in walked:
                if w.doc_path in doc_chunk and w.doc_path not in seen:
                    seen.add(w.doc_path)
                    ranked.append((w.doc_path, w.score))
            hops = {w.doc_path: w.provenance for w in walked}
            sig = as_signal(ranked, "link")
            for c in sig:
                c.provenance = hops.get(c.doc_path, "link:hop1")
            lists.append(sig)
            weights.append(a * iw[2])
        if "structural" in signals:
            m = pool_meta()
            ranked = []
            for doc, c in doc_chunk.items():
                ch = m.get(c.chunk_id)
                sc = score_frontmatter(query, ch.metadata.get("frontmatter", {}) if ch else {})
                if sc > 0:
                    ranked.append((doc, sc))
            ranked.sort(key=lambda x: (-x[1], x[0]))
            lists.append(as_signal(ranked, "structural"))
            weights.append(a * _STRUCTURAL_WEIGHT)
        if "recency" in signals:
            m = pool_meta()
            dated = []
            for doc, c in doc_chunk.items():
                ch = m.get(c.chunk_id)
                d = str((ch.metadata.get("frontmatter", {}) if ch else {}).get("date", "") or "")[:10]
                if d:
                    dated.append((doc, d))
            dated.sort(key=lambda x: x[0])
            dated.sort(key=lambda x: x[1], reverse=True)  # newest first; stable -> ties by doc_path
            n = len(dated)
            lists.append(as_signal([(doc, 1.0 - i / max(n, 1)) for i, (doc, _) in enumerate(dated)], "recency"))
            weights.append(a * _RECENCY_WEIGHT * _recency_damping(self.corpus.doc_count()))
        if "link_pop" in signals:
            pop = self._link_pop.popularity_map()
            mx = max(pop.values()) if pop else 1
            ranked = sorted(
                ((d, pop[d] / mx) for d in doc_chunk if pop.get(d, 0) > 0),
                key=lambda x: (-x[1], x[0]),
            )
            lists.append(as_signal(ranked, "link_pop"))
            weights.append(a * _LINK_POP_WEIGHT)

        # Keep the BM25 score (list 0) and name every signal that ranked a
        # chunk: the largest raw score across lists mixed scales (recency's
        # 1.0 beat BM25's score and hid the BM25 match behind "recency").
        return rrf_fuse(lists, weights=weights, limit=limit, score_from=0, composite=True)

    def stream_retrieve(
        self,
        query: str,
        limit: int = 5,
        as_of: str = None,
        use_links: bool = True,
        config: StreamingConfig | None = None,
        track: bool = False,
        meaning: bool | None = None,
    ) -> Iterator[ScoredChunk]:
        """Yield chunks as each retrieval signal finishes.

        Same six signals as :meth:`retrieve` (BM25, KG, link walk, structural,
        recency, link popularity), run one at a time. Each new ``chunk_id`` is
        yielded when its signal returns, until ``limit`` unique chunks have
        been produced.

        This is not RRF fusion. Order and membership can differ from
        ``retrieve()``. :class:`StreamingRetriever` adaptive dropout can skip
        signals that would start after the time budget is inside
        ``signal_timeout_ms``. With ``track=True`` bulletin hits and the token
        budget are recorded for chunks actually yielded (otherwise streaming is
        read-only). Results are not stored in the retrieve cache.
        """
        if track:
            self._require_writable("track=True")
        self.refresh()
        if self.meaning if meaning is None else meaning:
            for hit in self.retrieve(query, limit=limit, as_of=as_of, use_links=use_links,
                                     track=track, meaning=True):
                yield hit
            return
        retriever = StreamingRetriever(config)
        retriever._start_time = time.perf_counter()
        seen: set[str] = set()
        yielded = 0
        total_tokens = 0
        bm25_hits: list[ScoredChunk] = []

        def _signals():
            yield "bm25", lambda: self._bm25.search(query, limit=limit * 2)
            yield "kg", lambda: self._kg_ret.search(query, limit=limit * 2, as_of=as_of)
            if use_links:
                yield "link", lambda: (
                    self._walker.walk(bm25_hits[:3], depth=2, limit=limit) if bm25_hits else []
                )
            yield "structural", lambda: self._structural.search(query, limit=limit * 2)
            yield "recency", lambda: self._recency.search(limit=limit * 2)
            yield "link_pop", lambda: self._link_pop.search(limit=limit * 2)

        try:
            self._fire("pre_retrieve", query=query, limit=limit, stream=True)
            for name, run in _signals():
                if yielded >= limit:
                    break
                if not retriever.should_run_signal(name):
                    break
                started = time.perf_counter()
                hits = run() or []
                elapsed_ms = (time.perf_counter() - started) * 1000
                retriever.record_signal(name, hits, elapsed_ms)
                if name == "bm25":
                    bm25_hits = list(hits)
                for chunk in hits:
                    if yielded >= limit:
                        break
                    if chunk.chunk_id in seen:
                        continue
                    seen.add(chunk.chunk_id)
                    retriever.track_result(chunk, name)
                    if track:
                        self.bulletin.record_hit(
                            chunk.chunk_id,
                            content=chunk.content,
                            doc_path=chunk.doc_path,
                            base_score=chunk.score,
                            provenance=chunk.provenance,
                        )
                        total_tokens += self.budget.estimate_tokens(chunk.content)
                    yielded += 1
                    yield chunk
        finally:
            if total_tokens:
                check = self.budget.record(total_tokens)
                if check.status.value in ("critical", "warning", "trend"):
                    logger.warning("Budget [stream]: %s", check.message)
            self._fire("post_retrieve", query=query, result_count=yielded, stream=True)

    # ------------------------------------------------------------------
    # Reranking, context packing & confidence
    # ------------------------------------------------------------------

    def rerank(
        self,
        chunks: list[ScoredChunk],
        query: str,
        weights: RerankerWeights | None = None,
    ) -> list[ScoredChunk]:
        """Apply heuristic re-ranking (title, entity density, freshness) after RRF."""
        return self._reranker.rerank(chunks, query, weights=weights)

    def pack_context(
        self,
        chunks: list[ScoredChunk],
        token_budget: int = 4000,
    ) -> PackedContext:
        """Pack chunks into a token budget, grouped by document."""
        return self._packer.pack(chunks, token_budget=token_budget)

    def assess_confidence(self, chunks: list[ScoredChunk]) -> dict:
        """
        Assess how confident Locus is in these retrieval results.
        Returns level ('ok' | 'low' | 'empty') and top RRF score.
        """
        if not chunks:
            return {"level": "empty", "top_score": 0.0,
                    "note": "No results — try indexing more documents"}
        top = chunks[0].score
        if top < 0.005:
            return {"level": "low", "top_score": round(top, 6),
                    "note": "Weak signal — results may not be relevant"}
        return {"level": "ok", "top_score": round(top, 6)}

    def prepare_context(
        self,
        query: str,
        limit: int = 5,
        token_budget: int = 4000,
        rerank: bool = True,
        as_of: str = None,
        mode: str | None = None,
        track: bool = False,
    ) -> dict:
        """
        All-in-one context preparation for LLM agents:
          retrieve → rerank → pack → assess_confidence → KG context

        Returns everything needed to answer the query in a single call.
        """
        from .retrieval.kg_retrieval import extract_query_entities

        chunks = self.retrieve(query, limit=limit, as_of=as_of, mode=mode, track=track)
        if rerank and chunks:
            chunks = self.rerank(chunks, query)

        packed = self.pack_context(chunks, token_budget=token_budget)
        confidence = self.assess_confidence(chunks)

        # KG facts for entities detected in the query
        entities = extract_query_entities(query)
        kg_context: dict[str, list[str]] = {}
        for entity in entities[:5]:
            triples = self.kg.query_entity(entity, as_of=as_of)
            if triples:
                kg_context[entity] = [
                    f"{t.subject} --{t.predicate}--> {t.object}"
                    for t in triples[:10]
                ]

        return {
            "query": query,
            "confidence": confidence,
            "packed_context": packed.text,
            "tokens_used": packed.tokens_used,
            "token_budget": packed.token_budget,
            "chunks_included": packed.chunks_included,
            "truncated": packed.truncated,
            "sources": packed.sources,
            "kg_context": kg_context,
        }

    # ------------------------------------------------------------------
    # Cache management
    # ------------------------------------------------------------------

    def _cache_key(self, query: str, limit: int, as_of: str | None,
                   use_links: bool, intent_val: str, mode: str = "",
                   signals: tuple = ()) -> str:
        import hashlib
        from .retrieval.equivalents import equivalents_stamp
        raw = (
            f"{query}|{limit}|{as_of}|{use_links}|{intent_val}|{mode}|{','.join(signals)}"
            f"|{self.rerank_depth}|{self.rerank_alpha}|eq:{equivalents_stamp(self.corpus)}"
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:20]

    def _invalidate_cache(self) -> None:
        self._query_cache.clear()

    def cache_stats(self) -> dict:
        total = self._cache_hits + self._cache_misses
        return {
            "size": len(self._query_cache),
            "max_size": _CACHE_MAX_SIZE,
            "hits": self._cache_hits,
            "misses": self._cache_misses,
            "hit_rate": round(self._cache_hits / total, 3) if total else 0.0,
        }

    def clear_cache(self) -> dict:
        size = len(self._query_cache)
        self._invalidate_cache()
        self._cache_hits = 0
        self._cache_misses = 0
        return {"cleared": size}

    def format_context(
        self, chunks: list[ScoredChunk], include_hot: bool = True
    ) -> str:
        parts: list[str] = []
        if include_hot:
            hot = self.bulletin.inject(token_limit=800)
            if hot:
                parts.append(f"## Locus Hot Context\n{hot}")
        if chunks:
            parts.append("## Retrieved Context")
            for i, chunk in enumerate(chunks, 1):
                section = chunk.content.splitlines()[0][:60] if chunk.content else ""
                parts.append(
                    f"### [{i}] {chunk.doc_path}  (via {chunk.provenance})\n{chunk.content}"
                )
        return "\n\n".join(parts)

    # ------------------------------------------------------------------
    # Knowledge Graph
    # ------------------------------------------------------------------

    def add_fact(
        self,
        subject: str,
        predicate: str,
        object_: str,
        valid_from: str = None,
        valid_to: str = None,
        source: str = None,
    ) -> dict:
        self._require_writable("add_fact")
        self._fire("pre_add_fact", subject=subject, predicate=predicate, object_=object_)
        self.kg.add_triple(
            subject, predicate, object_,
            valid_from=valid_from, valid_to=valid_to, source=source,
        )
        result = {"added": f"{subject} --{predicate}--> {object_}"}
        self._fire("post_add_fact", result=result)
        return result

    def query_entity(self, entity: str, as_of: str = None) -> dict:
        triples = self.kg.query_entity(entity, as_of=as_of)
        return {
            "entity": entity,
            "facts": [
                {
                    "subject": t.subject,
                    "predicate": t.predicate,
                    "object": t.object,
                    "valid_from": t.valid_from,
                    "valid_to": t.valid_to,
                    "source": t.source,
                }
                for t in triples
            ],
        }

    # ------------------------------------------------------------------
    # Entity resolution
    # ------------------------------------------------------------------

    def add_alias(self, alias: str, canonical: str) -> dict:
        """Register alias → canonical so both resolve to the same KG entity."""
        self._require_writable("add_alias")
        self.resolver.add_alias(alias, canonical)
        return {"alias": alias, "canonical": canonical}

    def suggest_aliases(self, threshold: float = 0.75) -> dict:
        """Suggest entity name pairs that may refer to the same entity."""
        entities = self.kg.all_entities()
        suggestions = self.resolver.suggest_aliases(entities, threshold=threshold)
        return {
            "entity_count": len(entities),
            "suggestions": suggestions,
            "threshold": threshold,
        }

    def list_aliases(self) -> dict:
        return {"aliases": self.resolver.list_aliases()}

    # ------------------------------------------------------------------
    # Contradiction detection
    # ------------------------------------------------------------------

    def find_contradictions(self, entity: str = None) -> dict:
        """
        Find KG triples that contradict each other:
        same subject+predicate, different objects, overlapping validity windows.
        """
        contradictions = self.kg.find_contradictions(entity)
        return {
            "entity": entity,
            "contradiction_count": len(contradictions),
            "contradictions": contradictions,
        }

    # ------------------------------------------------------------------
    # Explainability
    # ------------------------------------------------------------------

    def explain(self, chunk_id: str, query: str = None) -> dict:
        """
        Explain why a chunk was (or would be) retrieved for a query.

        For each active retrieval signal (BM25, KG, Structural) the method
        checks whether this chunk would have been returned and reports the
        specific terms, entities, or metadata that caused it.  A plain-
        English narrative is assembled and returned alongside the raw data.

        Works with any chunk_id regardless of whether it came from a prior
        retrieve() call.
        """
        return self._explain(chunk_id, query, {})

    def explain_many(self, chunk_ids: list[str], query: str = None) -> list[dict]:
        """
        Explain several chunks against one query, in order.

        Returns what calling :meth:`explain` once per chunk returns, as long
        as nothing is written to the stores while the batch runs: per-query
        and per-entity lookups are made once and reused, so a fact committed
        between two chunks of one batch is seen by neither or by both, where
        separate :meth:`explain` calls would see it from the second chunk on.

        The difference is cost: everything that depends only on the query
        (its terms and their posting lists, its entities and the documents
        they link to, its structural hints) is computed once for the batch
        instead of once per chunk, facts about an entity are fetched once
        however many chunks mention it, and the lookups share one connection
        per store.  Explaining the top results of a query is the common case
        and was costing several times the retrieval that produced them.
        """
        chunk_ids = list(chunk_ids)
        memo: dict = {"chunk_ids": list(dict.fromkeys(chunk_ids))}
        with self.corpus.reuse_connection(), self.kg.reuse_connection():
            return [self._explain(chunk_id, query, memo) for chunk_id in chunk_ids]

    def _explain(self, chunk_id: str, query: str | None, memo: dict) -> dict:
        """One explanation.  *memo* carries the per-query and per-entity
        lookups, so a batch shares them; a single explain passes an empty one."""
        from .retrieval.kg_retrieval import extract_query_entities
        from .retrieval.structural import (
            _as_text, _extract_date_range, _extract_tags, _extract_type,
            _date_in_range, _tag_overlap,
        )

        def once(key, compute):
            if key not in memo:
                memo[key] = compute()
            return memo[key]

        chunk = self.corpus.get_chunk(chunk_id)
        if not chunk:
            return {"error": f"Chunk not found: {chunk_id}"}

        fm = _display_frontmatter(chunk.metadata.get("frontmatter", {}))
        result: dict = {
            "chunk_id": chunk_id,
            "doc_path": chunk.doc_path,
            "section": chunk.metadata.get("section", ""),
            "content_preview": chunk.content[:300],
            "citation": self.corpus.citations(
                [ScoredChunk(chunk_id, chunk.doc_path, 0.0, chunk.content, "")])[0],
            "entities_in_chunk": chunk.metadata.get("entities", []),
            "links_in_chunk": chunk.metadata.get("links", []),
            "frontmatter": fm,
        }
        if chunk.metadata.get("context"):
            result["index_context"] = chunk.metadata["context"]

        signals: list[str] = []

        if query:
            # BM25 — which query terms appear in this chunk?
            terms = once("terms", lambda: self.corpus.analyze(query))
            batch = memo.get("chunk_ids") or [chunk_id]
            matched = [
                t for t in terms
                if chunk_id in once(
                    ("contains", t), lambda t=t: self.corpus.chunks_containing(t, batch)
                )
            ]
            if matched:
                result["bm25_matched_terms"] = matched
                where = "this chunk's index text" if chunk.metadata.get("context") else "this chunk"
                signals.append(f"BM25: terms [{', '.join(matched)}] appear in {where}")
            if query and self.meaning:
                self._sync_meaning()
                dense = dict(self._meaning.search(query, allowed={chunk.doc_path}, limit=1))
                if chunk.doc_path in dense:
                    result["meaning_score"] = dense[chunk.doc_path]
                    signals.append(
                        f"Meaning: cosine {dense[chunk.doc_path]:.3f} with the local embedding model, "
                        "not only the query's own words"
                    )
            equiv = chunk_equivalents(self.corpus, query, chunk_id)
            if equiv:
                result["bm25_equivalent_matches"] = equiv
                bits = [
                    f"'{item['query']}' matched equivalent '{item['equivalent']}'"
                    for item in equiv
                ]
                signals.append("BM25: " + "; ".join(bits) + ", not the query's own words")

            # KG — which query entities link to this document?
            query_entities = once("entities", lambda: extract_query_entities(query))
            kg_hits: list[str] = []
            for entity in query_entities[:8]:
                sources = once(
                    ("sources", entity), lambda e=entity: self.kg.sources_for_entity(e)
                )
                if chunk.doc_path in sources:
                    kg_hits.append(entity)
            if kg_hits:
                result["kg_matched_entities"] = kg_hits
                signals.append(
                    f"KG: entities [{', '.join(kg_hits)}] link to this document"
                )

            # Structural — does frontmatter match date/tag/type signals?
            structural: list[str] = []
            dr = once("dates", lambda: _extract_date_range(query))
            if dr and _date_in_range(fm.get("date", ""), *dr):
                structural.append(f"date {fm['date']} in range {dr[0]}–{dr[1]}")
            qt = once("tags", lambda: _extract_tags(query))
            if qt and _tag_overlap(fm.get("tags", ""), qt) > 0:
                structural.append(f"tags matched: {qt}")
            qtype = once("type", lambda: _extract_type(query))
            if qtype:
                doc_type = _as_text(fm.get("type", fm.get("category", ""))).lower()
                if doc_type and (qtype in doc_type or doc_type in qtype):
                    structural.append(f"type '{doc_type}' matches query type '{qtype}'")
            if structural:
                result["structural_matches"] = structural
                signals.append(f"Structural: {'; '.join(structural)}")

        # KG context — facts about entities mentioned in this chunk
        kg_context: list[dict] = []
        for entity in chunk.metadata.get("entities", [])[:5]:
            triples = once(("facts", entity), lambda e=entity: self.kg.query_entity(e))
            if triples:
                t0 = triples[0]
                kg_context.append({
                    "entity": entity,
                    "fact_count": len(triples),
                    "sample_fact": f"{t0.subject} --{t0.predicate}--> {t0.object}",
                })
        result["kg_context"] = kg_context

        # Plain-English narrative
        head = f"Chunk from '{chunk.doc_path}'"
        if chunk.metadata.get("section"):
            head += f" (section: '{chunk.metadata['section']}')"
        narrative_parts = [head]
        if signals:
            narrative_parts.append("Retrieved because: " + "; ".join(signals))
        else:
            narrative_parts.append(
                "No query provided — cannot explain retrieval signals"
                if not query
                else "No retrieval signals matched for this query"
            )
        if kg_context:
            names = [k["entity"] for k in kg_context[:3]]
            narrative_parts.append(
                f"Contains {len(kg_context)} entity/entities with KG facts: {', '.join(names)}"
            )
        result["narrative"] = ". ".join(narrative_parts) + "."
        return result

    # ------------------------------------------------------------------
    # KG traversal & export
    # ------------------------------------------------------------------

    def kg_traverse(
        self,
        start: str,
        max_depth: int = 2,
        predicate_filter: list[str] | None = None,
        direction: str = "both",
    ) -> dict:
        """BFS traversal from a starting entity. Returns entity→facts map."""
        result = self.kg.traverse(start, max_depth=max_depth,
                                   predicate_filter=predicate_filter, direction=direction)
        return {
            entity: [
                {"subject": t.subject, "predicate": t.predicate, "object": t.object,
                 "valid_from": t.valid_from, "valid_to": t.valid_to, "source": t.source}
                for t in triples
            ]
            for entity, triples in result.items()
        }

    def kg_match(
        self,
        subject: str = "*",
        predicate: str = "*",
        obj: str = "*",
        as_of: str = None,
    ) -> dict:
        """Pattern match over the KG. '*' is a wildcard."""
        triples = self.kg.match(subject=subject, predicate=predicate, obj=obj, as_of=as_of)
        return {
            "pattern": {"subject": subject, "predicate": predicate, "object": obj},
            "count": len(triples),
            "triples": [
                {"subject": t.subject, "predicate": t.predicate, "object": t.object,
                 "valid_from": t.valid_from, "valid_to": t.valid_to, "source": t.source}
                for t in triples
            ],
        }

    def doctor(self) -> dict:
        """Run health checks on this store. Returns structured report."""
        from .doctor import LocusDoctor
        return LocusDoctor(self).to_dict()

    def export_kg(self, path: str, fmt: str = None) -> dict:
        """Export the KG to a file. fmt: graphml | jsonl | dot (auto from extension)."""
        from .export import KGExporter
        count = KGExporter(self.kg).export(path, fmt=fmt)
        return {"path": path, "triples_exported": count, "format": fmt or "auto"}

    # ------------------------------------------------------------------
    # Reasoning & corpus inspection
    # ------------------------------------------------------------------

    def reason(self, question: str, max_depth: int = 3) -> dict:
        """Multi-hop KG reasoning over detected entities in *question*."""
        return self._reasoner.reason(question, max_depth=max_depth)

    def find_paths(
        self,
        entity_a: str,
        entity_b: str,
        max_depth: int = 3,
        predicate_filter: list[str] | None = None,
    ) -> list[dict]:
        """Find all KG paths between two entities (BFS up to *max_depth* hops)."""
        paths = self._reasoner.find_paths(
            entity_a, entity_b,
            max_depth=max_depth,
            predicate_filter=predicate_filter,
        )
        return [p.to_dict() for p in paths]

    def _doc_key(self, doc_path: str) -> str:
        """The stored key for *doc_path*: as given if indexed, else its
        absolute form (documents are stored by absolute path, so a relative
        path from the caller's working folder found nothing before)."""
        if self.corpus.get_chunks_for_doc(doc_path):
            return doc_path
        try:
            alt = str(expand_home(doc_path).resolve())
        except (OSError, ValueError):
            return doc_path
        return alt if alt != doc_path and self.corpus.get_chunks_for_doc(alt) else doc_path

    def _doc_not_found(self, doc_path: str) -> dict:
        """Error for an unknown document, with up to 3 indexed paths that end
        with the same file name, so a caller can retry with the stored path."""
        name = Path(str(doc_path)).name
        similar = [d for d in self.corpus.list_docs() if name and Path(d).name == name][:3]
        err: dict = {"error": f"Document not found: {doc_path}"}
        if similar:
            err["did_you_mean"] = similar
        return err

    def inspect_doc(self, doc_path: str, limit: int = 20) -> dict:
        """Return corpus statistics and top terms for a single document."""
        doc_path = self._doc_key(doc_path)
        chunks = self.corpus.get_chunks_for_doc(doc_path)
        if not chunks:
            return self._doc_not_found(doc_path)
        terms = self.corpus.inspect_doc_terms(doc_path, limit=limit)
        entities: list[str] = []
        links: list[str] = []
        for c in chunks:
            entities.extend(c.metadata.get("entities", []))
            links.extend(c.metadata.get("links", []))
        return {
            "doc_path": doc_path,
            "chunk_count": len(chunks),
            "word_count": sum(len(c.content.split()) for c in chunks),
            "top_terms": terms,
            "entities": list(dict.fromkeys(entities))[:20],
            "links": list(dict.fromkeys(links))[:20],
        }

    def top_terms(self, limit: int = 20) -> list[dict]:
        """Return the corpus-wide top terms by document frequency."""
        return self.corpus.top_terms(limit=limit)

    # ------------------------------------------------------------------
    # Document intelligence
    # ------------------------------------------------------------------

    def related_docs(self, doc_path: str, limit: int = 5) -> list[dict]:
        """Return the most similar documents to *doc_path* by TF-IDF cosine."""
        return self._similarity.similar_to(self._doc_key(doc_path), limit=limit)

    def similarity_matrix(self) -> list[dict]:
        """Pairwise TF-IDF cosine similarities for all indexed documents."""
        return self._similarity.similarity_matrix()

    def diff(self, path: str, pattern: str | None = None) -> dict:
        """Preview what would change if *path* were re-indexed now.

        Returns counts/lists of new, changed, deleted, and unchanged files
        without modifying the corpus.
        """
        return self._diff.diff(expand_home(path), pattern=pattern)

    # ------------------------------------------------------------------
    # Annotations & feedback
    # ------------------------------------------------------------------

    def annotate(self, chunk_id: str, label: str, note: str | None = None) -> dict:
        """Attach a label (and optional note) to a chunk."""
        self._require_writable("annotate")
        self.annotations.annotate(chunk_id, label, note)
        return {"chunk_id": chunk_id, "label": label, "note": note}

    def get_annotations(self, chunk_id: str) -> dict:
        """Return all annotations for a chunk."""
        return {"chunk_id": chunk_id, "annotations": self.annotations.get(chunk_id)}

    def chunks_with_label(self, label: str) -> dict:
        """Return all chunk IDs carrying *label*."""
        return {"label": label, "chunk_ids": self.annotations.chunks_with_label(label)}

    def mark_relevant(self, chunk_id: str, query: str) -> dict:
        """Mark *chunk_id* as relevant for *query*; boosts future reranking."""
        self._require_writable("mark_relevant")
        self.feedback.mark(chunk_id, query, relevant=True)
        return {"chunk_id": chunk_id, "query": query, "signal": "relevant"}

    def mark_irrelevant(self, chunk_id: str, query: str) -> dict:
        """Mark *chunk_id* as irrelevant for *query*; penalises future reranking."""
        self._require_writable("mark_irrelevant")
        self.feedback.mark(chunk_id, query, relevant=False)
        return {"chunk_id": chunk_id, "query": query, "signal": "irrelevant"}

    # ------------------------------------------------------------------
    # Query intelligence & snapshot
    # ------------------------------------------------------------------

    def expand_query(self, query: str, max_expansions: int = 5) -> dict:
        """Expand *query* using KG alias resolution and first-hop neighbours.

        Returns the enriched query string plus metadata about what was added.
        """
        return self._expander.expand(query, max_expansions=max_expansions).to_dict()

    def multi_retrieve(
        self,
        queries: list[str],
        limit: int = 5,
        as_of: str = None,
        use_links: bool = True,
        mode: str | None = None,
        track: bool = False,
    ) -> list[ScoredChunk]:
        """Run each query independently and fuse all result lists via RRF.

        Useful for query reformulation, typo variants, or multi-intent queries.
        """
        if not queries:
            return []
        all_lists = [
            self.retrieve(q, limit=limit * 2, as_of=as_of, use_links=use_links, mode=mode)
            for q in queries
        ]
        fused = rrf_fuse(all_lists, limit=limit)
        if track:
            self._track(fused, label="multi")
        return fused

    def retrieve_read(
        self, query: str, limit: int = 5, max_steps: int = 3, llm=None, **kwargs,
    ) -> ReadResult:
        """Bounded retrieve-then-read loop over :meth:`retrieve`.

        With no *llm*, a heuristic follows identifier-like tokens in the
        passages (``ZX-9``) and fuses each step with RRF. Pass
        ``llm(question, hits) -> str | None`` to refine with a model you
        supply; return None or ``DONE`` to stop. *max_steps* is at least 1
        and at most 8. See :mod:`locus.retrieval.agentic`.
        """
        return retrieve_read(self, query, limit=limit, max_steps=max_steps, llm=llm, **kwargs)

    def timeline(self, entity: str, as_of: str = None) -> dict:
        """Return all KG facts for *entity* sorted chronologically by valid_from.

        Facts without a valid_from date are listed last.
        """
        triples = self.kg.query_entity(entity, as_of=as_of)
        sorted_triples = sorted(
            triples,
            key=lambda t: (t.valid_from or "9999-99-99", t.predicate),
        )
        return {
            "entity": entity,
            "event_count": len(sorted_triples),
            "timeline": [
                {
                    "date": t.valid_from,
                    "valid_to": t.valid_to,
                    "predicate": t.predicate,
                    "object": t.object,
                    "source": t.source,
                }
                for t in sorted_triples
            ],
        }

    def snapshot(self, output_path: str) -> dict:
        """Archive this store to a portable .tar.gz file."""
        from .snapshot import LocusSnapshot
        return LocusSnapshot.save(self, output_path)

    def session_start(self) -> dict:
        return {
            "corpus": self.corpus.stats(),
            "kg": self.kg.stats(),
            "bulletin": self.bulletin.stats(),
            "resolver": self.resolver.stats(),
            "hot_context": self.bulletin.inject(token_limit=800) or "(empty — run locus_index first)",
        }

    def wrap_up(self) -> dict:
        self._require_writable("wrap_up")
        archived = self.bulletin.tick()
        return {
            "archived_entries": archived,
            "bulletin": self.bulletin.stats(),
            "budget": self.budget.stats(),
        }

    def status(self) -> dict:
        return {
            "version": __version__,
            # Which store answered: a client that sends its own store_path can
            # otherwise read an empty store and not know why.
            "store_path": str(self.store_path.resolve()),
            "read_only": self.read_only,
            "retrieval_mode": self.retrieval_mode,
            "corpus": self.corpus.stats(),
            "kg": self.kg.stats(),
            "bulletin": self.bulletin.stats(),
            "budget": self.budget.stats(),
            "resolver": self.resolver.stats(),
            "annotations": self.annotations.stats(),
            "feedback": self.feedback.stats(),
        }
