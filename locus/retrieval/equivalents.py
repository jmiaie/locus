"""
Phrase-safe query equivalents for words the corpus does not use.

BM25 only finds passages that share the query's analysed terms. A question
such as ``vacation allowance`` therefore misses notes that say ``annual
leave``. Dense re-rank cannot recover that hit: it only reorders the BM25
candidate pool.

This module keeps a small list of near-equivalents. At query time, a word
or phrase whose terms are absent from the corpus may match a listed
equivalent that *does* occur. Phrase equivalents must appear as consecutive
index terms, so the single word ``annual`` is not treated as ``annual
leave``. Equivalents are scored below the user's own words. Words the
corpus already uses are left unchanged, so exact-match ranking stays the
same. No model, no network, no extra dependency.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..memory.corpus import Corpus

# Near-equivalents only. Broad related words (outage/incident, quota/limit,
# start/launch, allowance/quota) stay out: they caused false matches when
# every group member was treated as an independent OR term.
EQUIVALENT_GROUPS: tuple[tuple[str, ...], ...] = (
    ("vacation", "vacations", "pto", "paid time off", "annual leave", "holiday leave"),
    ("laptop", "laptops", "notebook", "notebooks", "notebook computer"),
    ("rollback", "roll back"),
)

# Equivalent evidence is real, but weaker than the user's own words.
EQUIVALENT_WEIGHT = 0.55

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SPACE = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text.lower().replace("-", " ").replace("_", " ")).strip()


def _build_index() -> dict[str, tuple[str, ...]]:
    index: dict[str, list[str]] = {}
    for group in EQUIVALENT_GROUPS:
        members = tuple(dict.fromkeys(_norm(m) for m in group if _norm(m)))
        for member in members:
            bucket = index.setdefault(member, [])
            for other in members:
                if other != member and other not in bucket:
                    bucket.append(other)
    return {k: tuple(v) for k, v in index.items()}


_INDEX = _build_index()
_PHRASES = tuple(sorted((key for key in _INDEX if " " in key), key=lambda p: (-len(p), p)))


def equivalents_of(term: str) -> tuple[str, ...]:
    """Other members of *term*'s group, or empty."""
    return _INDEX.get(_norm(term), ())


def query_keys(query: str) -> list[str]:
    """Phrases from the equivalent list found in *query*, then remaining words."""
    text = _norm(query)
    keys: list[str] = []
    seen: set[str] = set()
    remaining = f" {text} "
    for phrase in _PHRASES:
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
    """Chunk frequency of already analysed terms, without reading postings."""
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


def _df(corpus: "Corpus", analysed_term: str) -> int:
    """Chunk frequency of an already analysed term, without reading its postings."""
    return _df_map(corpus, [analysed_term]).get(analysed_term, 0)


def _analysed_present(corpus: "Corpus", phrase: str) -> bool:
    terms = corpus.analyze(phrase)
    if not terms:
        return False
    return all(_df(corpus, t) > 0 for t in terms)


def _key_absent(corpus: "Corpus", key: str) -> bool:
    terms = corpus.analyze(key)
    if not terms:
        words = [w for w in key.split() if len(w) > 1]
        return all(_df(corpus, corpus.index_term(w)) == 0 for w in words) if words else True
    return all(_df(corpus, t) == 0 for t in terms)


def _chunk_terms(corpus: "Corpus", chunk) -> list[str]:
    return corpus.analyze(corpus._indexed_text(chunk.content, chunk.metadata))


def _term_streams(corpus: "Corpus", chunk_ids: list[str]) -> dict[str, tuple[list[str], str | None]]:
    """Analysed terms and parent section id for each chunk.

    FTS5 already stores the analysed stream, so phrase checks do not
    re-analyse the chunk text. The legacy backend has no term positions, so
    it re-analyses the indexed text.
    """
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
    keys = [key for key in query_keys(query) if key in _INDEX]
    if not keys:
        return []
    analysed = {key: corpus.analyze(key) for key in keys}
    equivs = {key: equivalents_of(key) for key in keys}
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
            if not present(equiv):
                continue
            pair = (key, equiv)
            if pair in seen:
                continue
            seen.add(pair)
            planned.append({
                "query": key,
                "equivalent": equiv,
                "terms": corpus.analyze(equiv),
                "phrase": " " in equiv,
            })
    return planned


def _phrase_chunk_ids(corpus: "Corpus", item: dict, section_ids: list[str] | None) -> set[str]:
    terms = item["terms"]
    if not terms:
        return set()
    allowed = set(section_ids) if section_ids is not None else None
    if corpus.backend == "fts5" and item["phrase"]:
        # The FTS body is the analysed term stream, so a quoted phrase is consecutive terms.
        match = '"' + " ".join(terms) + '"'
        kept: set[str] = set()
        with corpus._read_conn() as conn:
            rows = conn.execute(
                "SELECT c.id, c.metadata FROM chunk_fts f "
                "JOIN chunks c ON c.rowid = f.rowid WHERE chunk_fts MATCH ?",
                (match,),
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
        ids = set(corpus._posting_list(terms[0]))
        if allowed is None:
            return ids
        streams = _term_streams(corpus, list(ids))
        return {cid for cid, (_seq, parent) in streams.items() if parent in allowed}
    postings = [set(corpus._posting_list(t)) for t in terms]
    ids = set.intersection(*postings) if postings else set()
    if not ids:
        return set()
    streams = _term_streams(corpus, list(ids))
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
        if not any(key in _INDEX for key in query_keys(query)):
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
    """BM25 ranking, with phrase-safe equivalents for absent query words.

    When every query key is already in the corpus, this is ordinary
    :meth:`Corpus.search_bm25` on the analysed query.
    """
    terms = corpus.analyze(query)
    if not any(key in _INDEX for key in query_keys(query)):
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
        depth = max(limit, corpus.chunk_count() or limit)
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
