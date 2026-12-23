"""
Query-time synonym expansion for BM25.

Locus is lexical: a question only matches passages that share its words
(after stemming). A reworded question whose distinctive terms never appear
in the corpus -- ``vacation allowance`` against notes that say ``annual
leave`` -- therefore returns nothing. Dense re-rank cannot recover that
hit: it only reorders the BM25 candidate pool, and the pool is empty.

This module adds a small, local synonym list. At query time, a query word
or phrase whose terms are absent from the corpus is expanded with synonyms
that *do* occur. Words the corpus already uses are left alone, so a query
whose words all occur is scored exactly as before. No model, no network,
no extra dependency.

Rules that keep guessed words from producing wrong matches:

* A multi-word synonym counts only when the whole phrase occurs, as
  consecutive analysed terms, in a chunk. ``annual`` alone is not
  ``annual leave``.
* A chunk that matches at least one of the user's own query terms always
  ranks above a chunk that matches only guessed synonyms.
* Synonyms are scored as one unit: the BM25 contributions of the phrase's
  terms are added and then multiplied by 1 / (number of terms), so a
  two-word synonym weighs about as much as a one-word synonym.
* RM3 never puts guessed synonyms into its original-query model.

Known limits (see docs/features.md):

* The corpus vocabulary is checked over the whole store, before filters and
  after chunking. A query word that occurs only in notes a filter excludes,
  or only in a contextual index prefix, still stops its synonym from being
  added.
* A multi-word key is treated as present when any of its words occurs, so
  ``annual leave`` is not expanded to ``pto`` when an unrelated note says
  ``annual``.
* A phrase split across two chunks is not found.
* Synonym-only hits can still be off-topic when a one-word synonym has
  another sense (``outage`` -> ``incident``). They rank below hits on the
  user's own words, but a query made only of missing words returns them.

The list is bidirectional within each group and covers common English
paraphrases in notes, runbooks and policies. It is not a full thesaurus.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..memory.corpus import Corpus

# Each group is a set of equivalent words or short phrases. Keep members
# specific: a vague word such as ``issue`` or ``change`` would pull in
# unrelated passages when the query term is merely absent.
SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("vacation", "vacations", "pto", "annual leave", "holiday leave"),
    ("allowance", "entitlement", "quota"),
    ("restore", "recover", "bring back", "roll back", "rollback"),
    ("backup", "backups", "snapshot", "snapshots"),
    ("outage", "downtime", "incident", "disruption"),
    ("deploy", "release", "rollout"),
    ("delete", "remove", "erase"),
    ("start", "begin", "launch"),
    ("stop", "halt", "shutdown", "shut down"),
    ("error", "failure", "fault", "exception"),
    ("bug", "defect"),
    ("fix", "repair", "patch", "resolve"),
    ("buy", "purchase", "acquire"),
    ("help", "assist"),
    ("job", "role", "position"),
    ("doctor", "physician", "clinician"),
    ("car", "automobile", "vehicle"),
    ("movie", "film"),
    ("couch", "sofa"),
    ("email", "mail", "e-mail"),
    ("username", "user name", "login name", "userid", "user id"),
    ("password", "passphrase", "passwd"),
    ("authenticate", "login", "log in", "sign in", "signin"),
    ("logout", "log out", "sign out", "signout"),
    ("permission", "privilege", "authorization", "authorisation"),
    ("config", "configuration", "settings"),
    ("folder", "directory"),
    ("database", "db", "datastore"),
    ("employee", "staff", "colleague"),
    ("manager", "supervisor"),
    ("deadline", "due date", "cutoff"),
    ("cost", "price", "fee", "charge"),
    ("refund", "reimburse", "repayment"),
    ("invoice", "bill"),
    ("salary", "wage", "compensation"),
    ("hire", "recruit", "onboard", "onboarding"),
    ("remote", "wfh", "work from home"),
    ("laptop", "notebook"),
    ("phone", "mobile", "cellphone", "cell phone"),
    ("wifi", "wi-fi", "wireless"),
    ("guide", "handbook", "manual", "runbook"),
    ("policy", "guideline"),
    ("approve", "authorise", "authorize", "sign off", "sign-off"),
    ("reject", "deny", "decline"),
    ("cancel", "abort", "call off"),
    ("postpone", "delay", "defer", "reschedule"),
    ("notify", "alert", "inform"),
    ("secret", "credential", "api key"),
    ("rotate", "renew"),
    ("expire", "expiry", "expiration"),
    ("repo", "repository"),
    ("install", "setup", "set up"),
    ("upgrade", "update"),
    ("timeout", "timed out", "time out"),
    ("retry", "retries"),
    ("quota", "limit", "cap"),
    ("disk", "storage", "volume"),
    ("production", "prod"),
    ("staging", "preprod", "pre-prod"),
)

_TOKEN = re.compile(r"\w+")


def _norm_tokens(text: str) -> list[str]:
    """Lower-case word tokens; punctuation, hyphens and underscores separate words.

    Token boundaries, not surrounding spaces, decide a phrase, so trailing
    punctuation such as ``sign out?`` does not hide the phrase ``sign out``.
    """
    return _TOKEN.findall(text.lower().replace("-", " ").replace("_", " "))


def _build_index() -> dict[tuple[str, ...], tuple[tuple[str, ...], ...]]:
    """Map each member's token tuple to the other members of its group."""
    index: dict[tuple[str, ...], list[tuple[str, ...]]] = {}
    for group in SYNONYM_GROUPS:
        members: list[tuple[str, ...]] = []
        for m in group:
            toks = tuple(_norm_tokens(m))
            if toks and toks not in members:
                members.append(toks)
        for member in members:
            bucket = index.setdefault(member, [])
            for other in members:
                if other != member and other not in bucket:
                    bucket.append(other)
    return {k: tuple(v) for k, v in index.items()}


