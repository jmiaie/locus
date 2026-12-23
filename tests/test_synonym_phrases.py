"""Synonym expansion for missing query words: phrase matching and ranking.

The earlier default-on expansion (PR #59, commit 9d9ada6) added every word of
a multi-word synonym as a separate search term, and scored guessed synonyms
like words the user typed. These tests pin the corrected behaviour:

* a multi-word synonym counts only when the whole phrase is in a chunk;
* chunks matching the user's own words rank above chunks matching only
  guessed synonyms;
* RM3 builds its model from the user's own words only.
"""
import pytest

from locus.core import LocusEngine
from locus.demo import NOTES_DIR
from locus.retrieval.synonyms import query_terms, synonym_expansions

MODES = [None, "rm3"]


def _engine(tmp_path, files, name="docs"):
    docs = tmp_path / name
    docs.mkdir()
    for fname, text in files.items():
        path = docs / fname
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    eng = LocusEngine(store_path=tmp_path / f"{name}.locus")
    eng.index(docs)
    return eng


def _paths(eng, query, mode=None, **kw):
    opts = {"expansion": mode} if mode else {}
    opts.update(kw)
    return [h.doc_path for h in eng.retrieve(query, limit=10, use_cache=False, **opts)]


# Dai's review probes (made-up notes), reproduced at 9d9ada6.
V1 = {
    "kitchen.md": "# Kitchen\n\nThe kitchen has a new coffee machine.\n",
    "report.md": "# Finance\n\nThe annual revenue report is due in March.\n",
}
V2 = {
    "database.md": (
        "# Database\n\nThe database runs on a server in rack four. We keep notes about the "
        "database, its owners, its size and its monthly cost here.\n"
    ),
    "hr.md": "# HR\n\nHR incident form. Report an incident to HR.\n",
    "kitchen.md": "# Kitchen\n\nThe kitchen has a new coffee machine.\n",
}


# ---------------------------------------------------------------------------
# Wrong match 1: one word of a multi-word synonym
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_partial_phrase_is_not_a_match(tmp_path, mode):
    eng = _engine(tmp_path, V1)
    # "annual" alone is not "annual leave".
    assert _paths(eng, "vacation", mode) == []
    assert _paths(eng, "pto", mode) == []


@pytest.mark.parametrize("mode", MODES)
def test_whole_phrase_still_matches(tmp_path, mode):
    files = dict(V1, **{"leave.md": "# Time off\n\nStaff get 25 days of annual leave.\n"})
    eng = _engine(tmp_path, files)
    assert _paths(eng, "vacation", mode) == ["leave.md"]


@pytest.mark.parametrize("mode", MODES)
def test_unrelated_notes_sharing_one_phrase_word_do_not_match(tmp_path, mode):
    files = {
        "annual-review.md": "# Reviews\n\nThe annual review cycle starts in November.\n",
        "leave-form.md": "# Forms\n\nSick leave needs a leave form from HR.\n",
        "holiday.md": "# Office\n\nThe holiday party is in December, in the hall.\n",
        "kitchen.md": "# Kitchen\n\nThe kitchen has a new coffee machine.\n",
        "timeoff.md": "# Time off\n\nAnnual leave is booked in the People tool.\n",
    }
    eng = _engine(tmp_path, files)
    # Notes with "annual", "leave" or "holiday" alone share one word with
    # "annual leave" / "holiday leave" but do not contain the phrase.
    assert _paths(eng, "vacation", mode) == ["timeoff.md"]


# ---------------------------------------------------------------------------
# Wrong match 2: a guessed synonym outranking the user's own words
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_own_words_rank_above_guessed_synonyms(tmp_path, mode):
    eng = _engine(tmp_path, V2)
    paths = _paths(eng, "database outage", mode)
    assert paths[0] == "database.md"
    assert "hr.md" in paths  # still found, as a synonym-only hit
    assert paths.index("database.md") < paths.index("hr.md")


@pytest.mark.parametrize("mode", MODES)
def test_own_word_hit_stays_first_even_with_many_synonym_hits(tmp_path, mode):
    files = {
        "database.md": "# Database\n\nThe database runs on a server in rack four.\n",
        "hr1.md": "# HR\n\nIncident incident incident report for HR.\n",
        "hr2.md": "# HR two\n\nAnother incident, incident, incident.\n",
        "kitchen.md": "# Kitchen\n\nThe kitchen has a new coffee machine.\n",
    }
    eng = _engine(tmp_path, files)
    assert _paths(eng, "database outage", mode)[0] == "database.md"


