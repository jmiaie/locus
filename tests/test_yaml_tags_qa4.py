"""QA round 4 (d7555492): stray quotes at the start of a list item, commas inside
quoted values that hold a '#', nested [[foo]], apostrophes at the start of a tag,
and filter values with spaces."""
import pytest

from locus.core import LocusEngine
from locus.memory.chunker import _extract_frontmatter
from tests.test_yaml_tags_qa3 import (
    _index,
    _match,
    _note,
    _rewrite_frontmatter,
    _stored,
)


def _fm(fm: str):
    return _extract_frontmatter(_note(fm))[0].get("tags")


# Item 1: a quote at the start of an item opens a quoted item only when it
# closes properly, so '90s, 'tis or 5" is ordinary text and the list still closes.
STRAY = {
    "years_start.md": "tags: ['90s, ops]",
    "years_last.md": "tags: [ops, '90s]",
    "n_mid.md": "tags: [rock, 'n roll, ops]",
    "tis.md": "tags: ['tis, ops]",
    "dq_start.md": 'tags: ["90s, ops]',
    "ml_years.md": "tags: [\n  '90s,\n  ops\n]",
    "ml_dq.md": 'tags: [\n  "90s,\n  ops\n]',
}


@pytest.mark.parametrize("doc", sorted(STRAY))
def test_stray_quote_at_item_start_does_not_swallow_closing_bracket(tmp_path, doc):
    eng = _index(tmp_path, STRAY)
    stored = _stored(eng, doc)
    assert isinstance(stored, list), stored
    assert all(not item.endswith("]") for item in stored), stored
    assert doc in _match(eng, "ops"), (doc, stored)


def test_stray_quote_items_are_kept_as_written(tmp_path):
    eng = _index(tmp_path, STRAY)
    assert _stored(eng, "years_start.md") == ["'90s", "ops"]
    assert _stored(eng, "years_last.md") == ["ops", "'90s"]
    assert _stored(eng, "n_mid.md") == ["rock", "'n roll", "ops"]
    assert _stored(eng, "dq_start.md") == ['"90s', "ops"]
    assert _stored(eng, "ml_years.md") == ["'90s", "ops"]


def test_properly_quoted_items_still_close_the_list():
    assert _fm("tags: ['90s', ops]") == ["'90s'", "ops"]
    assert _fm('tags: ["a, b", ops] # note') == ['"a, b"', "ops"]
    assert _fm("tags: ['it''s', ops]") == ["'it''s'", "ops"]


def test_block_list_items_are_not_affected_by_stray_quotes(tmp_path):
    eng = _index(tmp_path, {"blk.md": "tags:\n  - '90s\n  - ops"})
    assert _stored(eng, "blk.md") == ["'90s", "ops"]
    assert _match(eng, "ops") == {"blk.md"}


# Item 2: a word followed by a comma inside a quoted value that holds a '#'.
QCOMMA = {
    "qs.md": "tags: \"foo, #bar, baz\"",
    "qs2.md": "tags: 'baz, #bar, foo'",
    "ql.md": 'tags: ["foo, #bar, baz", x]',
    "ql2.md": 'tags: ["#foo, #bar, #baz", x]',
}


@pytest.mark.parametrize("doc", sorted(QCOMMA))
def test_quoted_value_with_hash_and_commas_matches_each_word(tmp_path, doc):
    eng = _index(tmp_path, QCOMMA)
    for q in ("foo", "bar", "#bar", "baz"):
        assert doc in _match(eng, q), (doc, q)
        assert doc in _match(eng, q, any_tag=True), (doc, q)
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, doc, {"tags": QCOMMA[doc].split("tags: ", 1)[1]})
    eng = LocusEngine(store_path=store)
    assert doc in _match(eng, "bar"), (doc, "unsynced")


# Item 3: [[foo]] is stored as the one item "[foo]" and matched foo on 1.7.0.
def test_nested_single_item_list_matches_inner_tag(tmp_path):
    eng = _index(tmp_path, {
        "nested.md": "tags: [[foo]]",
        "triple.md": "tags: [[[foo]]]",
        "hash.md": "tags: [[#foo]]",
        "plus.md": "tags: [[foo], ops]",
        "quoted.md": 'tags: ["[[foo]]"]',
    })
    assert _stored(eng, "nested.md") == ["[foo]"]
    assert _match(eng, "foo") == {"nested.md", "triple.md", "hash.md"}
    assert "nested.md" in _match(eng, "[foo]")
    # [[foo], ops] did not match foo on 1.7.0, and a quoted "[[foo]]" is the text.
    assert "plus.md" not in _match(eng, "foo")
    assert "quoted.md" not in _match(eng, "foo")
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "nested.md", {"tags": "[[foo]]"})
    eng = LocusEngine(store_path=store)
    assert "nested.md" in _match(eng, "foo")


