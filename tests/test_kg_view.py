"""`locus kg-view`: the knowledge graph as one offline page. tests/test_kg_view_browser.py opens it in Chrome."""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

import pytest

import locus
from locus import LocusEngine
from locus.kg_view import PAGE_NAME, KGViewError, build_page, open_page, remove_page, write_page

PACKAGE = Path(locus.__file__).parent

FACTS = [
    ("Checkout", "managed_by", "Sam Okafor", "2026-03-03", "2026-08-31", "meetings/march.md"),
    ("Checkout", "managed_by", "Leo Brandt", "2026-09-01", None, "meetings/september.md"),
    ("Checkout", "managed_by", "Leo Brandt", "2026-09-01", None, "handbook/teams.md"),
    ("Payments API", "moves_to", "Region two", "2099-01-01", None, None),
    ("Platform team", "owns", "Checkout", None, None, "handbook/teams.md"),
]


def _build(facts=FACTS, **kw):
    return build_page(facts, title="Sample", command="locus kg-view", **kw)


def _data(page: str) -> dict:
    return json.loads(re.search(r'id="data">(.*?)</script>', page, re.S).group(1))


def _named(data: dict) -> list[tuple]:
    return [
        (data["names"][s], data["relations"][r], data["names"][o], a, b, [data["sources"][i] for i in src])
        for s, r, o, a, b, src in data["facts"]
    ]


def test_same_fact_from_two_notes_is_one_line_with_both_sources():
    facts = _named(_data(_build()))
    assert len(facts) == 4
    assert ("Checkout", "managed_by", "Leo Brandt", "2026-09-01", None, ["meetings/september.md", "handbook/teams.md"]) in facts
    assert ("Payments API", "moves_to", "Region two", "2099-01-01", None, []) in facts


def test_text_from_notes_cannot_leave_the_data_block():
    nasty = ["</script><script>alert(1)</script>", "<!--", "__CSP__", "__DATA__", "\u2028", "a\ud800b", "&lt;"]
    facts = [(n, "says", "x", None, None, n) for n in nasty]
    page = _build(facts)
    plain = _build()
    for mark in ("<script", "</script", "<!--"):
        assert page.count(mark) == plain.count(mark)
    page.encode("ascii", "strict")
    assert [f[0] for f in _named(_data(page))] == nasty
    assert "<b>" not in build_page(FACTS, title="<b>x</b>", command="x")


def test_policy_allows_only_the_script_and_style_in_the_page():
    page = _build()
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert policy.startswith("default-src 'none'; ") and "unsafe" not in policy and "http" not in policy
    for tag, name in (("script", "script-src"), ("style", "style-src")):
        (body,) = re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.S)
        want = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert f"{name} 'sha256-{want}'" in policy
    assert not re.search(r"\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval|fetch|XMLHttpRequest)\b", page)
    assert not re.search(r'(src|href)="', page)


def test_page_and_module_have_no_long_dashes():
    for name in ("kg_view.py", "kg_view.html"):
        assert not re.search("[\u2013\u2014]", (PACKAGE / name).read_text(encoding="utf-8")), name


def test_start_entity_matches_without_case_and_suggests_when_unknown():
    assert _data(_build(focus="checkout"))["names"][_data(_build(focus="checkout"))["focus"]] == "Checkout"
    assert _data(_build())["focus"] is None
    with pytest.raises(KGViewError, match="Did you mean: Leo Brandt"):
        _build(focus="brandt")
    with pytest.raises(KGViewError, match="No entity called 'zzz' in the graph. Leave"):
        _build(focus="zzz")
    with pytest.raises(KGViewError, match="Did you mean: Checkout"):
        _build(focus="chekout")
    with pytest.raises(KGViewError) as e:
        _build([("Zed\x1b[2J" + "z" * 500, "is", "x", None, None, None)], focus="zed")
    assert "\x1b" not in str(e.value) and len(str(e.value)) < 300


def test_absolute_sources_do_not_tell_where_the_notes_live():
    facts = [("a", "is", str(i), None, None, s) for i, s in enumerate(["/home/ana/n/b.md:3", "C:\\Users\\ana\\b.md", "n/c.md"])]
    assert _data(_build(facts))["sources"] == ["b.md:3", "b.md", "n/c.md"]


