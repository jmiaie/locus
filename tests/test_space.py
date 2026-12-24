"""The browser demo in space/: its handlers, run without a server.  Skipped when Gradio is not installed."""
import importlib.util
import json
import os
import re
import time
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent / "space" / "app.py"

pytest.importorskip("gradio")
if not APP.exists():  # an sdist ships tests/ without space/
    pytest.skip("space/app.py is not part of this checkout", allow_module_level=True)


def _load():
    spec = importlib.util.spec_from_file_location("locus_space_app", APP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    # The page deletes every sandbox in its folder at startup, so tests point it at a folder of their own.
    saved = os.environ.get("LOCUS_DEMO_DIR")
    os.environ["LOCUS_DEMO_DIR"] = str(tmp_path_factory.mktemp("sandboxes"))
    # The suite calls the handlers far more often than a visitor would.
    for key, value in (
        ("LOCUS_DEMO_REQUEST_RATE", "100000"),
        ("LOCUS_DEMO_UPLOAD_RATE", "100000"),
        ("LOCUS_DEMO_CREATE_RATE", "100000"),
    ):
        os.environ[key] = value
    try:
        yield _load()
    finally:
        if saved is None:
            os.environ.pop("LOCUS_DEMO_DIR", None)
        else:
            os.environ["LOCUS_DEMO_DIR"] = saved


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
    found = app.search("vacation allowance", "", "any", False, 5)
    assert "time-off-2026" in found
    assert "annual leave" in found
    assert "No results" in app.search("sabbatical stipend", "", "any", False, 5)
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
    assert public == {
        "search_notes",
        "list_notes",
        "read_note",
        "start_sandbox",
        "add_document",
        "search_sandbox",
        "list_sandbox_documents",
        "delete_sandbox",
    }
    assert others == {"private"}


def test_page_is_not_server_side_rendered_and_serves_mcp():
    # On a Space, Gradio's server-side rendering gave a blank page; see space/DEPLOY.md.
    source = (Path(__file__).resolve().parent.parent / "space" / "app.py").read_text(encoding="utf-8")
    launch = re.search(r"app\.launch\((.*?)\n?\s*\)\s*$", source, re.S).group(1)
    assert "ssr_mode=False" in launch and "mcp_server=True" in launch and "max_file_size" in launch
    assert "allowed_paths=[str(SAMPLES_DIR)]" in launch  # only the sample files are served for download


def test_mcp_search_returns_json_with_the_reason_for_each_hit(app):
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
    notes = json.loads(app.list_notes())
    assert len(notes) == 14 and {"path", "type", "title"} <= set(notes[0])
    assert "RB-01" in json.loads(app.read_note("runbooks/deploy.md"))["text"]
    for bad in ("../../../etc/passwd", "/etc/passwd", "", "runbooks"):
        with pytest.raises(app.gr.Error):
            app.read_note(bad)


# ---------------------------------------------------------------------------
# Your own files: the upload sandbox
# ---------------------------------------------------------------------------


def test_agent_sandboxes_are_separate_and_named_only_by_their_id(app):
    a = json.loads(app.start_sandbox())["sandbox_id"]
    b = json.loads(app.start_sandbox())["sandbox_id"]
    assert a != b and len(a) == 32
    app.add_document(a, "plan.md", "# Launch\n\nWe launch the tangerine app on March 3.")
    found = json.loads(app.search_sandbox(a, "tangerine launch"))["results"]
    assert found and found[0]["path"] == "plan.md" and found[0]["matched_terms"]
    with pytest.raises(app.gr.Error, match="no documents"):
        app.search_sandbox(b, "tangerine")
    app.add_document(b, "other.txt", "The kumquat budget is 40 units.")
    assert json.loads(app.search_sandbox(b, "tangerine"))["results"] == []
    assert "tangerine" not in app.list_sandbox_documents(b)
    # The sample index is untouched by uploads.
    assert json.loads(app.search_notes("tangerine"))["results"] == []
    for bad in ("", "0" * 32, "../../etc", "sandbox-" + a, a + "0", None):
        with pytest.raises(app.gr.Error):
            app.list_sandbox_documents(bad)
    app.delete_sandbox(a)
    assert not (app.BOX_BASE / f"sandbox-{a}").exists()
    with pytest.raises(app.gr.Error, match="start_sandbox"):
        app.search_sandbox(a, "tangerine")
    app.delete_sandbox(b)


def test_sandbox_limits_and_names(app):
    s = json.loads(app.start_sandbox())["sandbox_id"]
    stored = json.loads(app.add_document(s, "../../etc/passwd.md", "a note"))["stored_as"]
    assert stored == "passwd.md" and (app.BOX_BASE / f"sandbox-{s}" / "docs" / "passwd.md").exists()
    assert json.loads(app.add_document(s, "no type", "x"))["stored_as"] == "no-type.md"
    for name in ("report.pdf", "deck.docx", "run.exe"):
        with pytest.raises(app.gr.Error, match="text files"):
            app.add_document(s, name, "x")
    with pytest.raises(app.gr.Error, match="limit"):
        app.add_document(s, "big.md", "x" * (app.MAX_FILE_BYTES + 1))
    with pytest.raises(app.gr.Error, match="binary"):
        app.add_document(s, "nul.txt", "a\x00b")
    for i in range(app.MAX_FILES - 2):
        app.add_document(s, f"n{i}.md", "word")
    app.add_document(s, "n0.md", "replacing a file does not count twice")
    with pytest.raises(app.gr.Error, match="at most"):
        app.add_document(s, "one-too-many.md", "x")
    app.delete_sandbox(s)
    t = json.loads(app.start_sandbox())["sandbox_id"]
    chunk = "word " * ((app.MAX_FILE_BYTES - 10) // 5)
    with pytest.raises(app.gr.Error, match="in all"):
        for i in range(6):
            app.add_document(t, f"part{i}.md", chunk)
    app.delete_sandbox(t)


def test_page_upload_is_private_to_the_session_and_deleted_on_request(app, tmp_path):
    first = tmp_path / "launch.md"
    first.write_text("# Launch\n\nThe tangerine launch is on March 3.", encoding="utf-8")
    session, out = app.upload_files(None, [str(first)])
    assert "launch.md" in out and not first.exists()  # Gradio's copy of the upload is removed
    path = app.Path(session["path"])
    assert path.parent == app.BOX_BASE and path.is_dir()
    session, found = app.search_own(session, "tangerine launch", False)
    assert "launch.md" in found and "Why:" in found
    other, nothing = app.search_own(None, "tangerine launch", False)
    assert other is None and "Add a file first" in nothing
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    session, refused = app.upload_files(session, [str(pdf)])
    assert "Not added" in refused and "PDF" in refused
    session, gone = app.delete_own(session)
    assert session is None and not path.exists() and "deleted" in gone


def test_sweep_removes_idle_sandboxes_and_nothing_else(app, tmp_path):
    s = json.loads(app.start_sandbox())["sandbox_id"]
    path = app.BOX_BASE / f"sandbox-{s}"
    outside = tmp_path / "sandbox-not-ours"
    outside.mkdir()
    app._box_remove(outside)
    assert outside.exists()
    stale = time.time() - app.BOX_TTL - 60
    os.utime(path, (stale, stale))
    app._box_sweep()
    assert not path.exists()


def test_a_document_locus_cannot_index_is_refused_and_leaves_the_sandbox_working(app, monkeypatch):
    # The file that first showed this path (a token of about 1,000 y's, which made the Porter
    # stemmer raise RecursionError) indexes since the stemmer fix, so an indexing failure is
    # forced here to keep the refusal path covered.
    s = json.loads(app.start_sandbox())["sandbox_id"]
    app.add_document(s, "good.md", "The tangerine launch is on March 3.")
    from locus.core import LocusEngine
    real_sync = LocusEngine.sync

    def failing_sync(self, path, pattern=None):
        if any(p.name == "odd.md" for p in Path(path).iterdir()):
            raise RuntimeError("boom")
        return real_sync(self, path, pattern=pattern)

    monkeypatch.setattr(LocusEngine, "sync", failing_sync)
    with pytest.raises(app.gr.Error, match="could not index"):
        app.add_document(s, "odd.md", "anything")
    monkeypatch.setattr(LocusEngine, "sync", real_sync)
    docs = [d["name"] for d in json.loads(app.list_sandbox_documents(s))["documents"]]
    assert docs == ["good.md"]
    assert json.loads(app.search_sandbox(s, "tangerine"))["results"]
    app.delete_sandbox(s)


def test_a_long_run_of_y_indexes(app):
    s = json.loads(app.start_sandbox())["sandbox_id"]
    app.add_document(s, "odd.md", "y" * 2000 + " tangerine")
    assert json.loads(app.search_sandbox(s, "tangerine"))["results"]
    app.delete_sandbox(s)


def test_sample_files_load_into_the_visitors_own_sandbox_and_answer_the_suggested_questions(app):
    names = sorted(p.name for p in app.SAMPLES_DIR.iterdir())
    assert names == ["release-notes.html", "returns-policy.md", "setup-guide.rst", "support-faq.txt"]
    assert sum((app.SAMPLES_DIR / n).stat().st_size for n in names) < app.MAX_BOX_BYTES
    session, out = app.load_samples(None)
    path = app.Path(session["path"])
    assert path.parent == app.BOX_BASE and sorted(p.name for p in app._box_docs(path)) == names
    expected = ["returns-policy.md", "setup-guide.rst", "release-notes.html"]
    for i, want in enumerate(expected):
        question, follow = app.ask_sample(i)
        session, found = app.search_own(session, question, follow)
        assert f"**1. `{want}`" in found, (question, found[:400])
    other, nothing = app.search_own(None, "return a bike", False)
    assert other is None and "Add a file first" in nothing  # another visitor sees none of it
    session, out = app.load_samples(session)  # loading twice replaces, it does not duplicate
    assert len(app._box_docs(path)) == 4
    app.delete_own(session)
    assert not path.exists()


def test_start_sandbox_can_preload_the_samples(app):
    plain = json.loads(app.start_sandbox())
    assert plain["documents"] == []
    full = json.loads(app.start_sandbox(with_samples=True))
    assert len(full["documents"]) == 4 and full["sandbox_id"] != plain["sandbox_id"]
    found = json.loads(app.search_sandbox(full["sandbox_id"], "battery blinking red light", follow_ids=True))
    assert found["results"][0]["path"] == "release-notes.html"
    assert any("TKT-118" in q for q in found["read_loop_searches"])
    for sid in (plain["sandbox_id"], full["sandbox_id"]):
        app.delete_sandbox(sid)


def _request(forwarded=None, client="10.0.0.1", extra=None, session=None):
    import gradio as gr

    headers = {"x-forwarded-for": forwarded} if forwarded else {}
    if extra:
        headers.update(extra)
    return gr.Request(headers=headers, client={"host": client}, session_hash=session)


def test_visitor_key_is_the_last_public_address_and_never_the_address_itself(app):
    key = app._owner(_request("8.8.8.8"))
    assert key and "8.8.8.8" not in key
    assert app._owner(_request("5.5.5.5, 8.8.8.8")) == key  # a forged first entry does not count
    assert app._owner(_request("8.8.8.8, 10.1.2.3")) == key  # an internal hop after it is skipped
    assert app._owner(_request("1.1.1.1")) != key
    assert app._owner(_request(None, client="127.0.0.1")) is None  # local: no key, no limit
    assert app._owner(None) is None
    # A port, brackets, or an IPv4-mapped address is still that visitor.
    assert app._owner(_request("8.8.8.8:443")) == key
    assert app._owner(_request("::ffff:8.8.8.8")) == key
    # IPv6 visitors share a /64, so the host bits can change without a new key.
    v6 = app._owner(_request("2001:4860:4860::8888"))
    assert v6 and v6 != key
    assert app._owner(_request("[2001:4860:4860::1]:443")) == v6
    assert app._owner(_request("2001:4860:4860:0:ffff::abcd")) == v6
    assert app._owner(_request("2001:4860:4861::1")) != v6
    # A proxy that only forwards private hops still yields the visitor from a
    # proxy-set header. A forged header does not override a public X-Forwarded-For hop.
    via_cf = app._owner(_request("10.1.2.3", extra={"cf-connecting-ip": "8.8.8.8"}))
    assert via_cf == key
    assert app._owner(_request("1.1.1.1", extra={"x-real-ip": "8.8.8.8"})) != key


def test_yes_no_options_only_take_true_as_yes(app):
    assert app._yes(True) and app._yes("true")
    for value in (False, "false", "no", 1, None, ""):
        assert not app._yes(value)
    assert json.loads(app.start_sandbox("false"))["documents"] == []


def test_one_visitor_holds_at_most_five_sandboxes_and_others_are_untouched(app, monkeypatch):
    monkeypatch.setattr(app, "OWN_GRACE", 0)  # replace at once; the grace is tested below
    ids = [json.loads(app.start_sandbox(False, _request("9.9.9.9, 8.8.4.4")))["sandbox_id"] for _ in range(7)]
    other = json.loads(app.start_sandbox(False, _request("1.0.0.1")))["sandbox_id"]
    live = [(app.BOX_BASE / f"sandbox-{i}").is_dir() for i in ids]
    assert live == [False, False] + [True] * app.PER_VISITOR
    assert (app.BOX_BASE / f"sandbox-{other}").is_dir()
    # Page uploads count to the same visitor.
    sessions = [app.load_samples(None, _request("8.8.4.4"))[0] for _ in range(app.PER_VISITOR)]
    assert all(app.Path(s["path"]).is_dir() for s in sessions)
    assert not any((app.BOX_BASE / f"sandbox-{i}").is_dir() for i in ids)
    for s in sessions:
        app.delete_own(s)
    app.delete_sandbox(other)


def test_cleanup_skips_a_sandbox_while_a_call_runs_in_it(app):
    sid = json.loads(app.start_sandbox())["sandbox_id"]
    path = app.BOX_BASE / f"sandbox-{sid}"
    old = path.stat().st_mtime - app.BOX_TTL - 60
    os.utime(path, (old, old))
    with app._box_locks.setdefault(sid, app.threading.Lock()):
        app._box_sweep()
        assert path.is_dir()  # in use: left alone
    app._box_sweep()
    assert not path.is_dir()



def test_dates_must_be_written_yyyy_mm_dd(app):
    import gradio as gr

    for good in ("2025-06-01", "2024-02-29"):
        assert app._valid_date(good)
    # Python reads the first two as dates too, but Locus compares dates as text.
    for bad in ("2025-W23-1", "20250601", "2025-6-01", "2025-02-30", "2025-06-0１", "01/06/2025"):
        assert not app._valid_date(bad), bad
    assert "YYYY-MM-DD" in app.search("carry over", "2025-W23-1", "any", False, 5)
    with pytest.raises(gr.Error):
        app.search_notes("carry over", in_force_on="2025-W23-1")


def test_a_visitors_sandbox_in_use_is_not_replaced_and_the_limit_holds(app, monkeypatch):
    import gradio as gr

    req = _request("8.8.8.8")
    ids = [json.loads(app.start_sandbox(False, req))["sandbox_id"] for _ in range(app.PER_VISITOR)]
    # All five were used just now (the newest one may still be loading its files): a sixth is refused.
    with pytest.raises(gr.Error, match="already have"):
        app.start_sandbox(False, req)
    session, text = app.load_samples(None, req)
    assert "already have" in text and session is None
    assert all((app.BOX_BASE / f"sandbox-{i}").is_dir() for i in ids)
    # Once the grace has passed the oldest makes room, unless a call is running in it.
    monkeypatch.setattr(app, "OWN_GRACE", 0)
    with app._box_locks.setdefault(ids[0], app.threading.Lock()):
        new = json.loads(app.start_sandbox(False, req))["sandbox_id"]
    assert (app.BOX_BASE / f"sandbox-{ids[0]}").is_dir() and not (app.BOX_BASE / f"sandbox-{ids[1]}").is_dir()
    mine = [p for p in app._boxes() if app._owners.get(p.name) == app._owner(req)]
    assert len(mine) == app.PER_VISITOR
    for i in [ids[0], *ids[2:], new]:
        app.delete_sandbox(i)


def test_space_without_a_public_address_still_caps_the_caller(app, monkeypatch):
    monkeypatch.setenv("SPACE_ID", "jmiaie/locus-demo")
    anonymous = _request(None, client="10.0.0.1")
    assert app._owner(anonymous)  # fail closed: the limit stays on
    page_a = _request(None, client="10.0.0.1", session="browser-a")
    page_b = _request(None, client="10.0.0.1", session="browser-b")
    assert app._owner(page_a) != app._owner(page_b)
    assert app._owner(anonymous) == app._owner(_request(None, client="10.9.9.9"))
    monkeypatch.setattr(app, "OWN_GRACE", 0)
    ids = [json.loads(app.start_sandbox(False, anonymous))["sandbox_id"] for _ in range(app.PER_VISITOR + 1)]
    live = [i for i in ids if (app.BOX_BASE / f"sandbox-{i}").is_dir()]
    assert len(live) == app.PER_VISITOR
    for i in live:
        app.delete_sandbox(i)


def test_sandbox_creation_is_rate_limited_across_callers(app, monkeypatch):
    monkeypatch.setattr(app, "CREATES_PER_MINUTE", 2)
    app._windows.clear()
    made = []
    try:
        made.append(json.loads(app.start_sandbox())["sandbox_id"])
        made.append(json.loads(app.start_sandbox())["sandbox_id"])
        with pytest.raises(app.gr.Error, match="Too many new sandboxes"):
            app.start_sandbox()
    finally:
        for sid in made:
            app.delete_sandbox(sid)


def test_handlers_are_rate_limited_per_address_and_per_session(app, monkeypatch):
    monkeypatch.setattr(app, "REQUESTS_PER_MINUTE", 2)
    app._windows.clear()
    one = _request("8.8.8.8", session="sess-a")
    other = _request("1.1.1.1", session="sess-b")
    app.list_notes(one)
    app.list_notes(one)
    with pytest.raises(app.gr.Error, match="Too many requests"):
        app.list_notes(one)
    # A different address is its own budget.
    assert json.loads(app.list_notes(other))
    same_address = _request("8.8.8.8", session="sess-c")
    with pytest.raises(app.gr.Error, match="Too many requests"):
        app.list_notes(same_address)


def test_upload_route_is_rate_limited_before_the_queue(app, monkeypatch):
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    monkeypatch.setattr(app, "UPLOADS_PER_MINUTE", 2)
    monkeypatch.setattr(app, "REQUESTS_PER_MINUTE", 2)
    app._windows.clear()

    async def ok(request):
        return PlainTextResponse("ok")

    api = Starlette(routes=[
        Route("/gradio_api/upload", ok, methods=["POST"]),
        Route("/gradio_api/queue/join", ok, methods=["POST"]),
        Route("/gradio_api/mcp", ok, methods=["POST"]),
        Route("/", ok, methods=["GET"]),
    ])
    client = TestClient(app._DemoGate(api))
    headers = {"x-forwarded-for": "8.8.8.8"}
    assert client.post("/gradio_api/upload", headers=headers).status_code == 200
    assert client.post("/gradio_api/upload", headers=headers).status_code == 200
    blocked = client.post("/gradio_api/upload", headers=headers)
    assert blocked.status_code == 429 and b"upload" in blocked.content.lower()
    # A different address can still upload, and a page GET is not metered.
    assert client.post("/gradio_api/upload", headers={"x-forwarded-for": "1.1.1.1"}).status_code == 200
    assert client.get("/").status_code == 200
    app._windows.clear()
    assert client.post("/gradio_api/queue/join", headers=headers).status_code == 200
    assert client.post("/gradio_api/mcp", headers=headers).status_code == 200
    assert client.post("/gradio_api/queue/join", headers=headers).status_code == 429


def test_mcp_internal_queue_join_is_not_charged_twice(app, monkeypatch):
    """Gradio posts /queue/join from 127.0.0.1 after /mcp/. Only the outer call counts.

    A non-loopback peer that copies x-gradio-user is still limited.
    """
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    monkeypatch.setattr(app, "REQUESTS_PER_MINUTE", 2)
    app._windows.clear()

    async def ok(request):
        return PlainTextResponse("ok")

    api = Starlette(routes=[Route("/gradio_api/queue/join", ok, methods=["POST"])])
    gate = app._DemoGate(api)
    forwarded = {"x-forwarded-for": "8.8.8.8", "x-gradio-user": "mcp"}
    loopback = TestClient(gate, client=("127.0.0.1", 50000))
    for _ in range(5):
        assert loopback.post("/gradio_api/queue/join", headers=forwarded).status_code == 200
    v6 = TestClient(gate, client=("::1", 50000))
    assert v6.post("/gradio_api/queue/join", headers={**forwarded, "x-gradio-user": "MCP"}).status_code == 200
    # Loopback without the header is still a normal queue call.
    plain = TestClient(gate, client=("127.0.0.1", 50000))
    assert plain.post("/gradio_api/queue/join", headers={"x-forwarded-for": "1.1.1.1"}).status_code == 200
    assert plain.post("/gradio_api/queue/join", headers={"x-forwarded-for": "1.1.1.1"}).status_code == 200
    assert plain.post("/gradio_api/queue/join", headers={"x-forwarded-for": "1.1.1.1"}).status_code == 429
    # The skipped hops did not spend 8.8.8.8's budget. A forged header from outside does.
    outside = TestClient(gate, client=("10.1.2.3", 50000))
    assert outside.post("/gradio_api/queue/join", headers=forwarded).status_code == 200
    assert outside.post("/gradio_api/queue/join", headers=forwarded).status_code == 200
    forged = outside.post("/gradio_api/queue/join", headers=forwarded)
    assert forged.status_code == 429 and b"Too many requests" in forged.content
