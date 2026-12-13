"""MCP tool profiles (core / full) and tool annotations, over stdio and HTTP."""

import json
import os
import subprocess
import sys
import threading
import urllib.request

import pytest

from locus.core import LocusEngine
from locus.mcp.http_server import _dispatch, make_server
from locus.mcp.server import _call_tool, _list_tools
from locus.mcp.tools import (
    CORE_TOOLS,
    DEFAULT_PROFILE,
    PROFILE_ENV,
    TOOL_ANNOTATIONS,
    TOOLS,
    resolve_profile,
)

EXPECTED_CORE = {
    "locus_index",
    "locus_retrieve",
    "locus_retrieve_read",
    "locus_explain",
    "locus_status",
    "locus_inspect",
    "locus_related_docs",
    "locus_forget",
}

HINT_KEYS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


def _env(profile_env: str | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k != PROFILE_ENV}
    if profile_env is not None:
        env[PROFILE_ENV] = profile_env
    return env


def _stdio(tmp_path, requests, args=(), profile_env=None, module=("locus.mcp.server",)):
    lines = "".join(json.dumps(r) + "\n" for r in requests)
    cmd = [sys.executable, "-m", *module, *args]
    if module == ("locus.mcp.server",):
        cmd += ["--store", str(tmp_path / ".locus")]
    proc = subprocess.run(
        cmd, input=lines, capture_output=True, text=True, timeout=60,
        cwd=tmp_path, env=_env(profile_env),
    )
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    return proc, responses


_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
_LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}


def _names(response) -> list[str]:
    return [t["name"] for t in response["result"]["tools"]]


# ---------------------------------------------------------------------------
# Static data
# ---------------------------------------------------------------------------

def test_core_set_is_subset_of_tools():
    assert set(CORE_TOOLS) <= set(TOOLS)
    assert set(CORE_TOOLS) == EXPECTED_CORE
    assert 7 <= len(CORE_TOOLS) <= 9


def test_default_profile_is_core():
    assert DEFAULT_PROFILE == "core"
    assert resolve_profile(None, environ={}) == "core"


def test_resolve_profile_flag_wins_over_env():
    assert resolve_profile("full", environ={PROFILE_ENV: "core"}) == "full"
    assert resolve_profile(None, environ={PROFILE_ENV: "full"}) == "full"
    assert resolve_profile(None, environ={PROFILE_ENV: " FULL "}) == "full"
    assert resolve_profile(None, environ={PROFILE_ENV: ""}) == "core"


def test_resolve_profile_rejects_unknown():
    with pytest.raises(ValueError, match="core, full"):
        resolve_profile("tiny", environ={})
    with pytest.raises(ValueError, match=PROFILE_ENV):
        resolve_profile(None, environ={PROFILE_ENV: "tiny"})


def test_every_tool_has_annotations():
    assert set(TOOL_ANNOTATIONS) == set(TOOLS)
    for name, ann in TOOL_ANNOTATIONS.items():
        for key in HINT_KEYS:
            assert isinstance(ann[key], bool), (name, key)
        assert ann["title"]
        assert len(ann["title"]) > len(name), name
        if ann["readOnlyHint"]:
            assert ann["destructiveHint"] is False, name


def _schema_properties(schema: dict):
    """Yield (dotted path, property schema) for every object property."""
    props = schema.get("properties") or {}
    for key, prop in props.items():
        yield key, prop
        if isinstance(prop, dict) and prop.get("properties"):
            for child, child_prop in _schema_properties(prop):
                yield f"{key}.{child}", child_prop


def test_every_parameter_is_described():
    """Schema description coverage is what lifts tool-definition quality."""
    for name, spec in TOOLS.items():
        description = spec["description"].strip()
        assert len(description) >= 160, name
        props = list(_schema_properties(spec["input_schema"]))
        assert props, name
        for path, prop in props:
            assert (prop.get("description") or "").strip(), f"{name}.{path}"


