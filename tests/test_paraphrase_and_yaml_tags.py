"""Paraphrase / reworded-query recall, and YAML list tag filtering."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from locus.core import LocusEngine, result_metadata
from locus.demo import NOTES_DIR
from locus.mcp.server import _call_tool
from locus.memory.chunker import _extract_frontmatter
from locus.retrieval.filters import parse_tags, split_tags
from locus.retrieval.synonyms import query_terms

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# YAML frontmatter lists
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,want", [
    ("---\ntags: foo, bar\n---\nBody\n", ["foo", "bar"]),
    ("---\ntags: [foo, bar]\n---\nBody\n", ["foo", "bar"]),
    ("---\ntags: [ foo , BAR ]\n---\nBody\n", ["foo", "BAR"]),
    ('---\ntags: ["Foo", "bar baz"]\n---\nBody\n', ["Foo", "bar baz"]),
    ("---\ntags:\n  - foo\n  - bar\n---\nBody\n", ["foo", "bar"]),
    ("---\ntags:\n- foo\n- bar\n---\nBody\n", ["foo", "bar"]),
    ("---\ntags:\n  - \"Foo\"\n  - 'bar baz'\n---\nBody\n", ["Foo", "bar baz"]),
    ("---\nTags:\n  - Foo\n  - foo\n  - bar\n---\nBody\n", ["Foo", "bar"]),
    ("---\ntags: [\n  foo,\n  bar\n]\n---\nBody\n", ["foo", "bar"]),
    ("---\ntags: rfi, concrete, curtain wall, embeds\n---\nBody\n",
     ["rfi", "concrete", "curtain wall", "embeds"]),
])
def test_frontmatter_reads_yaml_tag_lists(text, want):
    meta, body = _extract_frontmatter(text)
    assert "Body" in body
    assert split_tags(meta.get("tags")) == want
    assert parse_tags(meta.get("tags")) == {t.lower() for t in want}
    assert result_metadata(meta)["tags"] == want


def test_parse_tags_quoted_and_hash_forms():
    assert parse_tags('["Foo", "bar baz"]') == {"foo", "bar baz"}
    assert parse_tags("#ops #infra") == {"ops", "infra"}
    assert parse_tags(["X", "x", "y"]) == {"x", "y"}
    assert parse_tags("[]") == set()


def _index_tagged(tmp_path, files: dict[str, str]) -> LocusEngine:
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, text in files.items():
        (docs / name).write_text(text)
    # Extra docs so the store is not tiny and BM25 IDF is the normal formula.
    (docs / "other.md").write_text("# Other\n\nUnrelated notes about databases and backups.\n")
    (docs / "other2.md").write_text("# More\n\nNetworking notes with no tags at all.\n")
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(docs)
    return eng


_TAG_NOTES = {
    "block.md": "---\ntags:\n  - ops\n  - Runbook\n---\n# Pump\n\nThe pump valve was replaced on Tuesday.\n",
    "flow.md": "---\ntags: [ops, Runbook]\n---\n# Valve\n\nThe pump valve checklist lives here.\n",
    "quoted.md": '---\ntags:\n  - "ops"\n  - "Runbook"\n---\n# Quoted\n\nThe pump valve was inspected.\n',
    "comma.md": "---\ntags: ops, Runbook\n---\n# Comma\n\nThe pump valve spare is in cage B.\n",
    "other_tag.md": "---\ntags:\n  - billing\n---\n# Invoice\n\nThe pump invoice is unrelated billing text.\n",
}


def test_tag_filter_matches_block_and_flow_yaml_lists(tmp_path):
    eng = _index_tagged(tmp_path, _TAG_NOTES)
    hits = eng.retrieve("pump valve", limit=10, use_cache=False, filters={"tags": ["ops"]})
    paths = {h.doc_path for h in hits}
    assert {"block.md", "flow.md", "quoted.md", "comma.md"} <= paths
    assert "other_tag.md" not in paths
    mixed = eng.retrieve("pump valve", limit=10, use_cache=False, filters={"tags": ["OPS", "runbook"]})
    assert {h.doc_path for h in mixed} == {"block.md", "flow.md", "quoted.md", "comma.md"}
    any_tags = eng.retrieve("pump valve", limit=10, use_cache=False, filters={"tags_any": ["billing"]})
    assert {h.doc_path for h in any_tags} == {"other_tag.md"}


def test_mcp_and_http_tag_filter_reads_yaml_block_lists(tmp_path):
    eng = _index_tagged(tmp_path, _TAG_NOTES)
    out = _call_tool(
        "locus_retrieve",
        {"query": "pump valve", "limit": 10, "track": False, "filters": {"tags": ["ops"]}},
        engine=eng,
    )
    paths = {r["doc_path"] for r in out["results"]}
    assert {"block.md", "flow.md", "quoted.md"} <= paths
    block = next(r for r in out["results"] if r["doc_path"] == "block.md")
    assert block["tags"] == ["ops", "Runbook"]


def test_cli_tag_filter_reads_yaml_block_lists(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, text in _TAG_NOTES.items():
        (docs / name).write_text(text)
    (docs / "other.md").write_text("# Other\n\nUnrelated notes about databases.\n")
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    store = tmp_path / ".locus"
    subprocess.run(
        [sys.executable, "-m", "locus", "--store", str(store), "index", str(docs)],
        check=True, capture_output=True, env=env,
    )
    out = subprocess.run(
        [sys.executable, "-m", "locus", "--store", str(store), "retrieve", "pump valve",
         "--limit", "10", "--raw", "--tag", "ops"],
        check=True, capture_output=True, text=True, env=env,
    ).stdout
    paths = {r["doc_path"] for r in json.loads(out)}
    assert {"block.md", "flow.md", "quoted.md", "comma.md"} <= paths
    assert "other_tag.md" not in paths


def test_explain_shows_block_list_tags(tmp_path):
    eng = _index_tagged(tmp_path, _TAG_NOTES)
    hit = eng.retrieve("pump valve", limit=5, use_cache=False, filters={"path": "block.md"})[0]
    fm = eng.explain(hit.chunk_id, "pump valve")["frontmatter"]
    assert fm["tags"] == ["ops", "Runbook"]


# ---------------------------------------------------------------------------
# YAML comments and unterminated inline lists
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,want", [
    # A comment after a block-list item is not part of the tag.
    ("---\ntags:\n  - a # note\n  - b\n---\nBody\n", ["a", "b"]),
    ('---\ntags:\n  - "a b" # note\n  - b\n---\nBody\n', ["a b", "b"]),
    ("---\ntags:\n  - don't # note\n  - b\n---\nBody\n", ["don't", "b"]),
    ("---\r\ntags:\r\n  - a # note\r\n  - b\r\n---\r\nBody\r\n", ["a", "b"]),
    # A comment after an inline list does not break it.
    ("---\ntags: [a, b] # note\n---\nBody\n", ["a", "b"]),
    ("---\r\ntags: [a, b] # note\r\n---\r\nBody\r\n", ["a", "b"]),
    ('---\ntags: ["x, y", "c[d]"] # note\n---\nBody\n', ["x, y", "c[d]"]),
    ("---\ntags: [a, b] # see ]\n---\nBody\n", ["a", "b"]),
    # Comments in multi-line inline lists.
    ("---\ntags: [\n  a,\n  b\n] # note\n---\nBody\n", ["a", "b"]),
    ("---\ntags: [a,\n  b] # note\n---\nBody\n", ["a", "b"]),
    ("---\ntags: [\n  a, # note\n  b\n]\n---\nBody\n", ["a", "b"]),
])
def test_frontmatter_tag_lists_drop_trailing_comments(text, want):
    meta, _ = _extract_frontmatter(text)
    assert meta.get("tags") == want
    if not any("," in t for t in want):
        # split_tags re-splits a list item that contains a comma (filters.py);
        # that is separate from comment handling and not changed here.
        assert split_tags(meta.get("tags")) == want


def test_comment_after_inline_list_does_not_swallow_next_field():
    meta, _ = _extract_frontmatter("---\ntags: [a, b] # note\ntitle: X\n---\nBody\n")
    assert meta == {"tags": ["a", "b"], "title": "X"}
    meta, _ = _extract_frontmatter("---\ntags: [\n  a,\n  b\n] # note\ntitle: X\n---\nBody\n")
    assert meta == {"tags": ["a", "b"], "title": "X"}


@pytest.mark.parametrize("text,want", [
    # A # inside quotes stays.
    ('---\ntags:\n  - "a # b"\n---\nBody\n', ["a # b"]),
    ("---\ntags:\n  - 'a # b'\n---\nBody\n", ["a # b"]),
    ('---\ntags: ["a # b", c]\n---\nBody\n', ["a # b", "c"]),
    ('---\ntags: ["a # b", c] # note\n---\nBody\n', ["a # b", "c"]),
    # A # with no whitespace before it stays (C#, and #tag style at item start).
    ("---\ntags:\n  - C#\n  - b\n---\nBody\n", ["C#", "b"]),
    ("---\ntags: [C#, b] # note\n---\nBody\n", ["C#", "b"]),
    ("---\ntags:\n  - #ops\n  - b\n---\nBody\n", ["#ops", "b"]),
    ("---\ntags: [#ops, b]\n---\nBody\n", ["#ops", "b"]),
    ("---\ntags:\n  - a# note\n---\nBody\n", ["a# note"]),
])
def test_frontmatter_tags_keep_hash_inside_quotes_or_without_space(text, want):
    meta, _ = _extract_frontmatter(text)
    assert meta.get("tags") == want


def test_plain_scalar_keeps_trailing_comment_text():
    # Comment stripping applies to list values only; scalars are unchanged.
    meta, _ = _extract_frontmatter("---\ntitle: X # note\n---\nBody\n")
    assert meta == {"title": "X # note"}


@pytest.mark.parametrize("text", [
    "---\ntags: [a,\ntitle: X\n---\nBody\n",
    "---\r\ntags: [a,\r\ntitle: X\r\n---\r\nBody\r\n",
    "---\ntags: [a,\n  title: X\n---\nBody\n",
    "---\ntags: [a,\n\ntitle: X\n---\nBody\n",
    "---\ntags: [a,\ntitle: X\nfoo: [b]\n---\nBody\n",
])
def test_unterminated_inline_list_keeps_following_fields(text):
    meta, _ = _extract_frontmatter(text)
    assert meta.get("title") == "X"
    # The unterminated list keeps the items written before the next key.
    assert meta.get("tags") == ["a"]
    assert not any("title" in t for t in split_tags(meta.get("tags")))


def test_unterminated_inline_list_at_end_of_frontmatter():
    meta, body = _extract_frontmatter("---\ntags: [a, b\n---\nBody\n")
    assert meta == {"tags": ["a", "b"]}
    assert body == "Body"


def test_valid_multiline_inline_lists_still_work():
    meta, _ = _extract_frontmatter("---\ntags: [\n  a,\n  b\n]\ntitle: X\n---\nBody\n")
    assert meta == {"tags": ["a", "b"], "title": "X"}
    # An item containing a colon is not mistaken for the next key.
    meta, _ = _extract_frontmatter("---\ntags: [\n  a: b,\n  c\n]\ntitle: X\n---\nBody\n")
    assert meta == {"tags": ["a: b", "c"], "title": "X"}
    meta, _ = _extract_frontmatter("---\ntags: [a,\n  b\n]\ntitle: X\n---\nBody\n")
    assert meta == {"tags": ["a", "b"], "title": "X"}


def test_tag_filter_matches_commented_tag_lists(tmp_path):
    eng = _index_tagged(tmp_path, {
        "block_comment.md": "---\ntags:\n  - ops # main\n  - Runbook\n---\n# Pump\n\nThe pump valve was replaced on Tuesday.\n",
        "flow_comment.md": "---\ntags: [ops, Runbook] # main\n---\n# Valve\n\nThe pump valve checklist lives here.\n",
    })
    hits = eng.retrieve("pump valve", limit=10, use_cache=False, filters={"tags": ["ops"]})
    assert {h.doc_path for h in hits} == {"block_comment.md", "flow_comment.md"}


# ---------------------------------------------------------------------------
# Paraphrase / reworded questions
# ---------------------------------------------------------------------------

def test_query_terms_leave_in_vocabulary_queries_unchanged(tmp_path):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    q = "annual leave allowance"
    assert query_terms(eng.corpus, q) == eng.corpus.analyze(q)
    q = "restore database from backup"
    assert query_terms(eng.corpus, q) == eng.corpus.analyze(q)


def test_paraphrase_vacation_finds_annual_leave_notes(tmp_path):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    hits = eng.retrieve("vacation allowance", limit=5, use_cache=False)
    assert hits, "reworded question should retrieve the annual-leave notes"
    assert any("time-off" in h.doc_path for h in hits)
    pto = eng.retrieve("how many PTO days do staff get", limit=5, use_cache=False)
    assert pto and any("time-off" in h.doc_path for h in pto)


def test_paraphrase_does_not_invent_hits_for_unknown_words(tmp_path):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    assert eng.retrieve("sabbatical stipend", limit=5, use_cache=False) == []
    assert eng.retrieve("xyzzy plugh", limit=5, use_cache=False) == []


def test_exact_match_still_ranks_the_restore_runbook_first(tmp_path):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    hits = eng.retrieve("restore database from backup", limit=3, use_cache=False)
    assert hits[0].doc_path == "runbooks/restore-database.md"
    assert hits[0].provenance == "bm25"


def test_mcp_paraphrase_retrieve(tmp_path):
    eng = LocusEngine(store_path=tmp_path / ".locus")
    eng.index(NOTES_DIR)
    out = _call_tool(
        "locus_retrieve",
        {"query": "vacation allowance", "limit": 5, "track": False},
        engine=eng,
    )
    assert out["results"]
    assert any("time-off" in r["doc_path"] for r in out["results"])