def test_relations_can_start_switched_off_but_never_all_of_them():
    data = _data(_build(hide=("owns", "not there")))
    assert [data["relations"][i] for i in data["hide"]] == ["owns"]
    assert _data(_build(FACTS[:1], hide=("managed_by",)))["hide"] == []


def test_write_replaces_its_own_page_and_nothing_else(tmp_path):
    page = tmp_path / "g.html"
    write_page(page, _build())
    write_page(page, _build(focus="Checkout"))
    assert _data(page.read_text(encoding="utf-8"))["focus"] is not None
    if os.name == "posix":
        assert page.stat().st_mode & 0o077 == 0
    note = tmp_path / "note.md"
    note.write_text("mine", encoding="utf-8")
    with pytest.raises(KGViewError, match="not a graph page"):
        write_page(note, _build())
    assert note.read_text(encoding="utf-8") == "mine"
    for bad in (tmp_path / "missing" / "g.html", tmp_path / ("x" * 300), tmp_path):
        with pytest.raises(KGViewError, match="--out"):
            write_page(bad, _build())
    assert sorted(p.name for p in tmp_path.iterdir()) == ["g.html", "note.md"]


def test_old_page_is_closed_before_it_is_replaced(tmp_path, monkeypatch):
    """Windows refuses to replace a file that is still open, which made the second run fail."""
    opened, real = [], Path.open
    monkeypatch.setattr(Path, "open", lambda *a, **k: opened.append(real(*a, **k)) or opened[-1])
    closed = []
    replace = os.replace
    monkeypatch.setattr(os, "replace", lambda *a: closed.append(all(f.closed for f in opened)) or replace(*a))
    write_page(tmp_path / "g.html", _build())
    write_page(tmp_path / "g.html", _build())
    assert opened and closed == [True, True]