def test_rm3_model_uses_only_the_users_words(tmp_path):
    from locus.retrieval.prf import RM3Config, expansion_model

    eng = _engine(tmp_path, V2)
    model = expansion_model(eng.corpus, "database outage", RM3Config())
    # "incident" is the guessed synonym of "outage"; "outag" is the user's own word.
    assert "incident" not in model and "incid" not in model
    assert "databas" in model


def test_synonym_only_query_still_returns_synonym_hits(tmp_path):
    # Known limit, kept visible: with no word of the user's own in the corpus,
    # a one-word synonym with another sense ("incident") is still returned.
    eng = _engine(tmp_path, V2)
    assert _paths(eng, "outage") == ["hr.md"]


# ---------------------------------------------------------------------------
# Trailing punctuation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("query", ["log out?", "log out.", "(log out)", "log out!", "logout?"])
def test_phrase_keys_survive_trailing_punctuation(tmp_path, query, mode):
    files = {
        "session.md": "# Session\n\nUse the sign out link at the top right to end your session.\n",
        "kitchen.md": "# Kitchen\n\nThe kitchen has a new coffee machine.\n",
    }
    eng = _engine(tmp_path, files)
    # Neither "log" nor "logout" occurs, so the synonym "sign out" is used.
    assert _paths(eng, query, mode) == ["session.md"]


@pytest.mark.parametrize("query", ["vacation?", "vacation.", "vacation,"])
def test_word_keys_survive_trailing_punctuation(tmp_path, query):
    files = dict(V1, **{"leave.md": "# Time off\n\nStaff get 25 days of annual leave.\n"})
    eng = _engine(tmp_path, files)
    assert _paths(eng, query) == ["leave.md"]


# ---------------------------------------------------------------------------
# Recall the original change was made for (demo notes)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("query", ["vacation allowance", "vacation", "pto", "how many PTO days do staff get"])
def test_demo_paraphrases_find_time_off_notes(tmp_path, query, mode):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    paths = _paths(eng, query, mode)
    assert paths and all("time-off" in p for p in paths[:2]), paths


def test_demo_unknown_words_stay_empty(tmp_path):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    assert _paths(eng, "sabbatical stipend") == []
    assert _paths(eng, "xyzzy plugh") == []


def test_in_vocabulary_query_is_not_expanded(tmp_path):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    for q in ("annual leave allowance", "restore database from backup", "holiday leave"):
        assert synonym_expansions(eng.corpus, q) == []
        assert query_terms(eng.corpus, q) == eng.corpus.analyze(q)
    assert _paths(eng, "restore database from backup")[0] == "runbooks/restore-database.md"


# ---------------------------------------------------------------------------
# Legacy backend and stemmed analyzers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_legacy_backend_checks_phrases_too(tmp_path, mode):
    docs = tmp_path / "docs"
    docs.mkdir()
    for fname, text in dict(V1, **{"leave.md": "# Time off\n\nStaff get annual leave.\n"}).items():
        (docs / fname).write_text(text)
    eng = LocusEngine(store_path=tmp_path / ".locus", index_backend="legacy")
    eng.index(docs)
    if eng.corpus.backend != "legacy":
        pytest.skip("legacy backend not in use")
    assert _paths(eng, "vacation", mode) == ["leave.md"]


# ---------------------------------------------------------------------------
# Known limit: vocabulary is checked over the whole store, before filters
# ---------------------------------------------------------------------------

def test_filter_limit_is_documented(tmp_path):
    files = {
        "photos/vacation-photos.md": "# Photos\n\nVacation photos from the summer trip.\n",
        "hr/policy.md": "# Policy\n\nAnnual leave is booked in the People tool.\n",
        "kitchen.md": "# Kitchen\n\nThe kitchen has a new coffee machine.\n",
    }
    eng = _engine(tmp_path, files)
    # "vacation" occurs in the photo note, so it is not expanded, even when a
    # filter keeps only the HR folder. Documented limit, not a regression.
    assert _paths(eng, "vacation", filters={"path": "hr/*"}) == []
