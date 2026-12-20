"""
Query-time synonym expansion for BM25.

Locus is lexical: a question only matches passages that share its words
(after stemming). A reworded question whose distinctive terms never appear
in the corpus — ``vacation allowance`` against notes that say ``annual
leave`` — therefore returns nothing. Dense re-rank cannot recover that
hit: it only reorders the BM25 candidate pool, and the pool is empty.

This module adds a small, local synonym list. At query time, a query word
or phrase whose terms are absent from the corpus is expanded with synonyms
that *do* occur. Words the corpus already uses are left alone, so
exact-match ranking is unchanged. No model, no network, no extra dependency.

The list is bidirectional within each group and covers common English
paraphrases in notes, runbooks and policies. It is not a full thesaurus.
"""

from __future__ import annotations

import re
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

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SPACE = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _SPACE.sub(" ", text.lower().replace("-", " ").replace("_", " ")).strip()


def _build_index() -> dict[str, tuple[str, ...]]:
    """Map each normalised member to the other members of its group."""
    index: dict[str, list[str]] = {}
    for group in SYNONYM_GROUPS:
        members = tuple(dict.fromkeys(_norm(m) for m in group if _norm(m)))
        for member in members:
            bucket = index.setdefault(member, [])
            for other in members:
                if other != member and other not in bucket:
                    bucket.append(other)
    return {k: tuple(v) for k, v in index.items()}


_INDEX = _build_index()
_PHRASES = tuple(sorted(
    (key for key in _INDEX if " " in key),
    key=lambda p: (-len(p), p),
))


def synonyms_of(term: str) -> tuple[str, ...]:
    """Synonym phrases for *term* (a word or a known phrase), or empty."""
    return _INDEX.get(_norm(term), ())


def _query_keys(query: str) -> list[str]:
    """Surface keys to look up: multi-word phrases found in *query*, then words."""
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
    # Also consider words that sat inside a matched phrase, so "annual leave"
    # still looks up "leave" only when we did not already consume the phrase.
    # Phrase keys are enough: synonyms_of("annual leave") covers the group.
    return keys


def _word_absent(corpus: "Corpus", word: str) -> bool:
    """True when *word* is not in the corpus under this store's analyzer."""
    if len(word) <= 1:
        return True
    try:
        return corpus.term_chunk_frequency(word) == 0
    except Exception:
        return True


def _key_absent(corpus: "Corpus", key: str) -> bool:
    """True when none of *key*'s analysed terms occur in the corpus."""
    terms = corpus.analyze(key)
    if not terms:
        return all(_word_absent(corpus, w) for w in key.split())
    return all(_word_absent(corpus, w) for w in key.split() if corpus.analyze(w))


def query_terms(corpus: "Corpus", query: str) -> list[str]:
    """BM25 query terms: the analysed query plus in-corpus synonyms of OOV keys.

    Original terms stay first and keep their repeats. Extra terms are
    appended once each, and only when they occur in the corpus, so a query
    whose words already match is scored exactly as before.
    """
    terms = corpus.analyze(query)
    extra: list[str] = []
    seen = set(terms)
    for key in _query_keys(query):
        if not _key_absent(corpus, key):
            continue
        for syn in synonyms_of(key):
            syn_words = [w for w in syn.split() if corpus.analyze(w)]
            if not syn_words:
                continue
            # Add the synonym only when the corpus actually uses it.
            if not any(not _word_absent(corpus, w) for w in syn_words):
                continue
            for term in corpus.analyze(syn):
                if term not in seen:
                    seen.add(term)
                    extra.append(term)
    return terms + extra