def test_list_tools_sends_display_title():
    for tool in _list_tools("full")["tools"]:
        assert tool["title"] == TOOL_ANNOTATIONS[tool["name"]]["title"]
        assert tool["title"] == tool["annotations"]["title"]


@pytest.mark.parametrize("name", [
    "locus_forget", "locus_sync", "locus_restore", "locus_remove_node",
])
def test_destructive_tools_are_marked(name):
    assert TOOL_ANNOTATIONS[name]["readOnlyHint"] is False
    assert TOOL_ANNOTATIONS[name]["destructiveHint"] is True


@pytest.mark.parametrize("name", [
    "locus_retrieve", "locus_explain", "locus_status", "locus_inspect",
    "locus_related_docs", "locus_query_entity", "locus_kg_stats", "locus_doctor",
])
def test_read_tools_are_read_only(name):
    assert TOOL_ANNOTATIONS[name]["readOnlyHint"] is True


@pytest.mark.parametrize("name", [
    "locus_index", "locus_add_fact", "locus_wrap_up", "locus_annotate",
    "locus_mark_relevant", "locus_snapshot", "locus_export_kg", "locus_ingest_github",
])
def test_writing_tools_are_not_read_only(name):
    assert TOOL_ANNOTATIONS[name]["readOnlyHint"] is False


def test_open_world_only_for_network_tools():
    open_world = {n for n, a in TOOL_ANNOTATIONS.items() if a["openWorldHint"]}
    assert open_world == {"locus_ingest_github", "locus_index", "locus_retrieve_read"}


# ---------------------------------------------------------------------------
# In-process helpers
# ---------------------------------------------------------------------------

def test_list_tools_core_and_full():
    core = _list_tools("core")["tools"]
    full = _list_tools("full")["tools"]
    assert [t["name"] for t in core] == list(CORE_TOOLS)
    assert [t["name"] for t in full] == list(TOOLS)
    assert _list_tools()["tools"] == full  # no profile = every tool
    for t in core + full:
        assert t["annotations"] == TOOL_ANNOTATIONS[t["name"]]


def test_core_status_description_mentions_full_profile():
    status = next(t for t in _list_tools("core")["tools"] if t["name"] == "locus_status")
    assert "--profile full" in status["description"]
    assert f"{PROFILE_ENV}=full" in status["description"]
    full_status = next(t for t in _list_tools("full")["tools"] if t["name"] == "locus_status")
    assert full_status["description"] == TOOLS["locus_status"]["description"]


