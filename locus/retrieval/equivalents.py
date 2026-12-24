"""
Phrase-safe query equivalents for words the corpus does not use.

BM25 only finds passages that share the query's analysed terms. A question
such as ``vacation allowance`` therefore misses notes that say ``annual
leave``. Dense re-rank cannot recover that hit: it only reorders the BM25
candidate pool.

At query time, a word or phrase whose terms are absent from the corpus may
match a listed equivalent that *does* occur. Phrase equivalents must appear
as consecutive index terms. Equivalents are scored below the user's own
words. Words the corpus already uses are left unchanged.

Built-in pairs live in :mod:`locus.retrieval.equivalent_vocab`. A store may
add or disable pairs in ``equivalents.txt`` beside the store databases. The
file is re-read when its timestamp changes, so a change does not need a
re-index. No model, no network, no extra dependency.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING

from .equivalent_vocab import GROUPS, ONE_WAY

if TYPE_CHECKING:
    from ..memory.corpus import Corpus

logger = logging.getLogger(__name__)

EQUIVALENT_WEIGHT = 0.55
# Cap how many equivalent hits are rescored, so a common phrase cannot
# pull the whole store through Python scoring.
EQUIV_DEPTH = 200

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SPACE = re.compile(r"\s+")
_RULE = re.compile(
    r"^(?:(disable)\s+)?(.+?)\s*(=|->)\s*(.+?)\s*$",
    re.IGNORECASE,
)
_DISABLE_TERM = re.compile(r"^disable\s+(.+)$", re.IGNORECASE)

# corpus id -> (stamp, index, phrases)
_CACHE: dict[int, tuple[tuple, dict[str, tuple[str, ...]], tuple[str, ...]]] = {}


def _norm(text: str) -> str:
    text = text.lower().replace("-", " ").replace("_", " ")
    text = re.sub(r"[^\w\s]", " ", text)
    return _SPACE.sub(" ", text).strip()


def user_equivalents_path(corpus: "Corpus") -> Path:
    env = os.environ.get("LOCUS_EQUIVALENTS", "").strip()
    if env:
        return Path(env).expanduser()
    # Corpus lives in <store>/corpus; the user file sits in <store>.
    return Path(corpus.store_path).parent / "equivalents.txt"


def _stamp(path: Path) -> tuple:
    try:
        st = path.stat()
        return (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path), None, None)


def _add(index: dict[str, list[str]], src: str, dst: str, bidirectional: bool) -> None:
    src, dst = _norm(src), _norm(dst)
    if not src or not dst or src == dst:
        return
    bucket = index.setdefault(src, [])
    if dst not in bucket:
        bucket.append(dst)
    if bidirectional:
        other = index.setdefault(dst, [])
        if src not in other:
            other.append(src)


def _drop(index: dict[str, list[str]], src: str, dst: str, bidirectional: bool) -> None:
    src, dst = _norm(src), _norm(dst)
    if src in index:
        index[src] = [x for x in index[src] if x != dst]
        if not index[src]:
            del index[src]
    if bidirectional and dst in index:
        index[dst] = [x for x in index[dst] if x != src]
        if not index[dst]:
            del index[dst]


def _builtin_index() -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for group in GROUPS:
        members = tuple(dict.fromkeys(_norm(m) for m in group if _norm(m)))
        for member in members:
            for other in members:
                if other != member:
                    _add(index, member, other, False)
    for src, dests in ONE_WAY.items():
        for dst in dests:
            _add(index, src, dst, False)
    return index


def parse_equivalents_file(text: str, path: str = "equivalents.txt") -> tuple[list[tuple], list[str]]:
    """Parse a user equivalents file.

    Returns ``(rules, warnings)``. Each rule is
    ``(disable, left, right, bidirectional)``. Bad lines are skipped with a
    warning; they never raise.
    """
    rules: list[tuple] = []
    warnings: list[str] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        only = _DISABLE_TERM.match(line)
        if only and "=" not in line and "->" not in line:
            term = only.group(1).strip()
            if not _norm(term):
                warnings.append(f"{path}:{lineno}: ignored, empty disable")
                continue
            rules.append((True, term, "", False))
            continue
        m = _RULE.match(line)
        if not m:
            warnings.append(f"{path}:{lineno}: ignored, expected 'a = b', 'a -> b', 'disable a = b' or 'disable a'")
            continue
        disable, left, arrow, right = m.group(1), m.group(2).strip(), m.group(3), m.group(4).strip()
        if not _norm(left) or not _norm(right):
            warnings.append(f"{path}:{lineno}: ignored, empty side")
            continue
        rules.append((bool(disable), left, right, arrow == "="))
    return rules, warnings


def load_index(corpus: "Corpus") -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    """Built-in equivalents plus the store's user file, cached by file stamp."""
    path = user_equivalents_path(corpus)
    stamp = _stamp(path)
    cached = _CACHE.get(id(corpus))
    if cached and cached[0] == stamp:
        return cached[1], cached[2]
    index = _builtin_index()
    if stamp[1] is not None:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            logger.warning("Could not read equivalents file %s: %s", path, e)
            text = ""
        rules, warnings = parse_equivalents_file(text, str(path))
        for warning in warnings:
            logger.warning("%s", warning)
        for disable, left, right, bidirectional in rules:
            if disable and not right:
                index.pop(_norm(left), None)
                for src, dests in list(index.items()):
                    index[src] = [d for d in dests if d != _norm(left)]
                    if not index[src]:
                        del index[src]
            elif disable:
                _drop(index, left, right, bidirectional)
            else:
                _add(index, left, right, bidirectional)
    frozen = {k: tuple(v) for k, v in index.items()}
    phrases = tuple(sorted((key for key in frozen if " " in key), key=lambda p: (-len(p), p)))
    _CACHE[id(corpus)] = (stamp, frozen, phrases)
    return frozen, phrases


