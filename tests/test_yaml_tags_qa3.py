"""QA round 3: apostrophes, quoted hash-tag runs, own-line comments, tight comments,
stored list items, and a fixed sample of generated tag formats compared with 1.7.0."""
import json
import sqlite3
from pathlib import Path

import pytest

from locus.core import LocusEngine
from locus.memory.chunker import _extract_frontmatter
from locus.retrieval.filters import parse_tags


def _note(fm: str) -> str:
    return "---\n" + fm + "\n---\n# N\n\nThe pump valve was replaced.\n"


def _index(tmp_path, files: dict[str, str], name="docs") -> LocusEngine:
    docs = tmp_path / name
    docs.mkdir()
    for fname, fm in files.items():
        (docs / fname).write_text(_note(fm))
    (docs / "other.md").write_text("# Other\n\nUnrelated notes about databases.\n")
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(docs)
    return eng


def _match(eng, tag, any_tag=False):
    key = "tags_any" if any_tag else "tags"
    hits = eng.retrieve("pump valve", limit=50, use_cache=False, filters={key: [tag]})
    return {h.doc_path for h in hits}


def _stored(eng, doc):
    return eng.corpus.doc_frontmatter([doc])[doc].get("tags")


def _rewrite_frontmatter(store, doc, frontmatter):
    """Store frontmatter as an older version wrote it."""
    conn = sqlite3.connect(Path(store) / "corpus" / "corpus.sqlite3")
    try:
        rows = conn.execute("SELECT rowid, metadata FROM chunks WHERE doc_path = ?", (doc,)).fetchall()
        assert rows
        for rowid, metadata in rows:
            meta = json.loads(metadata or "{}")
            meta["frontmatter"] = frontmatter
            conn.execute("UPDATE chunks SET metadata = ? WHERE rowid = ?", (json.dumps(meta, sort_keys=True), rowid))
        conn.commit()
    finally:
        conn.close()


# Finding 1: apostrophes inside words are not quotes.
APOS = {
    "apos.md": "tags: [don't, ops]",
    "apos2.md": "tags: [ops, don't, urgent, won't]",
    "apos_block.md": "tags:\n  - ops\n  - don't",
}


def test_apostrophes_in_inline_lists_are_kept(tmp_path):
    meta, _ = _extract_frontmatter(_note("tags: [ops, don't, urgent, won't]"))
    assert meta["tags"] == ["ops", "don't", "urgent", "won't"]
    eng = _index(tmp_path, APOS)
    assert _match(eng, "don't") == {"apos.md", "apos2.md", "apos_block.md"}
    assert _match(eng, "won't") == {"apos2.md"}
    assert _match(eng, "urgent") == {"apos2.md"}
    assert _match(eng, "dont") == set()


def test_apostrophes_in_old_store_inline_lists(tmp_path):
    eng = _index(tmp_path, APOS)
    store = tmp_path / ".locus"
    # Values as 1.7.0 stored them (raw text).
    _rewrite_frontmatter(store, "apos.md", {"tags": "[don't, ops]"})
    _rewrite_frontmatter(store, "apos2.md", {"tags": "[ops, don't, urgent, won't]"})
    eng = LocusEngine(store_path=store)
    assert _match(eng, "don't") == {"apos.md", "apos2.md", "apos_block.md"}
    assert _match(eng, "won't") == {"apos2.md"}


# Finding 2: a quoted run of hash tags.
def test_quoted_hash_tag_run_is_split(tmp_path):
    for fm in ['tags: "#foo #bar"', "tags: '#foo #bar'"]:
        meta, _ = _extract_frontmatter(_note(fm))
        assert parse_tags(meta["tags"]) == {"foo", "bar"}, fm
    eng = _index(tmp_path, {"hashq.md": 'tags: "#foo #bar"', "qmw.md": 'tags: "bar baz"'})
    assert _match(eng, "foo") == {"hashq.md"}
    assert _match(eng, "bar") == {"hashq.md"}
    # A quoted scalar that is not a hash-tag run stays one tag.
    assert _match(eng, "bar baz") == {"qmw.md"}
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "hashq.md", {"tags": '"#foo #bar"'})
    eng = LocusEngine(store_path=store)
    assert _match(eng, "foo") == {"hashq.md"}
    assert _match(eng, "bar") == {"hashq.md"}


# Finding 3: a comment on its own line inside a multi-line inline list.
MLC = "tags: [\n# a comment line\n  foo,\n  bar\n]"