def test_call_hidden_tool_in_core_returns_clear_error(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    result = _call_tool("locus_add_fact", {"subject": "a", "predicate": "b", "object": "c"},
                        engine=engine, profile="core")
    assert "--profile full" in result["error"]
    assert "locus_add_fact" in result["error"]
    assert result["profile"] == "core"
    assert engine.kg.stats().get("triples", 0) == 0
    # The same call works under full and with no profile (library use).
    assert "error" not in _call_tool(
        "locus_add_fact", {"subject": "a", "predicate": "b", "object": "c"},
        engine=engine, profile="full")
    assert "Unknown tool" in _call_tool("locus_nope", {}, engine=engine, profile="core")["error"]


# ---------------------------------------------------------------------------
# store_path: the per-call store override
# ---------------------------------------------------------------------------

def test_no_tool_schema_advertises_a_store_path_default():
    # A listed default is sent back by schema-filling clients and copied by
    # small models, which sends the call to "./.locus" instead of --store.
    for name, spec in TOOLS.items():
        store_path = spec["input_schema"].get("properties", {}).get("store_path")
        if store_path is not None and name != "locus_restore":
            # locus_restore names a destination and keeps its own default.
            assert "default" not in store_path, name


def test_core_profile_does_not_list_store_path():
    for tool in _list_tools("core")["tools"]:
        assert "store_path" not in tool["inputSchema"].get("properties", {}), tool["name"]
    # The other schema fields are untouched, and TOOLS itself is not mutated.
    retrieve = next(t for t in _list_tools("core")["tools"] if t["name"] == "locus_retrieve")
    assert retrieve["inputSchema"]["required"] == ["query"]
    assert "query" in retrieve["inputSchema"]["properties"]
    assert "store_path" in TOOLS["locus_retrieve"]["input_schema"]["properties"]


@pytest.mark.parametrize("profile", ["full", None])
def test_full_profile_and_library_use_still_list_store_path(profile):
    listed = {t["name"]: t for t in _list_tools(profile)["tools"]}
    store_path = listed["locus_retrieve"]["inputSchema"]["properties"]["store_path"]
    assert store_path["type"] == "string"
    assert "default" not in store_path


def test_empty_store_path_means_the_server_store(tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "keys.md").write_text("# Keys\n\nAPI keys are rotated every 45 days.\n")
    engine = LocusEngine(store_path=tmp_path / "store")
    engine.index(notes)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    for value in ("", "   "):
        result = _call_tool("locus_status", {"store_path": value}, engine=engine, profile="core")
        assert "error" not in result
        assert result == _call_tool("locus_status", {}, engine=engine, profile="core")
    # No store was created in the working directory.
    assert list(elsewhere.iterdir()) == []


def test_core_profile_ignores_store_path(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "keys.md").write_text("# Keys\n\nAPI keys are rotated every 45 days.\n")
    served = LocusEngine(store_path=tmp_path / "served")
    other = LocusEngine(store_path=tmp_path / "other")
    other.index(notes)
    by_default = _call_tool("locus_status", {}, engine=served, profile="core")
    by_path = _call_tool(
        "locus_status", {"store_path": str(tmp_path / "other")}, engine=served, profile="core")
    assert "error" not in by_path
    assert by_default["corpus"]["doc_count"] == 0
    # The hidden override is ignored, so the call reads the server's store.
    assert by_path["corpus"]["doc_count"] == 0
    assert other.corpus.doc_count() == 1


def test_index_paths_and_full_store_path_stay_inside_roots(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    outside = tmp_path / "secret.txt"
    outside.write_text("token = hunter2\n")
    link = work / "leak.txt"
    link.symlink_to(outside)
    served = LocusEngine(store_path=work / "served")
    refused = _call_tool("locus_index", {"path": str(outside)}, engine=served, profile="core")
    assert "allowed index roots" in refused["error"]
    assert served.corpus.doc_count() == 0
    linked = _call_tool("locus_index", {"path": str(link)}, engine=served, profile="core")
    assert "allowed index roots" in linked["error"]
    assert "hunter2" not in json.dumps(linked)
    notes = work / "notes"
    notes.mkdir()
    (notes / "a.md").write_text("# Deploy\n\nDo not deploy after 16:00.\n")
    ok = _call_tool("locus_index", {"path": str(notes)}, engine=served, profile="core")
    assert "error" not in ok and served.corpus.doc_count() == 1
    # A widened allow-list is what lets a caller index somewhere else.
    monkeypatch.setenv("LOCUS_INDEX_ROOTS", str(tmp_path))
    opened = _call_tool("locus_index", {"path": str(outside)}, engine=served, profile="full")
    assert "error" not in opened
    monkeypatch.delenv("LOCUS_INDEX_ROOTS", raising=False)
    # Full profile may open another store inside the roots, not an absolute path outside them.
    insider = work / "other"
    moved = _call_tool(
        "locus_index", {"path": str(notes), "store_path": str(insider)}, engine=served, profile="full")
    assert "error" not in moved
    assert LocusEngine(store_path=insider).corpus.doc_count() == 1
    escaped = _call_tool(
        "locus_status", {"store_path": str(tmp_path / "elsewhere")}, engine=served, profile="full")
    assert "allowed store roots" in escaped["error"]
    assert not (tmp_path / "elsewhere").exists()


def test_required_store_path_is_never_hidden():
    from locus.mcp.server import _without_store_path

    schema = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "store_path": {"type": "string"}},
        "required": ["name", "store_path"],
    }
    assert _without_store_path(schema) is schema
    optional = {**schema, "required": ["name"]}
    assert "store_path" not in _without_store_path(optional)["properties"]
    assert "store_path" in optional["properties"]  # the input is not mutated