def equivalents_stamp(corpus: "Corpus") -> str:
    """Cache token for the current equivalents file."""
    path = user_equivalents_path(corpus)
    stamp = _stamp(path)
    return f"{stamp[1]}:{stamp[2]}"


def equivalents_of(corpus: "Corpus", term: str) -> tuple[str, ...]:
    index, _phrases = load_index(corpus)
    return index.get(_norm(term), ())


def query_keys(corpus: "Corpus", query: str) -> list[str]:
    """Phrases from the equivalent list found in *query*, then remaining words."""
    _index, phrases = load_index(corpus)
    text = _norm(query)
    keys: list[str] = []
    seen: set[str] = set()
    remaining = f" {text} "
    for phrase in phrases:
        needle = f" {phrase} "
        if needle in remaining:
            if phrase not in seen:
                keys.append(phrase)
                seen.add(phrase)
            remaining = remaining.replace(needle, " ")
    for word in _WORD.findall(remaining):
        if word not in seen:
            keys.append(word)
            seen.add(word)
    return keys


def _df_map(corpus: "Corpus", analysed_terms: list[str]) -> dict[str, int]:
    terms = list(dict.fromkeys(analysed_terms))
    out = {t: 0 for t in terms}
    if not terms:
        return out
    with corpus._read_conn() as conn:
        for i in range(0, len(terms), 400):
            part = terms[i:i + 400]
            ph = ",".join("?" * len(part))
            if corpus.backend == "fts5":
                rows = conn.execute(
                    f"SELECT term, doc FROM chunk_fts_row WHERE term IN ({ph})", part
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT term, COUNT(*) FROM term_index WHERE term IN ({ph}) GROUP BY term",
                    part,
                ).fetchall()
            for term, n in rows:
                out[term] = int(n)
    return out


def _chunk_terms(corpus: "Corpus", chunk) -> list[str]:
    return corpus.analyze(corpus._indexed_text(chunk.content, chunk.metadata))


def _term_streams(corpus: "Corpus", chunk_ids: list[str]) -> dict[str, tuple[list[str], str | None]]:
    ids = list(dict.fromkeys(chunk_ids))
    out: dict[str, tuple[list[str], str | None]] = {}
    if not ids:
        return out
    if corpus.backend == "fts5":
        with corpus._read_conn() as conn:
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                ph = ",".join("?" * len(part))
                rows = conn.execute(
                    f"SELECT c.id, f.body, c.metadata FROM chunks c "
                    f"JOIN chunk_fts f ON f.rowid = c.rowid WHERE c.id IN ({ph})",
                    part,
                ).fetchall()
                for cid, body, meta in rows:
                    parent = None
                    if meta:
                        try:
                            parent = json.loads(meta).get("parent_id")
                        except ValueError:
                            parent = None
                    out[cid] = ((body or "").split(), parent)
        return out
    chunks = corpus.get_chunks_batch(ids)
    for cid, chunk in chunks.items():
        out[cid] = (_chunk_terms(corpus, chunk), chunk.metadata.get("parent_id"))
    return out


