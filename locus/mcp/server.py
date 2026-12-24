"""
Locus MCP Server — Vectorless RAG as Model Context Protocol tools.
JSON-RPC over stdin/stdout. Compatible with Claude Desktop, Cursor, Windsurf.

Capabilities:
  tools     — every tool in locus.mcp.tools.TOOLS (RAG, KG, cluster, snapshot, feedback)
  resources — indexed documents browsable as locus://doc/{path}
  prompts   — 4 pre-built prompt templates with live context injection

Usage:
    claude mcp add locus -- python3 -m locus.mcp.server --store /path/to/.locus   # macOS / Linux
    claude mcp add locus -- py -3 -m locus.mcp.server --store C:\\path\\to\\.locus  # Windows
    locus mcp --store /path/to/.locus

Tool calls use the store given by --store. The core profile ignores a
``store_path`` argument. The full profile accepts one only when it stays
inside ``LOCUS_STORE_ROOTS`` (or the working directory and the store's parent).

Tool profiles: the server starts with the ``core`` profile (a small,
retrieval-focused tool set) unless ``--profile full`` or
``LOCUS_MCP_PROFILE=full`` asks for every tool. The flag wins over the env var.

Dense re-rank: off by default. ``--rerank dense`` or ``LOCUS_MCP_RERANK=dense``
re-ranks every search with embeddings (needs ``locus-rag[dense-lite]``); see
:mod:`locus.mcp.rerank`.

Read-only: ``--read-only`` or ``LOCUS_MCP_READ_ONLY=1`` lists and runs only the
tools that change nothing, in either profile, and opens the store read-only.
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from ..core import LocusEngine, __version__, expand_home, result_metadata
from ..hints import EMPTY_STORE_MCP, EMPTY_STORE_READ_ONLY, index_hint, report_score, store_is_empty
from .tools import (
    CORE_TOOLS,
    PROFILE_ENV,
    READ_ONLY_ENV,
    TOOL_ANNOTATIONS,
    TOOLS,
    profile_tools,
    read_only_tool,
    resolve_profile,
    resolve_read_only,
)
from .prompts import list_prompts, render_prompt
from . import rerank as _rerank

if TYPE_CHECKING:
    from ..cluster import LocusCluster

logger = logging.getLogger(__name__)

# Per-store engine cache
_engines: dict[str, LocusEngine] = {}
# Per-registry cluster cache
_clusters: dict[str, "LocusCluster"] = {}
# The re-rank mode each cached engine / cluster was built with: a cached one
# built under another mode is rebuilt, so a server started again in the same
# process (main() called twice) never keeps the previous --rerank setting.
_engine_modes: dict[str, tuple] = {}
_cluster_modes: dict[str, tuple] = {}
# Store configured by --store (or main(store_path=...)); used when a call omits store_path
_default_store: str = ".locus"


def _get_engine(store_path: str | None = None, read_only: bool = False) -> LocusEngine:
    if store_path is None:
        store_path = _default_store
    mode = (_rerank.get_mode(), read_only)
    if store_path not in _engines or _engine_modes.get(store_path) != mode:
        _engines[store_path] = LocusEngine(
            store_path=store_path, reranker=_rerank.make_reranker(), read_only=read_only
        )
        _engine_modes[store_path] = mode
    return _engines[store_path]


def _get_cluster(cluster_path: str, read_only: bool = False):
    mode = (_rerank.get_mode(), read_only)
    if cluster_path not in _clusters or _cluster_modes.get(cluster_path) != mode:
        from ..cluster import LocusCluster
        _clusters[cluster_path] = LocusCluster(
            registry_path=cluster_path, reranker_factory=_rerank.make_reranker,
            read_only=read_only,
        )
        _cluster_modes[cluster_path] = mode
    return _clusters[cluster_path]


def _more_tools_note() -> str:
    return (
        f" This server runs the core tool profile ({len(CORE_TOOLS)} of {len(TOOLS)} tools). "
        f"Knowledge-graph, bulletin, cluster, snapshot and feedback tools are available "
        f"when the server starts with --profile full (or {PROFILE_ENV}=full)."
    )


def profile_startup_hint(profile: str) -> str | None:
    """One stderr line saying which profile is active, or None for full."""
    if profile == "full":
        return None
    return (
        f"locus: serving the {profile} tool profile ({len(profile_tools(profile))} of "
        f"{len(TOOLS)} tools). Use --profile full or {PROFILE_ENV}=full for all tools."
    )


def read_only_startup_hint(profile: str) -> str:
    """The stderr line that says the server is read-only."""
    served = sum(read_only_tool(name) for name in profile_tools(profile))
    return (
        f"locus: read-only mode; {served} of the {profile} profile's "
        f"{len(profile_tools(profile))} tools are served, and the store is opened read-only."
    )


def _list_tools(profile: str | None = None, read_only: bool = False) -> dict:
    """tools/list result. ``profile=None`` lists every tool (no gating).

    *read_only* leaves out every tool that can change something, and ``track``.
    """
    tools = []
    for name in profile_tools(profile):
        if read_only and not read_only_tool(name):
            continue
        spec = TOOLS[name]
        description = spec["description"]
        if profile == "core" and name == "locus_status":
            description += _more_tools_note()
        annotations = dict(TOOL_ANNOTATIONS[name])
        schema = spec["input_schema"]
        if profile == "core":
            schema = _without_store_path(schema)
        if read_only and "track" in schema["properties"]:
            schema = {**schema, "properties": {k: v for k, v in schema["properties"].items() if k != "track"}}
            description += " This server is read-only: track is off and cannot be turned on."
        tools.append({
            "name": name,
            "title": annotations["title"],
            "description": description,
            "inputSchema": schema,
            "annotations": annotations,
        })
    return {"tools": tools}


def _without_store_path(schema: dict) -> dict:
    """Core-profile view of a tool schema: the per-call store override is not listed.

    The core profile serves one store, the one the server was started with.
    Listing ``store_path`` invited small models to fill it in, which sent the
    call to another (usually empty) store.  The argument is ignored.
    """
    props = schema.get("properties", {})
    if "store_path" not in props or "store_path" in schema.get("required", []):
        return schema
    return {**schema, "properties": {k: v for k, v in props.items() if k != "store_path"}}


def _hidden_tool_error(name: str, profile: str) -> dict:
    return {
        "error": (
            f"{name} is not available in the {profile} tool profile. "
            f"Restart the Locus MCP server with --profile full "
            f"(or set {PROFILE_ENV}=full) to use it."
        ),
        "tool": name,
        "profile": profile,
    }


def _read_only_error(name: str) -> dict:
    return {
        "error": (
            f"{name} is not available: this Locus MCP server is read-only. "
            f"To allow changes, restart it without --read-only and without {READ_ONLY_ENV}."
        ),
        "tool": name,
        "read_only": True,
    }


def _tool_response(result: dict) -> dict:
    """Wrap a tool result as MCP tools/call content."""
    response = {"content": [{"type": "text", "text": json.dumps(result, indent=2)}]}
    # Every tool reports a failure as a top-level "error" key.  Flag it as an
    # MCP tool error too, so a client or agent that checks isError sees it.
    # Before, only the profile refusal set the flag (2026-12-11 smoke test:
    # 4 of 5 error replies came back looking like successes).
    if isinstance(result, dict) and result.get("error"):
        response["isError"] = True
    return response


def _has_traversal(path: str) -> bool:
    return ".." in Path(path).parts


def _path_roots(env_name: str, engine: LocusEngine | None) -> list[Path]:
    """Directories a caller may point at.

    ``LOCUS_INDEX_ROOTS`` / ``LOCUS_STORE_ROOTS`` is a path-separator list.
    When unset, the working directory and the configured store's parent are
    allowed, which is enough to index notes next to the store and not
    ``/etc`` or a home directory the server was not started in.
    """
    raw = os.environ.get(env_name, "").strip()
    if raw:
        roots: list[Path] = []
        for part in raw.split(os.pathsep):
            part = part.strip()
            if part:
                roots.append(expand_home(part).resolve())
        return roots
    roots = [Path.cwd().resolve()]
    if engine is not None:
        parent = Path(engine.store_path).resolve().parent
        if parent not in roots:
            roots.append(parent)
    return roots


def _within(path: Path, root: Path) -> bool:
    """True when *path*, after resolving symlinks, is *root* or inside it."""
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def _inside_roots(path: Path, roots: list[Path]) -> bool:
    return any(_within(path, root) for root in roots)


def _check_index_path(path: str, engine: LocusEngine) -> Path | dict:
    """Allow an index target only inside ``LOCUS_INDEX_ROOTS``.

    A symlink whose target leaves those roots is refused: ``Path.resolve``
    follows it, and the resolved path then fails the root check. The error
    does not say whether a path outside the roots exists.
    """
    target = expand_home(path)
    try:
        resolved = target.resolve()
    except OSError:
        return {"error": "Invalid path", "files": 0, "chunks": 0, "triples": 0}
    if not _inside_roots(resolved, _path_roots("LOCUS_INDEX_ROOTS", engine)):
        return {
            "error": (
                "Path is outside the allowed index roots. Set LOCUS_INDEX_ROOTS "
                "to the directories this server may index."
            ),
            "files": 0,
            "chunks": 0,
            "triples": 0,
        }
    if not resolved.exists():
        return {"error": f"Path not found: {target}", "files": 0, "chunks": 0, "triples": 0}
    return target


def _store_path_error(store_path: str, engine: LocusEngine | None) -> str | None:
    """Refuse a full-profile store override that escapes the allowed roots."""
    if _has_traversal(store_path):
        return "Invalid store_path"
    target = expand_home(store_path)
    try:
        if target.is_absolute():
            resolved = target.resolve()
        else:
            resolved = (Path.cwd() / target).resolve()
    except OSError:
        return "Invalid store_path"
    roots = _path_roots("LOCUS_STORE_ROOTS", engine)
    # A relative path must also stay under the working directory, so
    # ``foo/../../etc`` cannot slip through when a root is elsewhere.
    if not target.is_absolute() and not _within(resolved, Path.cwd()):
        return "Invalid store_path"
    if not _inside_roots(resolved, roots):
        return (
            "store_path is outside the allowed store roots. Set LOCUS_STORE_ROOTS "
            "to the directories this server may open."
        )
    return None


def _resolve_engine(
    arguments: dict, engine: LocusEngine | None, profile: str | None = None,
    read_only: bool = False,
) -> LocusEngine | dict:
    """Pick the engine for a tool call.

    The core profile always uses the store the server was started with.
    ``store_path`` is not in that profile's schema and is ignored if a caller
    sends it anyway, so a prompt cannot redirect the server at another
    directory. The full profile still accepts ``store_path``, limited to
    ``LOCUS_STORE_ROOTS``. In-process use (``profile=None``) is unchanged.
    """
    store_path = arguments.get("store_path")
    if isinstance(store_path, str) and not store_path.strip():
        store_path = None  # an empty string means "not set", not "the working directory"
    if profile == "core":
        store_path = None
    if store_path is not None:
        store_path = str(store_path)
        if profile == "full":
            error = _store_path_error(store_path, engine)
            if error:
                return {"error": error}
        elif _has_traversal(store_path):
            return {"error": "Invalid store_path"}
        return _get_engine(store_path, read_only)
    if engine is not None:
        return engine
    return _get_engine(_default_store, read_only)


def _call_tool(
    name: str,
    arguments: dict,
    engine: LocusEngine | None = None,
    profile: str | None = None,
    read_only: bool = False,
) -> dict:
    """Run one tool. ``profile=None`` allows every tool (no gating).

    With *read_only*, a tool that can change something is refused before it
    runs, ``track`` is off whatever the call says, and any other store the call
    names is opened read-only too. A read-only *engine* turns the mode on.
    """
    read_only = read_only or bool(engine is not None and engine.read_only)
    if name not in TOOLS:
        return {"error": f"Unknown tool: {name}"}
    if read_only and not read_only_tool(name):
        # Before the profile check: "restart with --profile full" would not help.
        return _read_only_error(name)
    if name not in profile_tools(profile):
        return _hidden_tool_error(name, profile)
    if read_only and "track" in arguments:
        arguments = {**arguments, "track": False}

    try:
        # Cluster tools — separate code path
        if name in ("locus_cluster_retrieve", "locus_add_node", "locus_remove_node", "locus_list_nodes"):
            return _handle_cluster_tool(name, arguments, read_only)

        # locus_restore's store_path is the restore *target*, not the store to query
        if name == "locus_restore":
            return _restore(arguments)

        resolved = _resolve_engine(arguments, engine, profile, read_only)
        if isinstance(resolved, dict):
            return resolved
        engine = resolved
        engine.refresh()

        if name == "locus_index":
            if arguments.get("context_llm"):
                from ..llm import LLMError, OpenAICompatibleClient
                from ..retrieval.context import llm_context_hook
                try:
                    client = OpenAICompatibleClient.from_env()
                except LLMError as exc:
                    return {"error": str(exc)}
                engine.set_index_options(contextual=True, context_hook=llm_context_hook(client))
            elif "contextual" in arguments:
                engine.set_index_options(contextual=bool(arguments["contextual"]))
            if "toc" in arguments:
                engine.set_index_options(toc=bool(arguments["toc"]))
            inline = "content" in arguments or "virtual_path" in arguments
            if inline:
                if arguments.get("path"):
                    return {"error": "Give path, or content with virtual_path, not both.",
                            "files": 0, "chunks": 0, "triples": 0}
                if "content" not in arguments or not arguments.get("virtual_path"):
                    return {"error": "Inline indexing needs both content and virtual_path.",
                            "files": 0, "chunks": 0, "triples": 0}
                try:
                    return engine.index_text(arguments["content"], arguments["virtual_path"])
                except ValueError as exc:
                    return {"error": str(exc), "files": 0, "chunks": 0, "triples": 0}
            if not arguments.get("path"):
                return {"error": "Give path, or content with virtual_path.",
                        "files": 0, "chunks": 0, "triples": 0}
            pattern = arguments.get("pattern") or None
            if profile is not None:
                checked = _check_index_path(arguments["path"], engine)
                if isinstance(checked, dict):
                    return checked
            else:
                target = expand_home(arguments["path"])
                if not target.exists():
                    # A missing path used to come back as a success ("files": 1 was
                    # the store's document count) with only a hint.
                    return {"error": f"Path not found: {target}", "files": 0, "chunks": 0, "triples": 0}
            result = engine.index(arguments["path"], pattern=pattern)
            hint = index_hint(engine, arguments["path"], pattern, result, mcp=True)
            if hint:
                result["hint"] = hint
            return result

        if name == "locus_retrieve":
            from ..retrieval.classifier import QueryIntent
            raw_intent = arguments.get("intent")
            intent = QueryIntent(raw_intent) if raw_intent else None
            full_content = bool(arguments.get("full_content", False))
            extra = {}
            if "toc" in arguments:
                extra["toc"] = bool(arguments["toc"])
            if "meaning" in arguments:
                extra["meaning"] = bool(arguments["meaning"])
            chunks = engine.retrieve(
                query=arguments["query"],
                limit=min(int(arguments.get("limit", 5)), 20),
                as_of=arguments.get("as_of"),
                use_links=bool(arguments.get("use_links", True)),
                intent=intent,
                mode=arguments.get("mode"),
                track=bool(arguments.get("track", not read_only)),
                filters=arguments.get("filters") or None,
                expansion=arguments.get("expansion") or None,
                parent=arguments.get("parent") or None,
                **extra,
            )
            fms = engine.corpus.doc_frontmatter([c.doc_path for c in chunks]) if chunks else {}
            out = {
                "intent": intent.value if intent else "auto",
                "results": [
                    {
                        "chunk_id": c.chunk_id,
                        "doc_path": c.doc_path,
                        "score": report_score(c.score),
                        "provenance": c.provenance,
                        "content": c.content if (full_content or c.spans) else c.content[:600],
                        "entities": c.entities or [],
                        "citation": c.citation,
                        **({"spans": c.spans} if c.spans else {}),
                        # Frontmatter date/tags, so an agent need not call locus_explain per hit.
                        **result_metadata(fms.get(c.doc_path, {})),
                    }
                    for c in chunks
                ],
            }
            if not chunks and store_is_empty(engine):
                out["hint"] = EMPTY_STORE_READ_ONLY if read_only else EMPTY_STORE_MCP
            return out

        if name == "locus_retrieve_read":
            llm = None
            if arguments.get("llm"):
                from ..llm import LLMError, OpenAICompatibleClient
                try:
                    client = OpenAICompatibleClient.from_env()
                except LLMError as exc:
                    return {"error": str(exc)}

                def llm(question, hits, _client=client):
                    passages = "\n\n".join(
                        f"[{i}] {h.doc_path}: {(h.content or '')[:500]}"
                        for i, h in enumerate(hits[:4], 1)
                    ) or "(no passages)"
                    system = (
                        "You refine a lexical search. Given the question and the passages, "
                        "reply DONE if they already contain the answer. Otherwise reply with "
                        "ONE short keyword query that would find the missing fact. No explanation."
                    )
                    text = _client.chat(
                        [{"role": "system", "content": system},
                         {"role": "user", "content": f"Question: {question}\n\nPassages:\n{passages}"}],
                        max_tokens=64,
                    )
                    return text

            extra = {}
            if "toc" in arguments:
                extra["toc"] = bool(arguments["toc"])
            if arguments.get("mode"):
                extra["mode"] = arguments["mode"]
            try:
                result = engine.retrieve_read(
                    query=arguments["query"],
                    limit=min(int(arguments.get("limit", 5)), 20),
                    max_steps=int(arguments.get("max_steps", 3)),
                    llm=llm,
                    track=bool(arguments.get("track", False)),
                    **extra,
                )
            except ValueError as exc:
                return {"error": str(exc)}
            out = result.to_dict()
            for row in out["results"]:
                row["content"] = row["content"][:600]
            if not out["results"] and store_is_empty(engine):
                out["hint"] = EMPTY_STORE_READ_ONLY if read_only else EMPTY_STORE_MCP
            return out

        if name == "locus_explain":
            return engine.explain(
                chunk_id=arguments["chunk_id"],
                query=arguments.get("query"),
            )

        if name == "locus_add_fact":
            return engine.add_fact(
                subject=arguments["subject"],
                predicate=arguments["predicate"],
                object_=arguments["object"],
                valid_from=arguments.get("valid_from"),
                valid_to=arguments.get("valid_to"),
                source=arguments.get("source"),
            )

        if name == "locus_query_entity":
            return engine.query_entity(arguments["entity"], as_of=arguments.get("as_of"))

        if name == "locus_hot_context":
            hot = engine.bulletin.inject(token_limit=int(arguments.get("token_limit", 1500)))
            return {"hot_context": hot or "(empty)"}

        if name == "locus_promote":
            success = engine.bulletin.promote_to_pin(arguments["chunk_id"])
            return {"success": success, "chunk_id": arguments["chunk_id"]}

        if name == "locus_session_start":
            return engine.session_start()

        if name == "locus_wrap_up":
            return engine.wrap_up()

        if name == "locus_status":
            status = engine.status()
            status["rerank"] = _rerank.describe_reranker(engine.reranker)
            return status

        if name == "locus_forget":
            return engine.forget(arguments["doc_path"])

        if name == "locus_kg_stats":
            return engine.kg.stats()

        if name == "locus_sync":
            pattern = arguments.get("pattern") or None
            result = engine.sync(arguments["path"], pattern=pattern)
            hint = index_hint(engine, arguments["path"], pattern, result, mcp=True)
            if hint:
                result["hint"] = hint
            return result

        if name == "locus_contradictions":
            return engine.find_contradictions(entity=arguments.get("entity"))

        if name == "locus_add_alias":
            return engine.add_alias(arguments["alias"], arguments["canonical"])

        if name == "locus_suggest_aliases":
            return engine.suggest_aliases(threshold=float(arguments.get("threshold", 0.75)))

        if name == "locus_prepare_context":
            return engine.prepare_context(
                query=arguments["query"],
                limit=min(int(arguments.get("limit", 5)), 20),
                token_budget=int(arguments.get("token_budget", 4000)),
                rerank=bool(arguments.get("rerank", True)),
                as_of=arguments.get("as_of"),
            )

        if name == "locus_cache_stats":
            return engine.cache_stats()

        if name == "locus_clear_cache":
            return engine.clear_cache()

        if name == "locus_kg_traverse":
            return engine.kg_traverse(
                start=arguments["start"],
                max_depth=int(arguments.get("max_depth", 2)),
                predicate_filter=arguments.get("predicate_filter"),
                direction=arguments.get("direction", "both"),
            )

        if name == "locus_kg_match":
            return engine.kg_match(
                subject=arguments.get("subject", "*"),
                predicate=arguments.get("predicate", "*"),
                obj=arguments.get("obj", "*"),
                as_of=arguments.get("as_of"),
            )

        if name == "locus_doctor":
            return engine.doctor()

        if name == "locus_export_kg":
            return engine.export_kg(
                path=arguments["path"],
                fmt=arguments.get("format"),
            )

        if name == "locus_ingest_ompa":
            from ..bridge.ompa import OMPABridge, OMPASchemaError
            bridge = OMPABridge(engine, vault_path=arguments["vault_path"])
            try:
                return bridge.ingest(pattern=arguments.get("pattern", "**/*.md"))
            except OMPASchemaError as e:
                return {"error": f"OMPASchemaError: {e}"}

        if name == "locus_benchmark":
            from ..eval import LocusEval
            k_values = arguments.get("k_values", [1, 3, 5])
            ev = LocusEval(engine, k_values=k_values)
            report = ev.score_from_file(arguments["qa_file"])
            return report.to_dict()

        # Reasoning, corpus inspection, GitHub bridge
        if name == "locus_reason":
            return engine.reason(
                question=arguments["question"],
                max_depth=int(arguments.get("max_depth", 3)),
            )

        if name == "locus_find_paths":
            return {
                "paths": engine.find_paths(
                    entity_a=arguments["entity_a"],
                    entity_b=arguments["entity_b"],
                    max_depth=int(arguments.get("max_depth", 3)),
                    predicate_filter=arguments.get("predicate_filter"),
                )
            }

        if name == "locus_inspect":
            return engine.inspect_doc(
                doc_path=arguments["doc_path"],
                limit=int(arguments.get("limit", 20)),
            )

        if name == "locus_top_terms":
            return {"terms": engine.top_terms(limit=int(arguments.get("limit", 20)))}

        if name == "locus_ingest_github":
            from ..bridge.github import GitHubBridge
            bridge = GitHubBridge(engine, repo=arguments["repo"], token=arguments.get("token"))
            return bridge.ingest(
                branch=arguments.get("branch", "main"),
                path=arguments.get("path", ""),
                pattern=arguments.get("pattern", "*.md"),
            )

        # Query intelligence & snapshot
        if name == "locus_expand_query":
            return engine.expand_query(
                query=arguments["query"],
                max_expansions=int(arguments.get("max_expansions", 5)),
            )

        if name == "locus_multi_retrieve":
            queries = arguments["queries"]
            chunks = engine.multi_retrieve(
                queries=queries,
                limit=min(int(arguments.get("limit", 5)), 20),
                as_of=arguments.get("as_of"),
            )
            return {
                "queries": queries,
                "results": [
                    {
                        "chunk_id": c.chunk_id,
                        "doc_path": c.doc_path,
                        "score": report_score(c.score),
                        "provenance": c.provenance,
                        "content": c.content[:600],
                        "citation": c.citation,
                    }
                    for c in chunks
                ],
            }

        if name == "locus_timeline":
            return engine.timeline(
                entity=arguments["entity"],
                as_of=arguments.get("as_of"),
            )

        if name == "locus_snapshot":
            return engine.snapshot(arguments["output_path"])

        if name == "locus_snapshot_info":
            from ..snapshot import LocusSnapshot
            return LocusSnapshot.inspect(arguments["snapshot_path"])

        # Document intelligence
        if name == "locus_related_docs":
            return {
                "doc_path": arguments["doc_path"],
                "related": engine.related_docs(
                    arguments["doc_path"],
                    limit=int(arguments.get("limit", 5)),
                ),
            }

        if name == "locus_diff":
            return engine.diff(
                path=arguments["path"],
                pattern=arguments.get("pattern") or None,
            )

        # Annotations & feedback
        if name == "locus_annotate":
            return engine.annotate(
                chunk_id=arguments["chunk_id"],
                label=arguments["label"],
                note=arguments.get("note"),
            )

        if name == "locus_get_annotations":
            return engine.get_annotations(arguments["chunk_id"])

        if name == "locus_chunks_with_label":
            return engine.chunks_with_label(arguments["label"])

        if name == "locus_mark_relevant":
            return engine.mark_relevant(arguments["chunk_id"], arguments["query"])

        if name == "locus_mark_irrelevant":
            return engine.mark_irrelevant(arguments["chunk_id"], arguments["query"])

        return {"error": f"Unhandled tool: {name}"}

    except KeyError as e:
        return {"error": f"Missing required argument: {e}"}
    except Exception as e:
        logger.exception("Tool %s failed", name)
        # The message says what was wrong (for example which values a field
        # takes); the bare exception name alone ("ValueError") did not.
        detail = str(e).strip()
        return {"error": f"{type(e).__name__}: {detail}" if detail else type(e).__name__}


def _restore(arguments: dict) -> dict:
    from ..snapshot import LocusSnapshot
    # Restores requested over MCP must land inside the server's working directory.
    return LocusSnapshot.load(
        snapshot_path=arguments["snapshot_path"],
        store_path=arguments.get("store_path", ".locus-restored"),
        overwrite=bool(arguments.get("overwrite", False)),
        root=Path.cwd(),
    )


def _unavailable_nodes(cluster) -> dict:
    """Say which registered nodes a read-only server could not search, if any."""
    return {"unavailable": cluster.unavailable} if cluster.read_only and cluster.unavailable else {}


def _handle_cluster_tool(name: str, arguments: dict, read_only: bool = False) -> dict:
    cluster_path = arguments.get("cluster_path", "")
    if not cluster_path or _has_traversal(cluster_path):
        return {"error": "Invalid cluster_path"}
    cluster = _get_cluster(cluster_path, read_only)

    if name == "locus_cluster_retrieve":
        chunks = cluster.retrieve(
            query=arguments["query"],
            limit=min(int(arguments.get("limit", 5)), 20),
            nodes=arguments.get("nodes"),
            as_of=arguments.get("as_of"),
        )
        return {
            "results": [
                {
                    "chunk_id": c.chunk_id,
                    "doc_path": c.doc_path,
                    "score": report_score(c.score),
                    "provenance": c.provenance,
                    "content": c.content[:600],
                    "citation": c.citation,
                }
                for c in chunks
            ],
            **_unavailable_nodes(cluster),
        }

    if name == "locus_add_node":
        return cluster.add_node(arguments["name"], arguments["store_path"])

    if name == "locus_remove_node":
        return cluster.remove_node(arguments["name"])

    if name == "locus_list_nodes":
        return {"nodes": cluster.list_nodes(), **_unavailable_nodes(cluster)}

    return {"error": f"Unhandled cluster tool: {name}"}


# ------------------------------------------------------------------
# MCP Resources
# ------------------------------------------------------------------

def _handle_resources_list(engine: LocusEngine) -> dict:
    return {
        "resources": [
            {
                "uri": f"locus://doc/{doc_path}",
                "name": doc_path,
                "mimeType": "text/markdown",
                "description": f"Indexed document: {doc_path}",
            }
            for doc_path in engine.corpus.list_docs()
        ]
    }


def _handle_resources_read(uri: str, engine: LocusEngine) -> dict:
    if not uri.startswith("locus://doc/"):
        return {"error": f"Unknown URI scheme: {uri}"}
    doc_path = uri[len("locus://doc/"):]
    chunks = engine.corpus.get_chunks_for_doc(doc_path)
    if not chunks:
        return {"error": f"Document not found: {doc_path}"}
    content = "\n\n---\n\n".join(c.content for c in chunks)
    return {
        "contents": [
            {"uri": uri, "mimeType": "text/markdown", "text": content}
        ]
    }


# ------------------------------------------------------------------
# MCP Protocol
# ------------------------------------------------------------------

def _send(response: dict) -> None:
    sys.stdout.write(json.dumps(response) + "\n")
    sys.stdout.flush()


def _error(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def main(
    store_path: str = ".locus", profile: str | None = None, rerank: str | None = None,
    read_only: bool = False,
) -> None:
    """Run the stdio server.

    ``profile`` is ``"core"`` or ``"full"``; ``None`` reads ``LOCUS_MCP_PROFILE``
    and falls back to ``core``. An unknown name raises ValueError.

    ``rerank`` is ``"off"`` or ``"dense"``; ``None`` reads ``LOCUS_MCP_RERANK``
    and falls back to ``off``. An unknown name raises ValueError, and
    ``"dense"`` without its optional extra raises RuntimeError.

    ``read_only`` serves only the tools that change nothing and opens the store
    read-only; ``LOCUS_MCP_READ_ONLY=1`` does the same. A store that is missing
    or needs an upgrade then raises ReadOnlyStoreError.
    """
    global _default_store
    profile = resolve_profile(profile)
    read_only = resolve_read_only(read_only)
    _rerank.set_mode(_rerank.resolve_rerank(rerank))
    store_path = str(store_path)
    _default_store = store_path
    default_engine = _get_engine(store_path, read_only)
    # Resources and prompts take a store_path too. They have never been held to
    # the profile's rule for it; a read-only server holds them to it.
    params_profile = profile if read_only else None
    for hint in (
        profile_startup_hint(profile),
        read_only_startup_hint(profile) if read_only else None,
        _rerank.startup_hint(),
    ):
        if hint:
            print(hint, file=sys.stderr, flush=True)

    request: dict | None = None
    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                break

            request = json.loads(line.strip())
            method  = request.get("method", "")
            req_id  = request.get("id")
            params  = request.get("params", {})

            # Core MCP lifecycle
            if method == "initialize":
                _send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {
                            "tools":     {},
                            "resources": {},
                            "prompts":   {},
                        },
                        "serverInfo": {"name": "locus", "version": __version__},
                    },
                })

            elif method == "tools/list":
                _send({"jsonrpc": "2.0", "id": req_id, "result": _list_tools(profile, read_only)})

            elif method == "tools/call":
                result = _call_tool(
                    name=params["name"],
                    arguments=params.get("arguments", {}),
                    engine=default_engine,
                    profile=profile,
                    read_only=read_only,
                )
                _send({"jsonrpc": "2.0", "id": req_id, "result": _tool_response(result)})

            # Resources
            elif method == "resources/list":
                engine = _resolve_engine(params, default_engine, params_profile, read_only)
                if isinstance(engine, dict):
                    _send(_error(req_id, -32602, engine["error"]))
                    continue
                _send({"jsonrpc": "2.0", "id": req_id, "result": _handle_resources_list(engine)})

            elif method == "resources/read":
                engine = _resolve_engine(params, default_engine, params_profile, read_only)
                if isinstance(engine, dict):
                    _send(_error(req_id, -32602, engine["error"]))
                    continue
                result = _handle_resources_read(params.get("uri", ""), engine)
                _send({"jsonrpc": "2.0", "id": req_id, "result": result})

            # Prompts
            elif method == "prompts/list":
                _send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"prompts": list_prompts()},
                })

            elif method == "prompts/get":
                engine = _resolve_engine(params, default_engine, params_profile, read_only)
                if isinstance(engine, dict):
                    _send(_error(req_id, -32602, engine["error"]))
                    continue
                messages = render_prompt(
                    name=params.get("name", ""),
                    args=params.get("arguments", {}),
                    engine=engine,
                )
                _send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"messages": messages},
                })

            elif method == "ping":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {}})

            elif method in ("shutdown", "exit"):
                break

            elif "id" not in request:
                # Notifications (e.g. notifications/initialized) never get a response
                pass

            else:
                _send(_error(req_id, -32601, f"Method not found: {method}"))

        except Exception as e:
            req_id = request.get("id") if isinstance(request, dict) else None
            _send(_error(req_id, -32603, type(e).__name__))
            request = None


def cli(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Locus MCP stdio server")
    parser.add_argument("--store", default=".locus")
    add_profile_argument(parser)
    add_rerank_argument(parser)
    add_read_only_argument(parser)
    args = parser.parse_args(argv)
    try:
        profile = resolve_profile(args.profile)
        rerank = _rerank.set_mode(_rerank.resolve_rerank(args.rerank))
        read_only = resolve_read_only(args.read_only)
        if read_only:  # a store that cannot be opened is a startup error, not a traceback
            _get_engine(args.store, read_only)
    except (ValueError, RuntimeError) as e:
        parser.exit(2, f"error: {e}\n")
    main(store_path=args.store, profile=profile, rerank=rerank, read_only=read_only)


def add_profile_argument(parser: argparse.ArgumentParser) -> None:
    """Add --profile {core,full} to an argparse parser (shared by stdio and HTTP)."""
    parser.add_argument(
        "--profile",
        choices=("core", "full"),
        default=None,
        help=(
            f"Tool profile: core ({len(CORE_TOOLS)} retrieval tools, the default) or full "
            f"(all {len(TOOLS)} tools). Overrides env {PROFILE_ENV}."
        ),
    )



def add_read_only_argument(parser: argparse.ArgumentParser) -> None:
    """Add --read-only to an argparse parser (shared by every way to start a server)."""
    parser.add_argument(
        "--read-only",
        action="store_true",
        help=(
            "Serve only the tools that change nothing, and open the store read-only. "
            f"Also on with env {READ_ONLY_ENV}=1."
        ),
    )


def add_rerank_argument(parser: argparse.ArgumentParser) -> None:
    """Add --rerank {off,dense} to an argparse parser (shared by stdio and HTTP)."""
    parser.add_argument(
        "--rerank",
        choices=_rerank.RERANK_MODES,
        default=None,
        help=(
            "Re-rank every search: off (BM25 only, the default) or dense (embeddings, "
            'needs pip install "locus-rag[dense-lite]"; downloads an 87 MB model on first '
            f"use). Overrides env {_rerank.RERANK_ENV}."
        ),
    )


if __name__ == "__main__":
    cli()
