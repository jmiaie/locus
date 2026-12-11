"""Default indexing of .txt, .rst, .adoc, .html/.htm and code files (stdlib only)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from locus.core import LocusEngine
from locus.mcp.server import _call_tool
from locus.memory.corpus import iter_index_files
from locus.memory.formats import (
    DEFAULT_EXTENSIONS, adoc_to_markdown, default_extensions, html_to_text, load_text, rst_to_markdown,
)

HTML = """<!doctype html>
<html><head><title>Field guide</title>
<style>.hidden { color: stylesecretword; }</style>
<script>var scriptsecretword = 1;</script>
</head>
<body><h1>Valve inspection</h1>
<p>Inspect every gatevalve monthly &amp; log the result.</p>
<h2>Safety</h2><p>Wear gloves near the pumphouse.</p>
<noscript>noscriptsecretword</noscript>
</body></html>
"""

RST = """Operations manual
=================

Intro paragraph about the rotation schedule.

Night shift
-----------

The nightshift crew checks the reservoir level.

Day shift
---------

The dayshift crew reads the meters.
"""

PY = """# helper module for the pump controller
import math


def pressure(head):
    # convert head to pressure
    return head * 9.81 * math.pi
"""


def _tree(root: Path) -> Path:
    files = {
        "notes.md": "# Notes\n\nThe markdownnote mentions the reservoir.\n",
        "a.txt": "Plain text: the plaintextword appears here.\n# not a heading in a txt file\n",
        "b.rst": RST,
        "c.html": HTML,
        "d.py": PY,
        "sub/E.JSON": '{"settings": {"uppercasejsonword": true, "level": 3}}\n',
        "sub/f.adoc": "= Handbook\n\n== Scope\n\nThe adocword scope section.\n",
        "image.png": "not really an image",
    }
    for name, text in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    (root / "binary.txt").write_bytes(b"binarytxtword\x00\x01\x02 more")
    return root


def _cli(*argv):
    return subprocess.run([sys.executable, "-m", "locus", *argv], capture_output=True, text=True, timeout=120)


@pytest.fixture
def mixed(tmp_path):
    return _tree(tmp_path / "docs")


def _docs(eng):
    return sorted(eng.corpus.list_docs())


EXPECTED_DEFAULT = ["a.txt", "b.rst", "c.html", "d.py", "notes.md", "sub/E.JSON", "sub/f.adoc"]


# --- default file set ----------------------------------------------------------

def test_default_extensions_match_brief():
    for ext in (".md", ".markdown", ".txt", ".rst", ".adoc", ".html", ".htm", ".py", ".js", ".ts", ".tsx",
                ".jsx", ".go", ".rs", ".java", ".rb", ".c", ".h", ".cpp", ".sh", ".sql", ".yaml", ".yml",
                ".toml", ".json"):
        assert ext in DEFAULT_EXTENSIONS
    assert ".pdf" not in DEFAULT_EXTENSIONS and ".docx" not in DEFAULT_EXTENSIONS


def test_index_mixed_folder_default(tmp_path, mixed):
    eng = LocusEngine(store_path=tmp_path / "s")
    result = eng.index(mixed)
    assert _docs(eng) == EXPECTED_DEFAULT
    assert result["files"] == len(EXPECTED_DEFAULT)
    assert result["skipped_binary"] == 1
    for word, doc in [("plaintextword", "a.txt"), ("nightshift", "b.rst"), ("gatevalve", "c.html"),
                      ("pressure", "d.py"), ("uppercasejsonword", "sub/E.JSON"), ("adocword", "sub/f.adoc")]:
        hits = eng.retrieve(word, limit=3, use_links=False)
        assert hits and hits[0].doc_path == doc, word


def test_cli_index_four_types_no_flags(tmp_path):
    src = tmp_path / "four"
    src.mkdir()
    (src / "a.txt").write_text("alpha text file with enough words")
    (src / "b.rst").write_text(RST)
    (src / "c.html").write_text(HTML)
    (src / "d.py").write_text(PY)
    out = _cli("--store", str(tmp_path / "s"), "index", str(src))
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["files"] == 4
    assert "hint" not in out.stderr


def test_explicit_markdown_pattern_only_markdown(tmp_path, mixed):
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(mixed, pattern="**/*.md")
    assert _docs(eng) == ["notes.md"]
    out = _cli("--store", str(tmp_path / "s2"), "index", str(mixed), "--pattern", "**/*.md")
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout)["files"] == 1


def test_env_override_markdown_only(tmp_path, mixed, monkeypatch):
    monkeypatch.setenv("LOCUS_INDEX_EXTENSIONS", "md")
    assert default_extensions() == frozenset({".md"})
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(mixed)
    assert _docs(eng) == ["notes.md"]
    monkeypatch.setenv("LOCUS_INDEX_EXTENSIONS", ".md, txt")
    assert default_extensions() == frozenset({".md", ".txt"})


def test_single_file_path_still_accepted(tmp_path, mixed):
    eng = LocusEngine(store_path=tmp_path / "s")
    assert eng.index(mixed / "c.html")["chunks"] >= 1
    assert eng.index(mixed / "binary.txt") == {"files": 1, "chunks": 0, "triples": 0, "skipped_binary": 1}


# --- extraction -----------------------------------------------------------------

def test_html_excludes_script_and_style(tmp_path, mixed):
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(mixed)
    for secret in ("scriptsecretword", "stylesecretword", "noscriptsecretword"):
        assert not eng.retrieve(secret, limit=5, use_links=False), secret
    hits = eng.retrieve("gatevalve", limit=1, use_links=False)
    assert "gatevalve monthly & log" in hits[0].content


def test_html_to_text_headings_and_entities():
    text = html_to_text(HTML)
    assert text.startswith("# Field guide")
    assert "# Valve inspection" in text and "## Safety" in text
    assert "&amp;" not in text and "& log" in text
    assert "scriptsecretword" not in text and "stylesecretword" not in text
    # A title equal to the h1 is not repeated.
    assert html_to_text("<title>X</title><h1>X</h1><p>body</p>").count("# X") == 1


def test_rst_headings_become_sections(tmp_path, mixed):
    md = rst_to_markdown(RST)
    assert "# Operations manual" in md and "## Night shift" in md and "## Day shift" in md
    assert "=====" not in md
    over = rst_to_markdown("=====\nTitle\n=====\n\nbody\n\nSub\n---\n\nmore")
    assert "# Title" in over and "## Sub" in over
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(mixed)
    with eng.corpus._conn() as conn:
        heads = [r[0] for r in conn.execute(
            "SELECT heading FROM sections WHERE doc_path = 'b.rst' ORDER BY ordinal")]
    assert heads == ["Operations manual", "Night shift", "Day shift"]


def test_adoc_headings():
    assert adoc_to_markdown("= T\n\n== S\n\ntext\n====\nblock\n====") == "# T\n\n## S\n\ntext\n====\nblock\n===="


def test_code_comments_are_not_headings(tmp_path, mixed):
    doc = load_text(mixed / "d.py")
    assert doc.markdown is False and doc.prose is False
    assert load_text(mixed / "a.txt").markdown is False
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(mixed)
    with eng.corpus._conn() as conn:
        heads = {r[0] for r in conn.execute(
            "SELECT heading FROM sections WHERE doc_path IN ('d.py', 'a.txt')")}
    assert heads == {""}


def test_yaml_leading_dashes_not_frontmatter(tmp_path):
    src = tmp_path / "y"
    src.mkdir()
    (src / "c.yaml").write_text("---\nname: yamlfrontword\nreplicas: 3\n---\nkind: Deployment\n")
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(src)
    assert eng.retrieve("yamlfrontword", limit=1, use_links=False)


def test_binary_files_skipped_without_crash(tmp_path, mixed):
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.index(mixed)
    assert "binary.txt" not in eng.corpus.list_docs()
    assert not eng.retrieve("binarytxtword", limit=5, use_links=False)


# --- symlinks and excluded directories --------------------------------------------

@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_symlinked_txt_not_followed_by_default(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside text")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "a.txt").write_text("inside text")
    try:
        (tree / "link.txt").symlink_to(outside / "secret.txt")
    except OSError:
        pytest.skip("cannot create symlinks here")
    names = [p.relative_to(tree).as_posix() for p in iter_index_files(tree)]
    assert names == ["a.txt"]
    assert [p.relative_to(tree).as_posix() for p in iter_index_files(tree, follow_symlinks=True)] == \
        ["a.txt", "link.txt"]


def test_excluded_directories_still_skipped(tmp_path):
    tree = tmp_path / "tree"
    for d in (".git", "node_modules", "__pycache__", ".locus"):
        (tree / d).mkdir(parents=True)
        (tree / d / "x.txt").write_text("excluded text")
        (tree / d / "y.py").write_text("print('excluded')")
    (tree / "keep.py").write_text("print('kept')")
    assert [p.name for p in iter_index_files(tree)] == ["keep.py"]


# --- sync / diff / MCP / watcher use the same file set ---------------------------

def test_default_set_takes_only_markdown_from_environment_and_tool_folders(tmp_path):
    docs = tmp_path / "project"
    (docs / "guide").mkdir(parents=True)
    (docs / "guide" / "setup.md").write_text("# Setup\n\nInstall the gatevalve driver.\n")
    (docs / "guide" / "notes.txt").write_text("Plain notes about the pumphouse.\n")
    (docs / "settings.json").write_text('{"name": "reservoir"}\n')
    for junk in (".venv/lib/python3.12/site-packages/pkg", "venv/lib", ".tox/py312", ".mypy_cache/3.12",
                 ".pytest_cache", ".ruff_cache", ".vscode", ".idea"):
        d = docs / junk
        d.mkdir(parents=True)
        (d / "module.py").write_text("x = 1\n")
        (d / "settings.json").write_text("{}\n")
    (docs / ".venv" / "README.md").write_text("# Vendored readme\n\nIndexed before, still indexed.\n")

    def rel(files):
        return sorted(str(f.relative_to(docs)) for f in files)

    # No pattern: the new file types are skipped inside those folders; Markdown is taken as before.
    assert rel(iter_index_files(docs)) == [".venv/README.md", "guide/notes.txt", "guide/setup.md", "settings.json"]
    # The Markdown-only pattern gives what it always gave.
    assert rel(iter_index_files(docs, "**/*.md")) == [".venv/README.md", "guide/setup.md"]
    # An explicit pattern is not affected by the skip list.
    assert ".venv/lib/python3.12/site-packages/pkg/module.py" in rel(iter_index_files(docs, "**/*.py"))
    # A root that itself sits inside such a folder is indexed normally.
    inner = docs / ".venv" / "lib"
    (inner / "local.txt").write_text("Notes kept next to the environment.\n")
    assert [f.name for f in iter_index_files(inner)] == ["local.txt"]


def test_sync_then_diff_no_spurious_changes(tmp_path, mixed):
    eng = LocusEngine(store_path=tmp_path / "s")
    eng.sync(mixed)
    diff = eng.diff(str(mixed))
    assert diff["new"] == [] and diff["deleted"] == [] and diff["changed"] == []
    assert diff["total_on_disk"] == len(EXPECTED_DEFAULT)
    out = _cli("--store", str(tmp_path / "s"), "diff", str(mixed))
    assert json.loads(out.stdout)["deleted"] == []


def test_mcp_index_sync_diff_default(tmp_path, mixed):
    eng = LocusEngine(store_path=tmp_path / "s")
    out = _call_tool("locus_index", {"path": str(mixed)}, engine=eng)
    assert out["files"] == len(EXPECTED_DEFAULT) and "hint" not in out
    assert _docs(eng) == EXPECTED_DEFAULT
    out = _call_tool("locus_sync", {"path": str(mixed)}, engine=eng)
    assert _docs(eng) == EXPECTED_DEFAULT
    out = _call_tool("locus_diff", {"path": str(mixed)}, engine=eng)
    assert out["new"] == [] and out["deleted"] == []
    out = _call_tool("locus_index", {"path": str(mixed), "pattern": "**/*.md"}, engine=LocusEngine(store_path=tmp_path / "s2"))
    assert out["files"] == 1


def test_watcher_default_matches_index(tmp_path, mixed):
    from locus.watcher import LocusWatcher
    eng = LocusEngine(store_path=tmp_path / "s")
    w = LocusWatcher(eng, mixed, interval=0.01)
    w._cycle()
    assert _docs(eng) == EXPECTED_DEFAULT


# --- zero supported files ----------------------------------------------------------

def test_zero_supported_files_hint(tmp_path):
    src = tmp_path / "pdfs"
    src.mkdir()
    (src / "a.pdf").write_text("x")
    out = _cli("--store", str(tmp_path / "s"), "index", str(src))
    assert json.loads(out.stdout) == {"files": 0, "chunks": 0, "triples": 0}
    assert "0 files matched the default file types" in out.stderr
    assert ".txt" in out.stderr and ".pdf" in out.stderr
    eng = LocusEngine(store_path=tmp_path / "s3")
    res = _call_tool("locus_index", {"path": str(src)}, engine=eng)
    assert "default file types" in res["hint"]


def test_only_binary_files_hint(tmp_path):
    src = tmp_path / "bins"
    src.mkdir()
    (src / "a.txt").write_bytes(b"x\x00y")
    out = _cli("--store", str(tmp_path / "s"), "index", str(src))
    assert json.loads(out.stdout)["skipped_binary"] == 1
    assert "looked binary" in out.stderr


# --- Markdown-only regression ----------------------------------------------------------

MD_DOCS = {
    "handbook.md": "---\ntitle: Handbook\ndate: 2025-02-01\ntags: ops\n---\n# Operations handbook\n\n"
                   "The night crew rotates every two weeks. Maria Chen leads the night crew.\n\n## Escalation\n\n"
                   "Call the duty engineer for any pump alarm. Escalate leaks to the utility desk within 30 minutes.\n\n"
                   "## Tools\n\nUse the #maintenance tag for work orders. See [[Pump station]] for the asset list.\n",
    "pump-station.md": "# Pump station\n\nThe pump station on Elm Road was upgraded in 2024. "
                       "Pump 2 depends on the backup generator.\n\n### Valves\n\nThe main valve was replaced after a leak in March.\n",
    "notes/meeting.md": "Weekly meeting notes without headings. Budget review covered pipe lining on Oak Street "
                        "and smart meters. " + " ".join(f"word{i}" for i in range(500)) + "\n",
}

# Captured on main (2f850bd) with the default pattern **/*.md, before this change.
MD_CHUNKS = [
    ("handbook.md", "43dc09c76cad2131"), ("handbook.md", "a22d0016e8b53bef"),
    ("handbook.md", "f61150f119aed0af"), ("notes/meeting.md", "4f54e6bc16914b9e"),
    ("notes/meeting.md", "fbc9c22e1a91e7f7"), ("pump-station.md", "252ad59dacd3a3f1"),
    ("pump-station.md", "e5a4fddd4b1c32e2"),
]
MD_RESULTS = {
    "night crew": [("handbook.md", "43dc09c76cad2131")],
    "pump alarm escalation": [("handbook.md", "a22d0016e8b53bef"), ("pump-station.md", "e5a4fddd4b1c32e2"),
                              ("handbook.md", "f61150f119aed0af")],
    "valve leak": [("pump-station.md", "252ad59dacd3a3f1"), ("handbook.md", "a22d0016e8b53bef")],
    "pipe lining budget": [("notes/meeting.md", "fbc9c22e1a91e7f7")],
    "generator": [("pump-station.md", "e5a4fddd4b1c32e2")],
}


@pytest.mark.parametrize("pattern", [None, "**/*.md"])
def test_markdown_only_corpus_unchanged(tmp_path, pattern):
    src = tmp_path / "md"
    for name, text in MD_DOCS.items():
        p = src / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    eng = LocusEngine(store_path=tmp_path / "s")
    result = eng.index(src) if pattern is None else eng.index(src, pattern=pattern)
    assert result == {"files": 3, "chunks": 7, "triples": 3}
    with eng.corpus._conn() as conn:
        assert sorted(conn.execute("SELECT doc_path, id FROM chunks").fetchall()) == MD_CHUNKS
    for query, expected in MD_RESULTS.items():
        assert [(c.doc_path, c.chunk_id) for c in eng.retrieve(query, limit=5)] == expected