def _has_phrase(terms: list[str], phrase: list[str]) -> bool:
    n = len(phrase)
    if n == 0 or n > len(terms):
        return False
    return any(terms[i:i + n] == phrase for i in range(len(terms) - n + 1))


def planned_equivalents(corpus: "Corpus", query: str) -> list[dict]:
    """Equivalent phrases to try for out-of-vocabulary keys in *query*."""
    index, _phrases = load_index(corpus)
    keys = [key for key in query_keys(corpus, query) if key in index]
    if not keys:
        return []
    analysed = {key: corpus.analyze(key) for key in keys}
    equivs = {key: equivalents_of(corpus, key) for key in keys}
    needed: list[str] = []
    for key in keys:
        needed.extend(analysed[key] or [corpus.index_term(w) for w in key.split() if len(w) > 1])
        for equiv in equivs[key]:
            needed.extend(corpus.analyze(equiv))
    df = _df_map(corpus, needed)

    def absent(key: str) -> bool:
        terms = analysed[key]
        if not terms:
            words = [corpus.index_term(w) for w in key.split() if len(w) > 1]
            return all(df.get(w, 0) == 0 for w in words) if words else True
        return all(df.get(t, 0) == 0 for t in terms)

    def present(phrase: str) -> bool:
        terms = corpus.analyze(phrase)
        return bool(terms) and all(df.get(t, 0) > 0 for t in terms)

    planned: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for key in keys:
        if not absent(key):
            continue
        for equiv in equivs[key]:
            # A phrase equivalent must keep more than one analysed term.
            # Otherwise "e-mail" would collapse to "mail".
            terms = corpus.analyze(equiv)
            words = _norm(equiv).split()
            lossy = len(words) > 1 and len(terms) < len(words)
            if not lossy and not present(equiv):
                continue
            pair = (key, equiv)
            if pair in seen:
                continue
            seen.add(pair)
            planned.append({
                "query": key,
                "equivalent": equiv,
                "terms": terms,
                "phrase": len(terms) > 1,
                "surface": _norm(equiv) if lossy else "",
            })
    return planned


def _surface_ids(corpus: "Corpus", phrase: str, section_ids: list[str] | None) -> set[str]:
    """Chunks whose raw text contains *phrase* after hyphen/space normalisation."""
    needle = f" {_norm(phrase)} "
    allowed = set(section_ids) if section_ids is not None else None
    seeds = corpus.analyze(phrase)
    if seeds:
        ids = list(corpus._posting_list(seeds[0]))
        chunks = corpus.get_chunks_batch(ids)
        rows = [(cid, ch.content, json.dumps(ch.metadata)) for cid, ch in chunks.items()]
    else:
        with corpus._read_conn() as conn:
            rows = conn.execute("SELECT id, content, metadata FROM chunks").fetchall()
    kept: set[str] = set()
    for cid, content, meta in rows:
        if needle not in f" {_norm(content or '')} ":
            continue
        if allowed is not None:
            parent = None
            if meta:
                try:
                    parent = json.loads(meta).get("parent_id") if isinstance(meta, str) else None
                except ValueError:
                    parent = None
            if parent not in allowed:
                continue
        kept.add(cid)
        if len(kept) >= EQUIV_DEPTH:
            break
    return kept


def _phrase_chunk_ids(corpus: "Corpus", item: dict, section_ids: list[str] | None) -> set[str]:
    if item.get("surface"):
        return _surface_ids(corpus, item["surface"], section_ids)
    terms = item["terms"]
    if not terms:
        return set()
    allowed = set(section_ids) if section_ids is not None else None
    if corpus.backend == "fts5" and item["phrase"]:
        match = '"' + " ".join(terms) + '"'
        kept: set[str] = set()
        with corpus._read_conn() as conn:
            rows = conn.execute(
                "SELECT c.id, c.metadata FROM chunk_fts f "
                "JOIN chunks c ON c.rowid = f.rowid WHERE chunk_fts MATCH ? "
                "ORDER BY f.rowid LIMIT ?",
                (match, EQUIV_DEPTH),
            ).fetchall()
        for cid, meta in rows:
            if allowed is not None:
                parent = None
                if meta:
                    try:
                        parent = json.loads(meta).get("parent_id")
                    except ValueError:
                        parent = None
                if parent not in allowed:
                    continue
            kept.add(cid)
        return kept
    if not item["phrase"] and len(terms) == 1:
        # Rank with BM25 and keep a bounded pool. Reading the whole posting
        # list is what made a common equivalent slow on large stores.
        ranked = corpus.search_bm25(terms, limit=EQUIV_DEPTH, section_ids=section_ids)
        return {cid for cid, _score in ranked}
    postings = [set(corpus._posting_list(t)) for t in terms]
    ids = set.intersection(*postings) if postings else set()
    if not ids:
        return set()
    streams = _term_streams(corpus, list(ids)[:EQUIV_DEPTH])
    kept = set()
    for cid, (seq, parent) in streams.items():
        if allowed is not None and parent not in allowed:
            continue
        if item["phrase"]:
            if _has_phrase(seq, terms):
                kept.add(cid)
        elif all(t in seq for t in terms):
            kept.add(cid)
    return kept


