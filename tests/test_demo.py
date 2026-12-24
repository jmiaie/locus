"""`locus demo`: the sample notes, the four worked examples and the command itself."""
import io
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from locus import demo
from locus.demo import EXAMPLES, LIMITS, MARKER, NOTES_DIR

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    target = tmp_path_factory.mktemp("demo") / "locus-demo"
    notes, store, created = demo.prepare(target)
    assert created
    eng, indexed = demo.open_engine(notes, store)
    assert indexed["files"] == len(list(NOTES_DIR.rglob("*.md")))
    return eng


def test_sample_notes_ship_inside_the_package():
    notes = sorted(p.relative_to(NOTES_DIR).as_posix() for p in NOTES_DIR.rglob("*.md"))
    assert len(notes) == 14
    assert "handbook/time-off-2026.md" in notes
    assert (NOTES_DIR.parent / "ABOUT.md").exists()


def test_sample_text_has_no_long_dashes():
    for path in [*NOTES_DIR.rglob("*.md"), NOTES_DIR.parent / "ABOUT.md"]:
        assert not re.search("[–—]", path.read_text(encoding="utf-8")), path


@pytest.mark.parametrize("example", EXAMPLES, ids=[e.key for e in EXAMPLES])
def test_each_example_returns_what_it_describes(engine, example):
    results = demo.run_example(engine, example)
    assert demo.check(example, results) == []
    for res in results:
        assert res.hits, res.run.label
        for hit in res.hits:
            assert hit.narrative and hit.doc_path and hit.chunk_id


def test_read_loop_example_searches_for_the_runbook_id(engine):
    follow = next(e for e in EXAMPLES if e.key == "follow")
    plain, read = demo.run_example(engine, follow)
    assert plain.steps == [] and not any(h.followup for h in plain.hits)
    assert any("RB-03" in step for step in read.steps)
    # The runbook is the first hit the follow-up search adds.  (Since the
    # incident's title joined its first section, a deploy runbook chunk can
    # follow it; the example's claim is about the first one.)
    followups = [h.doc_path for h in read.hits if h.followup]
    assert followups and followups[0] == "runbooks/rotate-api-keys.md"