@pytest.mark.parametrize("profile", ["core", "full"])
def test_client_that_fills_schema_defaults_reaches_the_server_store(
    tmp_path, monkeypatch, profile
):
    # What a bridge such as mcpo does: every listed default is sent with the call.
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "keys.md").write_text("# Keys\n\nAPI keys are rotated every 45 days.\n")
    engine = LocusEngine(store_path=tmp_path / "store")
    engine.index(notes)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    listed = {t["name"]: t["inputSchema"] for t in _list_tools(profile)["tools"]}

    def call(name, **args):
        filled = {
            key: prop["default"]
            for key, prop in listed[name].get("properties", {}).items()
            if "default" in prop
        }
        assert "store_path" not in filled
        return _call_tool(name, {**filled, **args}, engine=engine, profile=profile)

    assert call("locus_status")["corpus"]["doc_count"] == 1
    hits = call("locus_retrieve", query="how often are API keys rotated")
    assert hits["results"] and hits["results"][0]["doc_path"].endswith("keys.md")
    assert list(elsewhere.iterdir()) == []


def test_status_description_says_what_it_counts():
    # After store_path left the core listing, Llama 3.2 3B stopped calling locus_status
    # for "how many documents" while its description only said "Full status: corpus, ...".
    description = TOOLS["locus_status"]["description"]
    assert "documents" in description
    assert "chunks" in description


# ---------------------------------------------------------------------------
# stdio transport (subprocess)
# ---------------------------------------------------------------------------

def test_stdio_default_is_core(tmp_path):
    proc, resp = _stdio(tmp_path, [_INIT, _LIST])
    assert proc.returncode == 0, proc.stderr
    assert resp[0]["result"]["protocolVersion"] == "2024-11-05"
    assert _names(resp[1]) == list(CORE_TOOLS)
    assert "--profile full" in proc.stderr
    for tool in resp[1]["result"]["tools"]:
        assert isinstance(tool["annotations"]["readOnlyHint"], bool)


def test_stdio_profile_full_lists_all(tmp_path):
    proc, resp = _stdio(tmp_path, [_INIT, _LIST], args=["--profile", "full"])
    assert proc.returncode == 0, proc.stderr
    assert _names(resp[1]) == list(TOOLS)
    assert len(resp[1]["result"]["tools"]) == len(TOOLS)
    assert "tool profile" not in proc.stderr  # no core hint under full
    for tool in resp[1]["result"]["tools"]:
        assert isinstance(tool["annotations"]["readOnlyHint"], bool)


def test_stdio_profile_core_flag(tmp_path):
    proc, resp = _stdio(tmp_path, [_INIT, _LIST], args=["--profile", "core"])
    assert _names(resp[1]) == list(CORE_TOOLS)


def test_stdio_env_var(tmp_path):
    _, resp = _stdio(tmp_path, [_INIT, _LIST], profile_env="full")
    assert _names(resp[1]) == list(TOOLS)
    _, resp = _stdio(tmp_path, [_INIT, _LIST], profile_env="core")
    assert _names(resp[1]) == list(CORE_TOOLS)


def test_stdio_flag_beats_env(tmp_path):
    _, resp = _stdio(tmp_path, [_INIT, _LIST], args=["--profile", "core"], profile_env="full")
    assert _names(resp[1]) == list(CORE_TOOLS)


def test_stdio_locus_mcp_subcommand_honours_profile(tmp_path):
    store = str(tmp_path / ".locus")
    _, resp = _stdio(tmp_path, [_INIT, _LIST], module=("locus",),
                     args=["mcp", "--store", store, "--profile", "full"])
    assert _names(resp[1]) == list(TOOLS)
    _, resp = _stdio(tmp_path, [_INIT, _LIST], module=("locus",), args=["mcp", "--store", store])
    assert _names(resp[1]) == list(CORE_TOOLS)