_INDEX = _build_index()
_MAX_KEY = max(len(k) for k in _INDEX)


def synonyms_of(term: str) -> tuple[str, ...]:
    """Synonym phrases for *term* (a word or a known phrase), or empty."""
    return tuple(" ".join(m) for m in _INDEX.get(tuple(_norm_tokens(term)), ()))


def _query_keys(query: str) -> list[tuple[str, ...]]:
    """Surface keys to look up: known phrases and words in *query*, in order.

    At each position the longest known phrase wins; otherwise the single word
    is a key when it is in the list.
    """
    toks = _norm_tokens(query)
    keys: list[tuple[str, ...]] = []
    i = 0
    while i < len(toks):
        step = 1
        for n in range(min(_MAX_KEY, len(toks) - i), 0, -1):
            cand = tuple(toks[i:i + n])
            if cand in _INDEX:
                if cand not in keys:
                    keys.append(cand)
                step = n
                break
        i += step
    return keys


def _word_absent(corpus: Corpus, word: str) -> bool:
    """True when *word* is not in the corpus under this store's analyzer."""
    if len(word) <= 1:
        return True
    try:
        return corpus.term_chunk_frequency(word) == 0
    except sqlite3.Error:
        return True


def _key_absent(corpus: Corpus, key: tuple[str, ...]) -> bool:
    """True when none of *key*'s words occur in the corpus."""
    return all(_word_absent(corpus, w) for w in key if corpus.analyze(w) or len(w) > 1)


@dataclass(frozen=True)
class Synonym:
    """One guessed synonym: its analysed terms, in order (a phrase if > 1)."""

    terms: tuple[str, ...]

    @property
    def weight(self) -> float:
        return 1.0 / len(self.terms)


def synonym_expansions(corpus: Corpus, query: str) -> list[Synonym]:
    """Synonyms to add for *query*: in-corpus synonyms of its absent keys.

    Empty when no query key is absent or no synonym of an absent key occurs,
    in which case retrieval is exactly the unexpanded search.
    """
    out: list[Synonym] = []
    seen: set[tuple[str, ...]] = set()
    original = set(corpus.analyze(query))
    for key in _query_keys(query):
        if not _key_absent(corpus, key):
            continue
        for member in _INDEX.get(key, ()):
            terms = tuple(corpus.analyze(" ".join(member)))
            if not terms or terms in seen:
                continue
            if len(terms) == 1 and terms[0] in original:
                continue
            # Add the synonym only when the corpus uses its words; a phrase
            # is still checked as a whole phrase in each candidate chunk.
            if not any(not _word_absent(corpus, w) for w in member):
                continue
            seen.add(terms)
            out.append(Synonym(terms))
    return out


def query_terms(corpus: Corpus, query: str) -> list[str]:
    """The analysed query plus the terms of its synonyms (for display only).

    Search does not use this list: it would treat the words of a multi-word
    synonym as separate terms. See :func:`synonym_expansions`.
    """
    terms = corpus.analyze(query)
    extra: list[str] = []
    seen = set(terms)
    for syn in synonym_expansions(corpus, query):
        for t in syn.terms:
            if t not in seen:
                seen.add(t)
                extra.append(t)
    return terms + extra