def test_own_line_comment_in_multiline_inline_list(tmp_path):
    meta, _ = _extract_frontmatter(_note(MLC))
    assert meta["tags"] == ["foo", "bar"]
    meta, _ = _extract_frontmatter(_note("tags: [\n#foo,\n  bar\n]"))
    assert meta["tags"] == ["#foo", "bar"]
    eng = _index(tmp_path, {"mlc.md": MLC})
    assert _match(eng, "foo") == {"mlc.md"}
    assert _match(eng, "comment") == set()
    assert _match(eng, "line") == set()


# Finding 4: a comment right after the closing bracket.
def test_comment_right_after_inline_list(tmp_path):
    meta, _ = _extract_frontmatter(_note("tags: [foo, bar]#note"))
    assert meta["tags"] == ["foo", "bar"]
    eng = _index(tmp_path, {"tight.md": "tags: [foo, bar]#note"})
    assert _stored(eng, "tight.md") == ["foo", "bar"]
    assert _match(eng, "foo") == {"tight.md"}
    assert _match(eng, "bar") == {"tight.md"}
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "tight.md", {"tags": "[foo, bar]#note"})
    eng = LocusEngine(store_path=store)
    assert _match(eng, "foo") == {"tight.md"}
    assert _match(eng, "bar") == {"tight.md"}


# Finding 5: stored list items are read as items, not as raw text.
F5 = {
    "h.md": 'tags: ["#foo bar", ops]',
    "d.md": 'tags: ["[draft]", ops]',
    "c.md": 'tags: ["[a, b]", ops]',
    "hb.md": 'tags:\n  - "#foo bar"\n  - ops',
}


def test_stored_list_items_are_not_reread_as_raw_text(tmp_path):
    eng = _index(tmp_path, F5)
    assert _stored(eng, "d.md") == ['"[draft]"', "ops"]
    assert _match(eng, "[draft]") == {"d.md"}
    assert _match(eng, "draft") == set()
    assert _match(eng, "[a, b]") == {"c.md"}
    assert _match(eng, "a") == set()
    for doc in ("h.md", "hb.md"):
        assert _stored(eng, doc) == ['"#foo bar"', "ops"]
    assert _match(eng, "#foo bar") == {"h.md", "hb.md"}
    assert _match(eng, "foo bar") == {"h.md", "hb.md"}
    # 1.7.0 matched the words of a quoted "#foo bar" item.
    assert _match(eng, "foo") == {"h.md", "hb.md"}


def test_old_store_quoted_list_items(tmp_path):
    eng = _index(tmp_path, F5)
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "h.md", {"tags": '["#foo bar", ops]'})
    _rewrite_frontmatter(store, "d.md", {"tags": '["[draft]", ops]'})
    _rewrite_frontmatter(store, "c.md", {"tags": '["[a, b]", ops]'})
    eng = LocusEngine(store_path=store)
    assert _match(eng, "#foo bar") == {"h.md", "hb.md"}
    assert _match(eng, "foo") == {"h.md", "hb.md"}
    assert _match(eng, "[draft]") == {"d.md"}
    assert _match(eng, "[a, b]") == {"c.md"}


# ---------------------------------------------------------------------------
# Fixed sample of generated formats (see the round-qa3 comparison script).
# Each row: frontmatter, tags stored by 1.7.0 (None: 1.7.0 stored no tags),
# and the --tag queries checked.  "lost_ok" names queries 1.7.0 matched but
# the new code does not, with the documented reason.
# ---------------------------------------------------------------------------
SAMPLE = [
    ("tags: [ops, don't, urgent, won't]", "[ops, don't, urgent, won't]", ["don't", "won't", "ops"], []),
    ("tags: [foo, bar]#note", "[foo, bar]#note", ["foo", "bar"], []),
    ('tags: "#foo #bar"', '"#foo #bar"', ["foo", "bar", "#foo"], []),
    ("tags: [\\n# a comment line\\n  foo,\\n  bar\\n]", "[", ["foo"], []),
    ('tags: ["#foo bar", ops]', '["#foo bar", ops]', ["foo", "bar", "foo bar"], []),
    ('tags: ["[draft]", ops]', '["[draft]", ops]', ["[draft]", "ops"], []),
    ('tags: "bar baz"', '"bar baz"', ["bar baz"], ["bar"]),
    ("tags: bar baz", "bar baz", ["bar", "baz"], ["bar baz"]),
    ("tags: [bar baz]", "[bar baz]", ["bar", "bar baz"], []),
    ("tags: ['a, b', c]", "['a, b', c]", ["a", "a, b", "c"], []),
    ("tags: [#foo, #bar]", "[#foo, #bar]", ["foo", "bar"], []),
    ("Tags: [Ops, Bar]", None, ["ops", "bar"], []),
    ("tags:\\n  - ops\\n  - runbook", "", ["ops", "runbook"], []),
    ("tags: [ops, runbook] # main", "[ops, runbook] # main", ["ops", "runbook"], ["main"]),
    ("tags: [foo, Bar], #ops, baz", "[foo, Bar], #ops, baz", ["foo", "bar", "ops", "baz"], []),
    ("tags: [[foo, bar], baz]", "[[foo, bar], baz]", ["foo", "bar", "baz"], []),
    ("tags: [ops, # note\\n  runbook]", "[ops, # note", ["ops", "runbook"], []),
    ("tags: rfi, curtain wall", "rfi, curtain wall", ["rfi", "curtain", "curtain wall"], []),
]
SAMPLE = [(fm.replace("\\n", "\n"), old, qs, ok) for fm, old, qs, ok in SAMPLE]