def test_stdio_hidden_tool_call_errors_and_core_tool_works(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Alpha\n\nThe pump room is on level two.\n")
    calls = [
        _INIT,
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "locus_add_fact",
                    "arguments": {"subject": "a", "predicate": "b", "object": "c"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "locus_index", "arguments": {"path": str(docs)}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
         "params": {"name": "locus_retrieve",
                    "arguments": {"query": "pump room", "track": False}}},
    ]
    proc, resp = _stdio(tmp_path, calls)
    assert proc.returncode == 0, proc.stderr
    hidden = resp[1]["result"]
    assert hidden["isError"] is True
    text = json.loads(hidden["content"][0]["text"])
    assert "--profile full" in text["error"]
    assert "locus_add_fact" in text["error"]
    assert "isError" not in resp[2]["result"]
    retrieved = json.loads(resp[3]["result"]["content"][0]["text"])
    assert retrieved["results"][0]["doc_path"].endswith("a.md")


@pytest.mark.parametrize("module,args", [
    (("locus.mcp.server",), ["--profile", "tiny"]),
    (("locus",), ["mcp", "--profile", "tiny"]),
])
def test_stdio_invalid_profile_flag_exits(tmp_path, module, args):
    proc, _ = _stdio(tmp_path, [_INIT], args=args, module=module)
    assert proc.returncode != 0
    assert "tiny" in proc.stderr


@pytest.mark.parametrize("module,args", [
    (("locus.mcp.server",), []),
    (("locus",), ["mcp"]),
])
def test_stdio_invalid_profile_env_exits(tmp_path, module, args):
    proc, resp = _stdio(tmp_path, [_INIT], args=args, module=module, profile_env="tiny")
    assert proc.returncode == 2
    assert PROFILE_ENV in proc.stderr and "core, full" in proc.stderr
    assert resp == []


# ---------------------------------------------------------------------------
# HTTP transport
# ---------------------------------------------------------------------------

def test_http_dispatch_honours_profile(tmp_path):
    engine = LocusEngine(store_path=tmp_path / ".locus")
    core = _dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, engine, profile="core")
    full = _dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, engine, profile="full")
    assert _names(core) == list(CORE_TOOLS)
    assert _names(full) == list(TOOLS)
    hidden = _dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "locus_kg_stats", "arguments": {}}},
                       engine, profile="core")
    assert hidden["result"]["isError"] is True
    assert "--profile full" in hidden["result"]["content"][0]["text"]


def _rpc(port: int, payload: dict) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/rpc", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


@pytest.mark.parametrize("profile,env,expected", [
    (None, None, CORE_TOOLS),
    ("full", None, tuple(TOOLS)),
    (None, "full", tuple(TOOLS)),
    ("core", "full", CORE_TOOLS),
])
def test_http_server_honours_profile(tmp_path, monkeypatch, profile, env, expected):
    monkeypatch.delenv(PROFILE_ENV, raising=False)
    if env:
        monkeypatch.setenv(PROFILE_ENV, env)
    engine = LocusEngine(store_path=tmp_path / ".locus")
    server = make_server(engine, host="127.0.0.1", port=0, profile=profile)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert _names(_rpc(port, _LIST)) == list(expected)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/tools", timeout=10) as r:
            listed = [t["name"] for t in json.loads(r.read())["tools"]]
        assert listed == list(expected)
        init = _rpc(port, _INIT)
        assert init["result"]["protocolVersion"] == "2024-11-05"
    finally:
        server.shutdown()
        server.server_close()


def test_http_make_server_rejects_unknown_profile(tmp_path, monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, "tiny")
    engine = LocusEngine(store_path=tmp_path / ".locus")
    with pytest.raises(ValueError, match=PROFILE_ENV):
        make_server(engine, host="127.0.0.1", port=0)
