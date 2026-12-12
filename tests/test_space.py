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


def test_buttons_are_private_and_only_the_three_agent_tools_are_public(app):
    # Every public endpoint becomes an MCP tool, so the public set is exactly the three read-only tools.
    config = app.app.get_config_file()
    public = {d.get("api_name") for d in config["dependencies"] if d.get("api_visibility") == "public"}
    others = {d.get("api_visibility") for d in config["dependencies"] if d.get("api_visibility") != "public"}
    assert public == {"search_notes", "list_notes", "read_note"}
    assert others == {"private"}


def test_page_is_not_server_side_rendered_and_serves_mcp():
    # On a Space, Gradio's server-side rendering gave a blank page; see space/DEPLOY.md.
    source = (Path(__file__).resolve().parent.parent / "space" / "app.py").read_text(encoding="utf-8")
    assert "app.launch(ssr_mode=False, mcp_server=True)" in source


def test_mcp_search_returns_json_with_the_reason_for_each_hit(app):
    import json

    out = json.loads(app.search_notes("deploy freeze", limit=1))
    assert out["results"][0]["path"] == "runbooks/deploy.md"
    assert out["results"][0]["matched_terms"] and out["results"][0]["why"]
    dated = json.loads(app.search_notes("carry over", in_force_on="2025-06-01"))
    assert "handbook/time-off-2026.md" not in {r["path"] for r in dated["results"]}
    follow = json.loads(app.search_notes("payment provider outage", follow_ids=True))
    assert any("RB-03" in s for s in follow["read_loop_searches"])
    assert json.loads(app.search_notes("zzqq"))["results"] == []
    for bad in ({"in_force_on": "June"}, {"doc_type": "nonsense"}):
        with pytest.raises(app.gr.Error):
            app.search_notes("deploy", **bad)
    with pytest.raises(app.gr.Error):
        app.search_notes("   ")


def test_mcp_note_tools_only_serve_the_sample_notes(app):
    import json

    notes = json.loads(app.list_notes())
    assert len(notes) == 14 and {"path", "type", "title"} <= set(notes[0])
    assert "RB-01" in json.loads(app.read_note("runbooks/deploy.md"))["text"]
    for bad in ("../../../etc/passwd", "/etc/passwd", "", "runbooks"):
        with pytest.raises(app.gr.Error):
            app.read_note(bad)