def _v170_match(old_tags, query):
    """1.7.0 tag matching: split on commas and whitespace, strip quotes and '#'."""
    import re
    if old_tags is None:
        return False
    vals = old_tags if isinstance(old_tags, list) else [old_tags]
    have = set()
    for v in vals:
        have |= {t.strip().strip("'\"#").lower() for t in re.split(r"[,\s]+", str(v).strip().strip("[]"))
                 if t.strip().strip("'\"#")}
    want = {t.strip().strip("'\"#").lower() for t in re.split(r"[,\s]+", query) if t.strip().strip("'\"#")}
    return bool(want) and want <= have


def test_v170_reference_matches_known_values():
    assert _v170_match("[foo, bar]#note", "foo")
    assert not _v170_match('"bar baz"', "qux")
    assert _v170_match('"bar baz"', "bar")


@pytest.mark.parametrize("fm,old,queries,lost_ok", SAMPLE)
def test_generated_sample_keeps_v170_matches(tmp_path, fm, old, queries, lost_ok):
    eng = _index(tmp_path, {"n.md": fm})
    for q in queries:
        if _v170_match(old, q) and q not in lost_ok:
            assert "n.md" in _match(eng, q), (fm, q)
            assert "n.md" in _match(eng, q, any_tag=True), (fm, q)
        if q in lost_ok:
            assert _v170_match(old, q) and "n.md" not in _match(eng, q), (fm, q)


@pytest.mark.parametrize("fm,old,queries,lost_ok", SAMPLE)
def test_generated_sample_unsynced_old_store(tmp_path, fm, old, queries, lost_ok):
    eng = _index(tmp_path, {"n.md": fm})
    if old is None:
        pytest.skip("1.7.0 did not store this key")
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "n.md", {"tags": old})
    eng = LocusEngine(store_path=store)
    for q in queries:
        if _v170_match(old, q) and q not in lost_ok:
            assert "n.md" in _match(eng, q), (fm, q)

# Rules kept after the generated comparison: a tag ending in '#' (C#) also
# matches without it, as 1.7.0 did, and a quoted list item that holds a '#'
# ("a # b") is also matched by its words, as 1.7.0 did.
def test_tag_ending_in_hash_also_matches_without_it(tmp_path):
    eng = _index(tmp_path, {"csharp.md": "tags: [C#, b]", "plainc.md": "tags: c"})
    assert _stored(eng, "csharp.md") == ["C#", "b"]
    assert _match(eng, "c") == {"csharp.md", "plainc.md"}
    assert _match(eng, "C#") == {"csharp.md"}
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "csharp.md", {"tags": "[C#, b]"})
    eng = LocusEngine(store_path=store)
    assert _match(eng, "c") == {"csharp.md", "plainc.md"}


def test_quoted_list_item_with_hash_matches_its_words(tmp_path):
    eng = _index(tmp_path, {"qh.md": 'tags: ["a # b", c]', "qb.md": 'tags: ["bar baz"]'})
    assert _match(eng, "a") == {"qh.md"}
    assert _match(eng, "b") == {"qh.md"}
    assert _match(eng, "a # b") == {"qh.md"}
    # A quoted item without '#' stays one tag.
    assert _match(eng, "bar") == set()
    assert _match(eng, "bar baz") == {"qb.md"}
    store = tmp_path / ".locus"
    _rewrite_frontmatter(store, "qh.md", {"tags": '["a # b", c]'})
    eng = LocusEngine(store_path=store)
    assert _match(eng, "a") == {"qh.md"}
    assert _match(eng, "b") == {"qh.md"}


def test_quoted_filter_with_apostrophe_and_comment_after_quoted_scalar(tmp_path):
    eng = _index(tmp_path, {"ap.md": "tags: [ops, don't]", "qc.md": 'tags: "ops bar" # comment line'})
    assert _match(eng, "'don't'") == {"ap.md"}
    assert _stored(eng, "qc.md") == '"ops bar"'
    assert _match(eng, "ops bar") == {"qc.md"}
    assert _match(eng, "comment") == set()
    assert _match(eng, "line") == set()