def test_environment_variables_do_not_change_the_examples(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCUS_RETRIEVAL_MODE", "hybrid")
    monkeypatch.setenv("LOCUS_ANALYZER", "plain")
    monkeypatch.setenv("LOCUS_INDEX_EXTENSIONS", "txt")
    monkeypatch.setenv("LOCUS_CHUNKING", '{"chunk_words": 5, "overlap_words": 1}')
    notes, store, _ = demo.prepare(tmp_path / "d")
    eng, indexed = demo.open_engine(notes, store)
    assert indexed["files"] == 14
    for example in EXAMPLES:
        assert demo.check(example, demo.run_example(eng, example)) == []
    import os
    assert os.environ["LOCUS_CHUNKING"].startswith("{")  # left as it was for the caller


def test_stated_limit_is_true_for_the_sample_notes(engine):
    assert "vacation allowance" in LIMITS[0]
    assert "annual leave" in LIMITS[0]
    hits = demo.ask(engine, "vacation allowance").hits
    assert hits and any("time-off" in h.doc_path for h in hits)
    assert demo.ask(engine, "sabbatical stipend").hits == []
    assert demo.ask(engine, "annual leave allowance").hits


def test_ask_accepts_a_free_question_and_overrides(engine):
    res = demo.ask(engine, "who is the final escalation?", limit=2)
    assert 1 <= len(res.hits) <= 2 and res.hits[0].doc_path == "handbook/on-call.md"
    only = demo.ask(engine, "payment provider", filters={"type": "runbook"})
    assert {h.doc_path.split("/")[0] for h in only.hits} == {"runbooks"}


def test_prepare_refuses_a_folder_it_did_not_make(tmp_path):
    (tmp_path / "mine.txt").write_text("keep me")
    with pytest.raises(FileExistsError):
        demo.prepare(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mine.txt"]


def test_prepare_refuses_the_current_folder_and_a_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileExistsError, match="folder of its own"):
        demo.prepare(".")
    assert list(tmp_path.iterdir()) == []
    (tmp_path / "afile").write_text("x")
    with pytest.raises(FileExistsError, match="is a file"):
        demo.prepare(tmp_path / "afile")
    assert demo.run_cli(str(tmp_path / "afile"), out=io.StringIO()) == 2


def test_printed_paths_use_forward_slashes_and_uvx_form_is_detected(monkeypatch):
    from pathlib import PureWindowsPath

    assert demo._q(Path("locus-demo") / ".locus") == "locus-demo/.locus"
    assert demo._q(str(PureWindowsPath("C:/Users/me/locus demo"))) == '"C:\\Users\\me\\locus demo"'
    monkeypatch.setattr(demo.shutil, "which", lambda name: "/home/u/.cache/uv/archive-v0/abc/bin/locus")
    assert demo.cli_name() == "uvx locus-rag"
    monkeypatch.setattr(demo.shutil, "which", lambda name: "/usr/local/bin/locus")
    assert demo.cli_name() == "locus"
    monkeypatch.setattr(demo.shutil, "which", lambda name: None)
    assert demo.cli_name() == "uvx locus-rag"


def test_every_printed_command_runs(tmp_path, monkeypatch):
    """The `$ ...` lines are advice to the reader: each one must be a command that works."""
    import shlex

    monkeypatch.chdir(tmp_path)

    env = {k: v for k, v in os.environ.items() if not k.startswith("LOCUS_")}
    env["PYTHONPATH"] = str(ROOT)
    out = io.StringIO()
    assert demo.run_cli("locus-demo", out=out) == 0  # relative paths are printed relative to cwd
    lines = [ln.strip()[2:] for ln in out.getvalue().splitlines() if ln.strip().startswith("$ ")]
    cli = demo.cli_name()
    ours = [ln for ln in lines if ln.startswith(cli + " ") and "~" not in ln]
    assert len(ours) >= 10
    for line in ours:
        argv = [sys.executable, "-m", "locus", *shlex.split(line[len(cli) + 1:])]
        r = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, (line, r.stderr)


def test_demo_install_lines_name_the_released_package():
    """The demo shipped in 1.4.1.  Its install lines must not go back to a GitHub install."""
    from locus import __version__

    stale = []
    for rel in ("README.md", "docs/demo.md", "space/README.md", "space/app.py", "space/requirements.txt"):
        path = ROOT / rel
        if path.exists() and re.search(r"after (release )?1\.4\.0|git\+https://github\.com/jmiaie/locus",
                                       path.read_text(encoding="utf-8")):
            stale.append(rel)
    assert not stale, f"update the demo's install lines for {__version__} in: {stale} (see space/DEPLOY.md)"


def test_prepare_keeps_edits_until_reset(tmp_path):
    target = tmp_path / "d"
    notes, store, created = demo.prepare(target)
    assert created and (target / MARKER).exists()
    edited = notes / "handbook" / "onboarding.md"
    edited.write_text("# Changed\n\nMy own text.\n")
    (notes / "mine.md").write_text("# Mine\n\nA note I added.\n")
    notes2, _, created2 = demo.prepare(target)
    assert not created2 and edited.read_text().startswith("# Changed") and (notes2 / "mine.md").exists()
    demo.prepare(target, reset=True)
    assert not edited.read_text().startswith("# Changed") and not (notes / "mine.md").exists()


def test_command_quoting_is_double_quoted_for_plain_questions():
    run = EXAMPLES[1].runs[1]
    cmd = demo.command_for(EXAMPLES[1].question, run, "locus-demo/.locus", cli="locus")
    assert cmd == ('locus --store locus-demo/.locus retrieve "how many unused days can I carry over?" '
                   "--limit 1 --in-force 2025-06-01")
    spaced = demo.command_for("a b", run, "my folder/.locus", cli="locus")
    assert '--store "my folder/.locus"' in spaced


def test_run_cli_prints_every_example_and_no_mismatch_note(tmp_path):
    out = io.StringIO()
    assert demo.run_cli(str(tmp_path / "d"), out=out) == 0
    text = out.getvalue()
    for number, example in enumerate(EXAMPLES, 1):
        assert f"{number}. {example.title}" in text
    assert "What this demo does not show" in text and "Your turn" in text
    assert "differ from what the examples describe" not in text
    assert not re.search("[–—]", text)


def test_cli_demo_uses_its_own_folder_and_never_the_default_store(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOCUS_")}
    env["PYTHONPATH"] = str(ROOT)
    r = subprocess.run([sys.executable, "-m", "locus", "demo"], cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in tmp_path.iterdir()) == ["locus-demo"]
    assert (tmp_path / "locus-demo" / "notes" / "runbooks" / "deploy.md").exists()
    assert "RB-03" in r.stdout
    again = subprocess.run([sys.executable, "-m", "locus", "demo"], cwd=tmp_path, env=env,
                           capture_output=True, text=True, timeout=120)
    assert again.returncode == 0 and "Reusing" in again.stdout


def test_cli_demo_refuses_a_foreign_folder(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    r = subprocess.run([sys.executable, "-m", "locus", "demo", "--dir", "docs"], cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 2 and "was not made by 'locus demo'" in r.stderr
    assert sorted(p.name for p in (tmp_path / "docs").iterdir()) == ["a.md"]