# Item 4: 1.7.0 dropped quotes at the ends of a tag, so '90s also matched 90s.
def test_tag_starting_with_apostrophe_also_matches_without_it(tmp_path):
    eng = _index(tmp_path, {
        "years.md": "tags: ['90s, ops]",
        "last.md": "tags: [ops, '90s]",
        "trail.md": "tags: [rock', ops]",
        "qrock.md": "tags: ['rock', ops]",
    })
    assert _match(eng, "90s") == {"years.md", "last.md"}
    assert _match(eng, "'90s") == {"years.md", "last.md"}
    assert "trail.md" in _match(eng, "rock")
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "years.md", {"tags": "['90s, ops]"})
    eng = LocusEngine(store_path=store)
    assert "years.md" in _match(eng, "90s")


# Decided: a filter value with spaces is one tag.
def test_filter_value_with_spaces_is_one_tag(tmp_path):
    eng = _index(tmp_path, {"list.md": "tags: [foo, bar]", "hash.md": 'tags: "#foo #bar"'})
    for q in ("foo bar", "#foo #bar"):
        assert _match(eng, q) == set(), q
        assert _match(eng, q, any_tag=True) == set(), q
    assert _match(eng, "foo, bar") == {"list.md", "hash.md"}
    assert _match(eng, "foo, bar", any_tag=True) == {"list.md", "hash.md"}
    both = eng.retrieve("pump valve", limit=50, use_cache=False, filters={"tags": ["foo", "bar"]})
    assert {h.doc_path for h in both} == {"list.md", "hash.md"}


# Item 1 with a comment after the list: the comment is still dropped.
STRAY_COMMENT = {
    "sc1.md": "tags: ['tis, ops] #note",
    "sc2.md": 'tags: ["tis,,#baz]  # c',
    "sc3.md": "tags: [[foo],'90s] # comment line",
    "sc4.md": 'Tags: ["90s, ops,ops,bar ops,baz] #note',
}


def test_stray_quote_list_with_trailing_comment_is_still_a_list(tmp_path):
    eng = _index(tmp_path, STRAY_COMMENT)
    for doc in STRAY_COMMENT:
        stored = _stored(eng, doc)
        assert isinstance(stored, list), (doc, stored)
        assert all(not item.endswith(("] #note", "]  # c", "] # comment line")) for item in stored), (doc, stored)
        assert all(item not in ("note", "c", "comment", "line") for item in stored), (doc, stored)
    assert _match(eng, "ops") == {"sc1.md", "sc4.md"}
    assert "sc2.md" in _match(eng, "baz")
    assert "sc3.md" in _match(eng, "[foo]")


# A store built by 1.7.0 keeps a stray-quote list as written, ['tis, ops].
# 1.7.0 split it on whitespace only, so it also matched the item with its
# leading apostrophe, --tag "'tis" or --tag "'90s", until the store is synced.
def test_unsynced_store_matches_item_with_its_leading_apostrophe(tmp_path):
    eng = _index(tmp_path, {"anchor.md": "tags: [ops]"})
    store = tmp_path / ".locus"
    old = {
        "tis.md": "['tis, ops]",
        "years.md": "['90s, ops]",
        "last.md": "[ops, '90s]",
        "trail.md": "[rock', ops]",
        "dq.md": '["tis, ops]',
    }
    docs = tmp_path / "docs"
    for doc, tags in old.items():
        (docs / doc).write_text(_note("tags: " + tags))
    eng.index(docs)
    for doc, tags in old.items():
        _rewrite_frontmatter(store, doc, {"tags": tags})
    eng = LocusEngine(store_path=store)
    assert _stored(eng, "tis.md") == "['tis, ops]"
    assert _match(eng, "'tis") == {"tis.md"}
    assert _match(eng, "'90s") == {"years.md", "last.md"}
    assert "years.md" in _match(eng, "90s")
    assert "trail.md" in _match(eng, "rock'")
    assert "dq.md" in _match(eng, '"tis')
