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
    assert plain.steps == []
    assert any("RB-03" in step for step in read.steps)


def test_stated_limit_is_true_for_the_sample_notes(engine):
    assert "vacation allowance" in LIMITS[0]
    assert demo.ask(engine, "vacation allowance").hits == []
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