# ---------------------------------------------------------------------------
# Phrase-aware synonym matching
# ---------------------------------------------------------------------------

def _streams(corpus: Corpus, chunk_ids: list[str]) -> dict[str, list[str]]:
    """Analysed term stream of each chunk, as stored in the index."""
    out: dict[str, list[str]] = {}
    ids = list(dict.fromkeys(chunk_ids))
    if not ids:
        return out
    if corpus.backend == "fts5":
        order = corpus.chunk_order(ids)
        by_row = {r: c for c, r in order.items()}
        rowids = sorted(by_row)
        with corpus._read_conn() as conn:
            for i in range(0, len(rowids), 900):
                part = rowids[i:i + 900]
                ph = ",".join("?" * len(part))
                for rowid, body in conn.execute(
                    f"SELECT rowid, body FROM chunk_fts WHERE rowid IN ({ph})", part
                ).fetchall():
                    out[by_row[rowid]] = (body or "").split()
        return out
    for cid, ch in corpus.get_chunks_batch(ids).items():
        out[cid] = corpus.analyze(corpus._indexed_text(ch.content, ch.metadata))
    return out


def _count_phrase(stream: list[str], phrase: tuple[str, ...]) -> int:
    n = len(phrase)
    if n == 1:
        return stream.count(phrase[0])
    return sum(1 for i in range(len(stream) - n + 1) if tuple(stream[i:i + n]) == phrase)


def _all_chunks(corpus: Corpus) -> int:
    return max(1, corpus.chunk_count())


def synonym_candidates(
    corpus: Corpus, syns: list[Synonym], section_ids: list[str] | None = None,
) -> list[str]:
    """Chunks that contain at least one synonym term (phrases checked later)."""
    terms = list(dict.fromkeys(t for s in syns for t in s.terms))
    if not terms:
        return []
    return [cid for cid, _ in corpus.search_bm25(terms, limit=_all_chunks(corpus), section_ids=section_ids)]


def synonym_scores(
    corpus: Corpus, syns: list[Synonym], chunk_ids: list[str],
) -> dict[str, float]:
    """Phrase-aware synonym score per chunk: sum over matched synonyms of
    weight * (sum of the BM25 contributions of the synonym's terms).

    A multi-word synonym contributes only to chunks that contain its whole
    phrase. Chunks that match no synonym are absent.
    """
    ids = list(dict.fromkeys(chunk_ids))
    if not syns or not ids:
        return {}
    phrases = [s for s in syns if len(s.terms) > 1]
    streams = _streams(corpus, ids) if phrases else {}
    terms = list(dict.fromkeys(t for s in syns for t in s.terms))
    per = corpus.score_terms(terms, ids)
    out: dict[str, float] = {}
    for s in syns:
        for cid in ids:
            if len(s.terms) > 1 and not _count_phrase(streams.get(cid, []), s.terms):
                continue
            v = sum(per.get(t, {}).get(cid, 0.0) for t in s.terms)
            if v > 0:
                out[cid] = out.get(cid, 0.0) + s.weight * v
    return out


def tiered_bm25(
    corpus: Corpus, query: str, limit: int, section_ids: list[str] | None = None,
) -> list[tuple[str, float]] | None:
    """BM25 with synonyms, or None when no synonym applies (caller runs plain BM25).

    Tier 1: chunks matching the user's own terms. A chunk that also matches
    a synonym gets the synonym score added, so the order inside tier 1 can
    differ from plain BM25, but tier 1 always comes before tier 2.
    Tier 2: chunks matching only synonyms, by synonym score.
    Ties keep index order.
    """
    if limit <= 0:
        return []
    syns = synonym_expansions(corpus, query)
    if not syns:
        return None
    terms = corpus.analyze(query)
    everything = _all_chunks(corpus)
    own = corpus.search_bm25(terms, limit=everything, section_ids=section_ids) if terms else []
    own_ids = {cid for cid, _ in own}
    cands = synonym_candidates(corpus, syns, section_ids)
    syn_score = synonym_scores(corpus, syns, list(own_ids) + cands)
    tier1 = [(cid, s + syn_score.get(cid, 0.0)) for cid, s in own]
    tier2 = [(cid, syn_score[cid]) for cid in cands if cid not in own_ids and cid in syn_score]
    order = corpus.chunk_order([cid for cid, _ in tier1 + tier2])
    tier1.sort(key=lambda x: (-x[1], order.get(x[0], 0)))
    tier2.sort(key=lambda x: (-x[1], order.get(x[0], 0)))
    return (tier1 + tier2)[:limit]
