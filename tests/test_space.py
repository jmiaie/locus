"""The browser demo in space/: its handlers, run without a server.  Skipped when Gradio is not installed."""
import importlib.util
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent / "space" / "app.py"

pytest.importorskip("gradio")
if not APP.exists():  # an sdist ships tests/ without space/
    pytest.skip("space/app.py is not part of this checkout", allow_module_level=True)


@pytest.fixture(scope="module")
def app():
    spec = importlib.util.spec_from_file_location("locus_space_app", APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_each_example_button_fills_the_form_and_shows_its_expected_note(app):
    expected = {
        "why": "runbooks/deploy.md",
        "as-of": "handbook/time-off-2025.md",
        "follow": "runbooks/rotate-api-keys.md",
        "filter": "runbooks/rotate-api-keys.md",
    }
    for example in app.demo.EXAMPLES:
        question, as_of, doc_type, read, about, results = app.load_example(example.key)
        assert question == example.question and example.title in about
        assert expected[example.key] in results
    assert "time-off-2026" not in app.load_example("as-of")[5]
    follow = app.load_example("follow")[5]
    assert "search 2: INC-07 RB-03" in follow and "not found by your words" in follow


def test_free_search_validates_its_inputs(app):
    assert "No results" in app.search("vacation allowance", "", "any", False, 5)
    assert "YYYY-MM-DD" in app.search("carry over", "June 2025", "any", False, 5)
    assert "YYYY-MM-DD" in app.search("carry over", "2026-13-45", "any", False, 5)
    assert "any" in app.TYPES and {"runbook", "incident", "policy"} <= set(app.TYPES)
    assert app.search("   ", "", "any", False, 5) == "Type a question first."
    long_query = app.search("payment provider " * 100, "", "not-a-type", True, 8)
    assert "rotate-api-keys" in long_query
    command = re.search(r'retrieve "([^"]*)"', long_query).group(1)
    assert len(command) <= app.MAX_QUERY


def test_a_list_in_a_note_stays_a_list_in_the_quoted_passage(app):
    results = app.load_example("why")[5]
    assert "> - The main branch must have a green CI run.\n> - Do not deploy after 16:00" in results
    assert "run. - Do not deploy" not in results


def test_note_viewer_only_serves_the_sample_notes(app):
    assert len(app.NOTE_PATHS) == 14
    assert app.show_note("../../../etc/passwd") == "Pick a note."
    assert "RB-01" in app.show_note("runbooks/deploy.md")


def test_page_builds_with_private_endpoints(app):
    config = app.app.get_config_file()
    visibility = {d.get("api_visibility") for d in config["dependencies"]}
    assert visibility == {"private"}


def test_page_is_not_server_side_rendered():
    # On a Space, Gradio's server-side rendering gave a blank page; see space/DEPLOY.md.
    source = (Path(__file__).resolve().parent.parent / "space" / "app.py").read_text(encoding="utf-8")
    assert "app.launch(ssr_mode=False)" in source