def chunk_equivalents(corpus: "Corpus", query: str, chunk_id: str) -> list[dict]:
    """Equivalents of *query* that *chunk_id* actually contains."""
    with corpus.reuse_connection():
        index, _phrases = load_index(corpus)
        if not any(key in index for key in query_keys(corpus, query)):
            return []
        planned = planned_equivalents(corpus, query)
        if not planned:
            return []
        streams = _term_streams(corpus, [chunk_id])
        if chunk_id not in streams:
            return []
        seq = streams[chunk_id][0]
        found = []
        for item in planned:
            terms = item["terms"]
            if item.get("surface"):
                chunk = corpus.get_chunk(chunk_id)
                ok = bool(chunk) and f" {item['surface']} " in f" {_norm(chunk.content)} "
            else:
                ok = _has_phrase(seq, terms) if item["phrase"] else all(t in seq for t in terms)
            if ok:
                found.append({"query": item["query"], "equivalent": item["equivalent"]})
        return found


def search_bm25(
    corpus: "Corpus",
    query: str,
    limit: int = 10,
    section_ids: list[str] | None = None,
) -> list[tuple[str, float]]:
    """BM25 ranking, with phrase-safe equivalents for absent query words."""
    terms = corpus.analyze(query)
    index, _phrases = load_index(corpus)
    if not any(key in index for key in query_keys(corpus, query)):
        if not terms:
            return []
        return corpus.search_bm25(terms, limit=limit, section_ids=section_ids)
    with corpus.reuse_connection():
        planned = planned_equivalents(corpus, query)
        if not planned:
            if not terms:
                return []
            return corpus.search_bm25(terms, limit=limit, section_ids=section_ids)
        return _search_planned(corpus, terms, planned, limit, section_ids)


def _search_planned(corpus, terms, planned, limit, section_ids):
    candidate_ids: set[str] = set()
    if terms:
        depth = max(limit, min(corpus.chunk_count() or limit, EQUIV_DEPTH))
        candidate_ids.update(cid for cid, _ in corpus.search_bm25(terms, limit=depth, section_ids=section_ids))
    equiv_ids: dict[str, set[str]] = {}
    for item in planned:
        ids = _phrase_chunk_ids(corpus, item, section_ids)
        equiv_ids[item["equivalent"] + "\0" + item["query"]] = ids
        candidate_ids.update(ids)
    if not candidate_ids:
        return []

    score_terms = list(dict.fromkeys(terms + [t for item in planned for t in item["terms"]]))
    per_term = corpus.score_terms(score_terms, list(candidate_ids))
    totals: dict[str, float] = {cid: 0.0 for cid in candidate_ids}
    for t in terms:
        for cid, value in per_term.get(t, {}).items():
            totals[cid] = totals.get(cid, 0.0) + value
    credited: set[tuple[str, str]] = set()
    for item in planned:
        ids = equiv_ids[item["equivalent"] + "\0" + item["query"]]
        for cid in ids:
            key = (cid, item["query"])
            if key in credited:
                continue
            credited.add(key)
            extra = 0.0
            for t in item["terms"]:
                extra += per_term.get(t, {}).get(cid, 0.0)
            totals[cid] = totals.get(cid, 0.0) + EQUIVALENT_WEIGHT * extra

    order = corpus.chunk_order(list(candidate_ids))
    ranked = [(cid, score) for cid, score in totals.items() if score > 0]
    ranked.sort(key=lambda x: (-x[1], order.get(x[0], 0)))
    return ranked[:limit]