def test_remove_page_takes_what_a_stopped_run_left_and_reports_what_it_cannot(tmp_path, caplog):
    for name in (PAGE_NAME, f"{PAGE_NAME}.abc.tmp", "other.html"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    remove_page(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["other.html"]
    (tmp_path / PAGE_NAME).mkdir()
    remove_page(tmp_path)
    assert "may show erased facts" in caplog.text


def test_browser_opens_only_for_a_person_at_a_desktop(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(sys, "platform", "linux")
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER", "SSH_CONNECTION"):
        monkeypatch.delenv(name, raising=False)
    assert open_page(tmp_path / "g.html") is False
    monkeypatch.setenv("DISPLAY", ":0")
    assert open_page(tmp_path / "g.html") is True
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.1 1 10.0.0.2 22")
    assert open_page(tmp_path / "g.html") is False
    assert opened == [(tmp_path / "g.html").resolve().as_uri()]


def _core(js: str, *args):
    """Run an expression against the page's own functions in Node."""
    script = re.search(r"<script>(.*?)</script>", (PACKAGE / "kg_view.html").read_text(encoding="utf-8"), re.S).group(1)
    code = f"{script}\nconst args = {json.dumps(args)};\nconsole.log(JSON.stringify({js}));"
    run = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


@needs_node
def test_cut_off_graph_keeps_the_start_entity_and_hangs_together():
    links = [[i, 0, i // 3, None, None, []] for i in range(1, 900)] + [[5, 0, i, None, None, []] for i in range(40)]
    got = _core("""(() => {
      const [links] = args, shown = links.map((_, i) => i), near = core.neighbours(links, shown);
      const all = core.choose(near, { focus: null, seed: 777, steps: 0, cap: 150 });
      const ring = core.choose(near, { focus: 5, seed: 5, steps: 1, cap: 150 });
      const lines = core.lines(links, shown, all.nodes, '2026-01-01');
      const place = core.layout(all.nodes, lines, 1.4);
      const seen = new Set([777]), todo = [777];
      while (todo.length) for (const n of near.get(todo.pop())) if (all.nodes.includes(n) && !seen.has(n)) { seen.add(n); todo.push(n); }
      return { nodes: all.nodes.length, total: all.total, joined: seen.size, first: ring.nodes[0], ring: ring.total,
               finite: [...place.values()].every((p) => Number.isFinite(p.x) && Number.isFinite(p.y)), placed: place.size };
    })()""", links)
    assert got["nodes"] == 150 == got["placed"] and got["total"] == 900 and got["finite"]
    assert got["joined"] == 150
    assert got["first"] == 5 and got["ring"] >= 40


@needs_node
def test_page_and_query_entity_agree_on_what_is_true_on_a_day(tmp_path):
    engine = LocusEngine(tmp_path / ".locus")
    for s, p, o, a, b, src in FACTS:
        engine.add_fact(s, p, o, valid_from=a, valid_to=b, source=src)
    facts = _data(_build())["facts"]
    for day in ("2020-01-01", "2026-03-02", "2026-03-03", "2026-08-31", "2026-09-01", "2099-01-01"):
        shown = _core("args[0].map((f) => core.status(f, args[1]))", facts, day)
        for name in ("Checkout", "Payments API"):
            stored = {(t.subject, t.predicate, t.object, t.valid_from) for t in engine.kg.query_entity(name, as_of=day)}
            drawn = {f[:4] for f, st in zip(_named(_data(_build())), shown) if st == "now" and name in (f[0], f[2])}
            assert drawn == stored, (day, name)


def _cli(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOCUS_")}
    env["PYTHONPATH"] = str(PACKAGE.parent)
    return subprocess.run([sys.executable, "-m", "locus", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


@pytest.fixture
def store(tmp_path):
    engine = LocusEngine(tmp_path / ".locus")
    engine.index_text("[[Checkout]] is owned by Leo.", "team.md")
    engine.add_fact("Checkout", "managed_by", "Leo Brandt", valid_from="2026-09-01")
    engine.add_alias("LB", "Leo Brandt")
    return tmp_path


def test_cli_writes_the_page_in_the_store_and_changes_nothing_else(store):
    def files():
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (store / ".locus").rglob("*") if p.is_file()}
    before = files()
    run = _cli(store, "kg-view", "--no-open")
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout)
    assert Path(out["page"]) == (store / ".locus" / PAGE_NAME).resolve() and out["opened"] is False
    after = files()
    page = (store / ".locus" / PAGE_NAME).read_text(encoding="utf-8")
    assert after.pop(PAGE_NAME) and after == before
    assert _data(page)["title"] == store.name and len(_data(page)["facts"]) == 2


def test_cli_starts_at_an_alias_and_writes_where_asked(store):
    run = _cli(store, "kg-view", "LB", "--out", "g.html", "--no-open")
    assert run.returncode == 0, run.stderr
    data = _data((store / "g.html").read_text(encoding="utf-8"))
    assert data["names"][data["focus"]] == "Leo Brandt"
    assert not (store / ".locus" / PAGE_NAME).exists()


def test_cli_explains_a_missing_store_an_empty_graph_and_an_unknown_entity(store, tmp_path):
    run = _cli(tmp_path, "--store", "nope", "kg-view")
    assert run.returncode == 2 and "index <folder>" in run.stderr and not (tmp_path / "nope").exists()
    LocusEngine(tmp_path / "empty")
    run = _cli(tmp_path, "--store", "empty", "kg-view")
    assert run.returncode == 2 and "no facts yet" in run.stderr
    run = _cli(store, "kg-view", "leo", "brant")
    assert run.returncode == 2 and "Did you mean: Leo Brandt?" in run.stderr
    assert "Traceback" not in run.stderr


def test_forget_and_sync_remove_the_page_drawn_before_them(store):
    page = store / ".locus" / PAGE_NAME
    (store / "notes").mkdir()
    (store / "notes" / "a.md").write_text("Ana Ruiz leads the Atlas team.", encoding="utf-8")
    LocusEngine(store / ".locus").index(store / "notes")
    for erase in (lambda e: e.forget("team.md"), lambda e: e.sync(store / "notes")):
        _cli(store, "kg-view", "--no-open")
        assert page.exists()
        erase(LocusEngine(store / ".locus"))
        assert not page.exists()
