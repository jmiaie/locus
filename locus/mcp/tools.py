"""
Locus MCP tool definitions. The count is checked against README.md and docs/tools.md.

Descriptions are what an MCP client shows an agent: what the tool does, when to
pick a sibling instead, and any side effect the annotations do not already
state. Every parameter has a description. Names, required names, defaults and
runtime behaviour are unchanged.
"""

_UNSET = object()

_PATTERN_DESC = (
    "Glob of files to index, e.g. **/*.md. Omit for the default file set: Markdown, "
    ".txt, .rst, .adoc, .html/.htm and common code and config files "
    "(env LOCUS_INDEX_EXTENSIONS overrides it). Binary files are skipped."
)

_STORE = (
    "Another store to use for this call. Omit to use the store the server was "
    "started with. A value whose path parts include '..' is rejected. An empty "
    "string is treated as omitted."
)

_DATE = "Calendar date YYYY-MM-DD. Omit for no date cut."


def _string(description: str, *, default=_UNSET, enum=None) -> dict:
    prop: dict = {"type": "string", "description": description}
    if enum is not None:
        prop["enum"] = list(enum)
    if default is not _UNSET:
        prop["default"] = default
    return prop


def _integer(description: str, *, default=_UNSET) -> dict:
    prop: dict = {"type": "integer", "description": description}
    if default is not _UNSET:
        prop["default"] = default
    return prop


def _number(description: str, *, default=_UNSET) -> dict:
    prop: dict = {"type": "number", "description": description}
    if default is not _UNSET:
        prop["default"] = default
    return prop


def _boolean(description: str, *, default=_UNSET) -> dict:
    prop: dict = {"type": "boolean", "description": description}
    if default is not _UNSET:
        prop["default"] = default
    return prop


def _array(item_type: str, description: str, *, default=_UNSET) -> dict:
    prop: dict = {
        "type": "array",
        "items": {"type": item_type},
        "description": description,
    }
    if default is not _UNSET:
        prop["default"] = default
    return prop


def _store(description: str = _STORE) -> dict:
    """Optional per-call store override. No schema default: a listed ".locus" is sent back by clients."""
    return _string(description)


_FILTERS = {
    "type": "object",
    "description": (
        "Restrict results by source-document metadata. Unknown keys are rejected. "
        "Omit to search the whole store."
    ),
    "properties": {
        "path": _string(
            "Glob, or list of globs, the document path must match (e.g. specs/*)."
        ) | {"type": ["string", "array"], "items": {"type": "string"}},
        "exclude_path": _string(
            "Glob, or list of globs, to drop (e.g. archive/*)."
        ) | {"type": ["string", "array"], "items": {"type": "string"}},
        "type": _string(
            "Frontmatter type, or a list of types, the document must have."
        ) | {"type": ["string", "array"], "items": {"type": "string"}},
        "tags": _array("string", "Document must carry every one of these tags."),
        "tags_any": _array("string", "Document must carry at least one of these tags."),
        "date_from": _string("Keep documents whose frontmatter date is on or after YYYY-MM-DD."),
        "date_to": _string("Keep documents whose frontmatter date is on or before YYYY-MM-DD."),
        "as_of": _string(
            "Keep documents in force on YYYY-MM-DD. Honours a frontmatter supersedes link."
        ),
        "meta": {
            "type": "object",
            "description": (
                "Frontmatter field tests: {field: value} for equality, or "
                "{field: {op: value}} with op one of eq, ne, in, nin, gt, gte, lt, lte, "
                "contains, exists."
            ),
        },
    },
    "additionalProperties": False,
}


TOOLS: dict[str, dict] = {
    # ------------------------------------------------------------------
    # Core RAG
    # ------------------------------------------------------------------
    "locus_index": {
        "description": (
            "Index a file or directory into this store: BM25 postings plus triples "
            "extracted from the files. Unchanged files are skipped; changed files "
            "replace their chunks and extracted triples, and facts added with "
            "locus_add_fact are kept. Returns files, chunks and triples, plus hint "
            "when nothing matched and "
            "skipped_binary when binaries were skipped. "
            "Without disk access (e.g. over HTTP), pass content and virtual_path "
            "instead of path: the text is indexed as that relative doc_path, and "
            "locus_forget with the same virtual_path removes it. "
            "Use locus_diff (requires --profile full) to preview a folder, "
            "locus_sync (requires --profile full) to wipe and rebuild, "
            "locus_ingest_github (requires --profile full) or "
            "locus_ingest_ompa (requires --profile full) to import those sources. "
            "Calls the network only when context_llm is true, and then errors if "
            "OPENROUTER_API_KEY and OPENAI_API_KEY are both missing."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _string(
                    "File or directory to index. A leading ~ is expanded. "
                    "Give path, or content with virtual_path, not both."
                ),
                "content": _string(
                    "Inline text to index instead of reading path, up to 5 MB (locus serve caps a request body at 1 MB). "
                    "Needs virtual_path. Markdown unless virtual_path ends in another "
                    "supported extension such as .txt or .html."
                ),
                "virtual_path": _string(
                    "Relative doc_path for content, such as notes/standup.md. No leading / "
                    "or ~, no .. or . segments, no backslash or colon. Indexing the same "
                    "virtual_path again replaces that document."
                ),
                "pattern": _string(_PATTERN_DESC),
                "contextual": _boolean(
                    "Opt-in. Prepend an extractive context line (document title, heading "
                    "path, date) to each chunk's indexed text. Returned chunk text is "
                    "unchanged. Off when omitted. Changing it reindexes on this call."
                ),
                "context_llm": _boolean(
                    "Opt-in. Append one LLM sentence to the extractive context, using "
                    "OPENROUTER_API_KEY or OPENAI_API_KEY. Implies contextual. Off when "
                    "omitted. This is the only index flag that calls the network; it "
                    "errors if both keys are missing."
                ),
                "toc": _boolean(
                    "Opt-in. Build a heading tree so a later locus_retrieve can pass "
                    "toc true. Does not change default retrieve. Off when omitted."
                ),
                "store_path": _store(),
            },
        },
    },
    "locus_retrieve": {
        "description": (
            "Search the indexed corpus and return ranked chunks with a provenance tag "
            "(bm25, kg, link:hopN, structural, recency, link_pop). Hybrid names every "
            "signal that ranked a chunk, e.g. bm25+recency, and keeps the BM25 score. "
            "Default mode is bm25; "
            "as_of selects hybrid unless mode is set. Hybrid re-ranks the BM25 candidates. "
            "Each hit has date and tags when its document's frontmatter has them. "
            "limit above 20 is capped at 20. Content is cut to 600 characters unless "
            "full_content is true or parent is set. citation gives each hit's source path, "
            "line range and content_sha256, the SHA-256 of the file as it was indexed; hash "
            "the file and compare to see whether it changed since. "
            "An empty store adds hint telling you to call locus_index. "
            "Use locus_retrieve_read for a multi-step question, locus_prepare_context "
            "for one packed prompt, locus_multi_retrieve to fuse several wordings, "
            "locus_cluster_retrieve to search other nodes. "
            "track (default true) records hits on the hot-context bulletin only; "
            "documents, the knowledge graph and files are unchanged."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": _string(
                    "Search text. Empty words return no chunks. A word the corpus does not use "
                    "may still match a short list of close equivalents; explain says when that happened."
                ),
                "limit": _integer(
                    "Maximum hits. Default 5. Values above 20 are capped at 20. "
                    "With parent, this counts sections or documents, not chunks.",
                    default=5,
                ),
                "as_of": _string(
                    "Keep facts and documents in force on YYYY-MM-DD. Also selects "
                    "hybrid mode when mode is omitted."
                ),
                "use_links": _boolean(
                    "When mode is hybrid, include link-walking in the re-rank. "
                    "Has no effect on bm25. Default true.",
                    default=True,
                ),
                "full_content": _boolean(
                    "Return the full chunk text. Default false truncates content to "
                    "600 characters, except parent results, which stay full so spans match.",
                    default=False,
                ),
                "intent": _string(
                    "Hybrid re-rank bias. Omit to classify the query. Ignored when mode is bm25.",
                    enum=["kg_first", "bm25_first", "balanced"],
                ),
                "mode": _string(
                    "bm25 (default) returns lexical hits only. hybrid re-ranks those "
                    "candidates with the graph and metadata signals.",
                    enum=["bm25", "hybrid"],
                ),
                "track": _boolean(
                    "Record hits on the hot-context bulletin. Default true. "
                    "false leaves the bulletin unchanged. Neither value edits documents or the graph.",
                    default=True,
                ),
                "expansion": _string(
                    "LLM-free query expansion before BM25. rm3 uses pseudo-relevance feedback. "
                    "Omit to search the query as written. Turns toc off for this call.",
                    enum=["rm3"],
                ),
                "parent": _string(
                    "Return the enclosing section or the whole document instead of the "
                    "matched chunk. Each result's spans cite the match by character offset.",
                    enum=["section", "doc"],
                ),
                "filters": _FILTERS,
                "toc": _boolean(
                    "Run BM25 inside heading-tree sections, and fall back to flat BM25 "
                    "when the tree does not discriminate. Requires a store indexed with "
                    "toc true. Off when omitted."
                ),
                "meaning": _boolean(
                    "Opt-in. Let a local embedding model add notes BM25 missed. "
                    "Off when omitted. Needs the optional dense-lite extra."
                ),
                "store_path": _store(),
            },
            "required": ["query"],
        },
    },
    "locus_retrieve_read": {
        "description": (
            "Run locus_retrieve, read the passages, and optionally issue another query, "
            "fusing the lists with RRF so the original question is kept. With llm false "
            "(the default) the only extra query is identifier-like tokens found in the "
            "passages and absent from the question, such as ZX-9. "
            "Use locus_retrieve for a single search, locus_prepare_context when you want "
            "one packed string. max_steps is clamped to 1..8. limit above 20 is capped "
            "at 20. Returns results, steps and llm_used; content is cut to 600 characters. "
            "An empty store adds the same hint as locus_retrieve. "
            "Offline by default: it calls the network only when llm is true, and then "
            "errors if OPENROUTER_API_KEY and OPENAI_API_KEY are both missing. "
            "track (default false) records fused hits on the bulletin only; documents, "
            "the graph and files are unchanged."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": _string("Question to search, then refine from the passages."),
                "limit": _integer(
                    "Maximum fused hits. Default 5. Values above 20 are capped at 20.",
                    default=5,
                ),
                "max_steps": _integer(
                    "Rounds, including the first retrieve. Default 3. Clamped to 1..8.",
                    default=3,
                ),
                "llm": _boolean(
                    "Refine with a caller-configured OpenAI-compatible model. Default false "
                    "uses the identifier heuristic and does not call the network. "
                    "true errors when no API key is set.",
                    default=False,
                ),
                "mode": _string(
                    "Passed through to each retrieve: bm25 or hybrid. Omit for the store default "
                    "(bm25, unless that retrieve also receives as_of, which this tool does not).",
                    enum=["bm25", "hybrid"],
                ),
                "toc": _boolean(
                    "Pass through to each retrieve. Constrains BM25 to the heading tree "
                    "when the store was indexed with toc."
                ),
                "track": _boolean(
                    "Record the fused hits on the hot-context bulletin. Default false. "
                    "Does not edit documents or the graph.",
                    default=False,
                ),
                "store_path": _store(),
            },
            "required": ["query"],
        },
    },
    "locus_explain": {
        "description": (
            "Explain why chunk_id would match query: which BM25 terms hit, which graph "
            "entities link the document, and which structural signals fired, plus a "
            "plain-English narrative. The chunk does not have to come from a prior search. "
            "Use locus_retrieve to get chunk ids, locus_inspect to see one document's "
            "terms without a query. Returns the narrative and the per-signal evidence. "
            "Does not change the store. A missing chunk returns an error key."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "chunk_id": _string("Chunk id, usually from a prior locus_retrieve result."),
                "query": _string(
                    "Query to explain against. Omit to report signals that do not need one; "
                    "pass the original query when you have it."
                ),
                "store_path": _store(),
            },
            "required": ["chunk_id"],
        },
    },
    # ------------------------------------------------------------------
    # Knowledge Graph
    # ------------------------------------------------------------------
    "locus_add_fact": {
        "description": (
            "Insert one subject–predicate–object triple. Each call adds another row; "
            "it does not replace an earlier triple. Alias names resolve to the canonical "
            "entity before the write. "
            "Use locus_query_entity or locus_timeline to read facts, locus_contradictions "
            "to see conflicts, locus_index to extract triples from files. "
            "Returns added, the triple as text. Dates are optional open-ended windows."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": _string("Subject entity. A registered alias is stored as its canonical name."),
                "predicate": _string("Relation name, for example works_at or leads. Stored as given."),
                "object": _string("Object entity or literal. A registered alias is resolved first."),
                "valid_from": _string("First day the fact holds, YYYY-MM-DD. Omit for an open start."),
                "valid_to": _string("Last day the fact holds, YYYY-MM-DD. Omit for an open end."),
                "source": _string(
                    "Provenance string stored on the triple. Omit for a manual fact with no source. "
                    "Manual facts are kept when a document is reindexed or forgotten."
                ),
                "store_path": _store(),
            },
            "required": ["subject", "predicate", "object"],
        },
    },
    "locus_query_entity": {
        "description": (
            "Return every stored triple whose subject is entity, after alias resolution. "
            "Each fact includes predicate, object, valid_from, valid_to and source. "
            "Use locus_timeline for the same facts sorted by date, locus_kg_match for a "
            "wildcard pattern, locus_reason when the question names several entities. "
            "as_of drops facts outside that day. Does not change the graph. "
            "An unknown entity returns an empty facts list."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entity": _string("Entity name or registered alias."),
                "as_of": _string("Keep facts valid on YYYY-MM-DD. Omit for every fact."),
                "store_path": _store(),
            },
            "required": ["entity"],
        },
    },
    "locus_kg_stats": {
        "description": (
            "Count triples, distinct subjects and distinct sources in the knowledge graph. "
            "Returns triple_count, entity_count and source_count. "
            "Use locus_status for corpus, bulletin and resolver counts as well, "
            "locus_doctor for pass/warn/fail checks. Does not change the store."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"store_path": _store()},
        },
    },
    "locus_contradictions": {
        "description": (
            "Find triples that share a subject and predicate, differ in object, and have "
            "overlapping validity windows. Returns contradiction_count and contradictions. "
            "Pass entity to limit the scan; omit it for the whole graph. "
            "Use locus_query_entity to read one entity's facts, locus_add_fact to record "
            "a corrected triple (this call does not edit or delete anything)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entity": _string("Limit the scan to this subject. Omit for every entity."),
                "store_path": _store(),
            },
        },
    },
    "locus_add_alias": {
        "description": (
            "Register alias as another name for canonical, so later writes and queries "
            "resolve alias to canonical. Repeating the same pair leaves one mapping. "
            "Use locus_suggest_aliases to find candidate pairs first; this call does not "
            "merge existing triples. Returns alias and canonical."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "alias": _string("Variant name to resolve, for example Alex."),
                "canonical": _string("Name to store and query, for example Alex Rivera."),
                "store_path": _store(),
            },
            "required": ["alias", "canonical"],
        },
    },
    "locus_suggest_aliases": {
        "description": (
            "Propose entity-name pairs that look similar and are not yet aliases. "
            "Returns entity_count, suggestions and the threshold used. "
            "Does not register anything; call locus_add_alias for a pair you accept. "
            "A higher threshold returns fewer pairs. Does not change the store."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "threshold": _number(
                    "Minimum name similarity from 0 to 1. Default 0.75. "
                    "Higher returns fewer suggestions.",
                    default=0.75,
                ),
                "store_path": _store(),
            },
        },
    },
    # ------------------------------------------------------------------
    # Bulletin / session
    # ------------------------------------------------------------------
    "locus_hot_context": {
        "description": (
            "Return the hot-context bulletin as one string: pinned chunks, then recently "
            "retrieved ones, trimmed to token_limit. Returns hot_context, or the text "
            "'(empty)' when nothing is pinned or hot. "
            "Use locus_promote to pin a chunk, locus_session_start for stats plus this "
            "text, locus_retrieve to search. Does not change the bulletin."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "token_limit": _integer(
                    "Word budget for the returned text. Default 1500. "
                    "Pinned snippets are preferred over hot ones.",
                    default=1500,
                ),
                "store_path": _store(),
            },
        },
    },
    "locus_promote": {
        "description": (
            "Pin chunk_id on bulletin tier 0 so session decay does not archive it. "
            "Returns success false when that chunk is not already on the bulletin; "
            "retrieve it first so a hit exists to pin. Repeating a successful pin "
            "leaves it pinned. Does not edit the document or the graph. "
            "Use locus_hot_context to read the board, locus_wrap_up to age unpinned entries."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "chunk_id": _string("Chunk id already present on the bulletin."),
                "store_path": _store(),
            },
            "required": ["chunk_id"],
        },
    },
    "locus_session_start": {
        "description": (
            "Open a session: corpus, knowledge-graph, bulletin and resolver stats, plus "
            "hot-context text (or a line saying the board is empty). "
            "Use locus_status when you do not need the hot text, locus_wrap_up to age "
            "the board at the end. Does not change the store."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"store_path": _store()},
        },
    },
    "locus_wrap_up": {
        "description": (
            "Age the hot-context bulletin one round and archive tier-1 entries whose "
            "score falls below zero. Returns archived_entries plus bulletin and budget "
            "stats. Pinned chunks stay. Documents and graph facts are not deleted. "
            "Call at the end of a session; locus_session_start is the open, and "
            "locus_hot_context only reads the board."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"store_path": _store()},
        },
    },
    # ------------------------------------------------------------------
    # Corpus management
    # ------------------------------------------------------------------
    "locus_status": {
        "description": (
            "Status of the store: how many documents and chunks are indexed, plus "
            "knowledge-graph, bulletin, budget, resolver, annotation and feedback counts, "
            "the version and the retrieval mode. Call it with no arguments; it reads the "
            "server's store and does not change it. Use locus_doctor for pass/warn/fail "
            "checks, locus_kg_stats for graph counts alone, or locus_session_start when "
            "you also want the hot-context text."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"store_path": _store()},
        },
    },
    "locus_forget": {
        "description": (
            "Delete one document's chunks, search postings and auto-extracted triples. "
            "Facts added with locus_add_fact are kept. Returns removed_chunks, "
            "removed_triples and doc. A path that is not indexed removes nothing. "
            "Use locus_diff to preview a folder, locus_sync to drop every document "
            "and rebuild. This call does not delete the file on disk."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "doc_path": _string(
                    "Document path as stored, usually relative to the indexed folder."
                ),
                "store_path": _store(),
            },
            "required": ["doc_path"],
        },
    },
    "locus_sync": {
        "description": (
            "Delete every indexed document and its extracted triples, then index path "
            "from scratch. Facts added with locus_add_fact are kept. Returns the same "
            "counts as locus_index, including hint when nothing matched. "
            "Preview with locus_diff first; use locus_index to update without wiping, "
            "locus_forget to drop a single document. The files on disk are not deleted."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _string("Directory or file to rebuild the index from. A leading ~ is expanded."),
                "pattern": _string(_PATTERN_DESC),
                "store_path": _store(),
            },
            "required": ["path"],
        },
    },
    "locus_prepare_context": {
        "description": (
            "Search, optionally rerank, and pack the hits into one string under "
            "token_budget, with a confidence judgement and up to five entities' graph "
            "facts. Returns query, confidence, packed_context, tokens_used, token_budget, "
            "chunks_included, truncated, sources and kg_context. "
            "Use locus_retrieve when you need chunk ids and provenance, "
            "locus_retrieve_read for a multi-step question. Does not record bulletin "
            "hits and does not change documents or the graph. limit above 20 is capped."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": _string("Question to pack context for."),
                "limit": _integer(
                    "How many chunks to retrieve before packing. Default 5. Capped at 20.",
                    default=5,
                ),
                "token_budget": _integer(
                    "Maximum tokens in packed_context. Default 4000. "
                    "truncated is true when the pack stops early.",
                    default=4000,
                ),
                "rerank": _boolean(
                    "Apply the heuristic reranker after retrieval. Default true. "
                    "false keeps retrieval order.",
                    default=True,
                ),
                "as_of": _string(
                    "Point-in-time filter YYYY-MM-DD. Also selects hybrid retrieval "
                    "when the store default is bm25."
                ),
                "store_path": _store(),
            },
            "required": ["query"],
        },
    },
    "locus_cache_stats": {
        "description": (
            "Report the in-memory query-result cache: size, max_size, hits, misses "
            "and hit_rate. The cache is process-local and is cleared by index, forget "
            "and sync. Use locus_clear_cache to drop it now. Does not change the cache."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"store_path": _store()},
        },
    },
    "locus_clear_cache": {
        "description": (
            "Drop the in-memory query-result cache and zero its hit and miss counters. "
            "Returns cleared, how many entries were removed. A second call clears zero. "
            "Indexing already invalidates the cache; call this when you want a cold "
            "cache without reindexing. Documents and the graph are untouched."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"store_path": _store()},
        },
    },
    # ------------------------------------------------------------------
    # KG traversal, doctor, export
    # ------------------------------------------------------------------
    "locus_kg_traverse": {
        "description": (
            "Walk the knowledge graph breadth-first from start and return each reached "
            "entity mapped to its facts (subject, predicate, object, dates, source). "
            "direction limits the edges followed. An unknown start returns an empty object. "
            "Use locus_find_paths for paths between two named entities, locus_reason for "
            "a question, locus_query_entity for one entity's facts only. Does not change the graph."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "start": _string("Entity to start from. A registered alias is resolved."),
                "max_depth": _integer(
                    "Maximum hops from start. Default 2. Larger walks return more entities.",
                    default=2,
                ),
                "predicate_filter": _array(
                    "string",
                    "Follow only these predicates. Omit to follow every predicate.",
                ),
                "direction": _string(
                    "out follows subject to object, in follows object to subject, "
                    "both follows either. Default both.",
                    enum=["out", "in", "both"],
                    default="both",
                ),
                "store_path": _store(),
            },
            "required": ["start"],
        },
    },
    "locus_kg_match": {
        "description": (
            "Return triples matching a subject, predicate and object pattern. "
            "'*' matches any value. Examples: subject Alice with predicate and obj '*'; "
            "predicate leads; obj Acme. Returns pattern, count and triples. "
            "Use locus_query_entity when you only have a subject, locus_contradictions "
            "for conflicts. as_of keeps facts valid on that day. Does not change the graph."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": _string("Subject pattern. '*' matches any. Default '*'.", default="*"),
                "predicate": _string("Predicate pattern. '*' matches any. Default '*'.", default="*"),
                "obj": _string("Object pattern. '*' matches any. Default '*'.", default="*"),
                "as_of": _string("Keep triples valid on YYYY-MM-DD. Omit for every date."),
                "store_path": _store(),
            },
        },
    },
    "locus_doctor": {
        "description": (
            "Run store health checks (corpus, graph population, bulletin, resolver, "
            "store size, version) and return checks plus a pass/warn/fail summary. "
            "Use locus_status for raw counts without a verdict. Does not repair or "
            "change the store. An empty store warns rather than failing the call."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"store_path": _store()},
        },
    },
    "locus_export_kg": {
        "description": (
            "Write the knowledge graph to path as GraphML, JSONL or Graphviz DOT. "
            "Overwrites path when the file exists. Format is taken from format, or "
            "from the extension (.graphml, .jsonl, .dot, .gv); an unknown extension "
            "writes JSONL. Returns path, triples_exported and format. "
            "The graph in the store is not modified. Use locus_snapshot to archive "
            "the whole store, not just the graph."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _string(
                    "Output file path. An existing file is overwritten. "
                    ".graphml, .jsonl, .dot and .gv select the format when format is omitted."
                ),
                "format": _string(
                    "graphml, jsonl or dot. Omit to choose from the file extension.",
                    enum=["graphml", "jsonl", "dot"],
                ),
                "store_path": _store(),
            },
            "required": ["path"],
        },
    },
    "locus_ingest_ompa": {
        "description": (
            "Import an OMPA vault: index its markdown, then copy triples from "
            ".palace/knowledge_graph.sqlite3. Unchanged files are skipped, so a "
            "repeat imports only what changed. Returns vault, chunks_indexed, "
            "triples_imported and kg_source. A missing vault or a wrong-version "
            "graph returns an error before anything is written. "
            "Use locus_index for a normal folder, locus_ingest_github for a GitHub repo. "
            "Does not modify the vault."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "vault_path": _string("Path to the OMPA vault root (the folder that contains .palace)."),
                "pattern": _string(
                    "Glob of vault files to index. Default **/*.md.",
                    default="**/*.md",
                ),
                "store_path": _store(),
            },
            "required": ["vault_path"],
        },
    },
    "locus_benchmark": {
        "description": (
            "Score this store against a JSON file of {query, expected_docs} objects. "
            "Returns query_count, recall@k for each k, mrr, and misses (query, expected, "
            "retrieved). Does not change the store or the QA file. "
            "Index the corpus with locus_index first. Use locus_retrieve to debug one query."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "qa_file": _string(
                    "Path to a JSON array of {\"query\": \"...\", \"expected_docs\": [\"path.md\"]}."
                ),
                "k_values": _array(
                    "integer",
                    "Cutoffs for recall. Default [1, 3, 5]. MRR is always reported.",
                    default=[1, 3, 5],
                ),
                "store_path": _store(),
            },
            "required": ["qa_file"],
        },
    },
    # ------------------------------------------------------------------
    # Cluster (multi-node)
    # ------------------------------------------------------------------
    "locus_cluster_retrieve": {
        "description": (
            "Search the nodes in a cluster registry and fuse them with RRF. "
            "Provenance is prefixed with the node name, for example jarv:bm25. "
            "limit above 20 is capped. Content is cut to 600 characters. "
            "An empty registry or unknown node names return no results. "
            "Use locus_retrieve for this server's own store, locus_list_nodes to see "
            "names. Does not change any node's documents or graph."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": _string("Search text sent to each selected node."),
                "limit": _integer(
                    "Maximum fused hits. Default 5. Values above 20 are capped at 20.",
                    default=5,
                ),
                "nodes": _array(
                    "string",
                    "Node names to query. Omit to query every node in the registry.",
                ),
                "as_of": _string(
                    "Point-in-time filter YYYY-MM-DD, passed to each node. "
                    "Omit for the node's default retrieval."
                ),
                "cluster_path": _string(
                    "Path to the cluster registry JSON. A value whose path parts include '..' is rejected."
                ),
            },
            "required": ["query", "cluster_path"],
        },
    },
    "locus_add_node": {
        "description": (
            "Register name in the cluster registry at cluster_path, pointing at "
            "store_path. The same name replaces the registry entry and does not "
            "delete the previous store directory. Creates the store if it is missing. "
            "Returns added and store_path. Use locus_list_nodes to read the registry, "
            "locus_remove_node to drop a name, locus_cluster_retrieve to search."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _string("Node name, for example jarv. Replaces an existing entry of this name."),
                "store_path": _string("That node's Locus store directory. Created if missing."),
                "cluster_path": _string(
                    "Path to the cluster registry JSON. Created if missing. "
                    "A value whose path parts include '..' is rejected."
                ),
            },
            "required": ["name", "store_path", "cluster_path"],
        },
    },
    "locus_remove_node": {
        "description": (
            "Remove name from the cluster registry. Does not delete that node's store. "
            "Returns removed, or an error when the name is absent. "
            "Use locus_list_nodes to see names, locus_add_node to put one back."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": _string("Node name to drop from the registry."),
                "cluster_path": _string(
                    "Path to the cluster registry JSON. A value whose path parts include '..' is rejected."
                ),
            },
            "required": ["name", "cluster_path"],
        },
    },
    "locus_list_nodes": {
        "description": (
            "List every node in the cluster registry with its store path, corpus stats "
            "and graph stats. Returns nodes. An empty registry returns an empty list. "
            "Use locus_add_node and locus_remove_node to change membership, "
            "locus_cluster_retrieve to search. Does not change the registry."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "cluster_path": _string(
                    "Path to the cluster registry JSON. A value whose path parts include '..' is rejected."
                ),
            },
            "required": ["cluster_path"],
        },
    },
    # ------------------------------------------------------------------
    # Reasoning, corpus inspection, GitHub bridge
    # ------------------------------------------------------------------
    "locus_reason": {
        "description": (
            "Pick entities out of a question, walk their graph neighbourhood, and "
            "return paths that connect them. Returns question, entities_detected, "
            "reasoning_chains, entity_neighborhood and chain_count. "
            "Use locus_find_paths when you already know the two entities, "
            "locus_query_entity for one entity's facts, locus_retrieve when the "
            "answer is in document text. Does not change the graph. "
            "A question with fewer than two known entities returns no chains."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "question": _string("Natural-language question. Capitalised names and known entities are used."),
                "max_depth": _integer(
                    "Maximum hops when connecting a pair of entities. Default 3.",
                    default=3,
                ),
                "store_path": _store(),
            },
            "required": ["question"],
        },
    },
    "locus_find_paths": {
        "description": (
            "Find shortest knowledge-graph paths between entity_a and entity_b, up to "
            "max_depth hops. Returns paths, each with hops and a narrative. "
            "No path returns an empty list. "
            "Use locus_reason when the entities are buried in a question, "
            "locus_kg_traverse to list a neighbourhood rather than a path. "
            "Does not change the graph."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_a": _string("First entity. A registered alias is resolved."),
                "entity_b": _string("Second entity. A registered alias is resolved."),
                "max_depth": _integer("Maximum hops. Default 3. Paths longer than this are omitted.", default=3),
                "predicate_filter": _array(
                    "string",
                    "Only cross edges with these predicates. Omit to allow every predicate.",
                ),
                "store_path": _store(),
            },
            "required": ["entity_a", "entity_b"],
        },
    },
    "locus_inspect": {
        "description": (
            "Describe one indexed document: chunk_count, word_count, top_terms, "
            "entities and wikilinks. limit caps the term list (default 20). "
            "A path that is not indexed returns an error and no counts. "
            "Use locus_explain to see why a chunk matched a query, locus_related_docs "
            "for similar documents, locus_top_terms for the whole corpus. "
            "Does not change the store."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "doc_path": _string("Document path as stored by locus_index."),
                "limit": _integer("How many top terms to return. Default 20.", default=20),
                "store_path": _store(),
            },
            "required": ["doc_path"],
        },
    },
    "locus_top_terms": {
        "description": (
            "Return the corpus-wide top terms by document frequency. Each entry has "
            "the term, how many chunks contain it, and total term frequency. "
            "Returns terms, at most limit (default 20). "
            "Use locus_inspect for one document. An empty corpus returns an empty list. "
            "Does not change the store."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": _integer("How many terms to return. Default 20.", default=20),
                "store_path": _store(),
            },
        },
    },
    "locus_ingest_github": {
        "description": (
            "Fetch files from a GitHub repository over the network and index them "
            "into this store. Returns repo, branch, files_fetched, files_indexed and "
            "errors. Public repositories need no token; private ones fail without "
            "token or GITHUB_TOKEN. "
            "Use locus_index for a local folder, locus_ingest_ompa for an OMPA vault. "
            "Does not push or modify the repository. Fetched files are not kept after the call."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "repo": _string("GitHub repository as owner/repo, for example jmiaie/locus."),
                "branch": _string("Git branch to read. Default main.", default="main"),
                "path": _string(
                    "Subdirectory inside the repo. Default empty, which is the repo root.",
                    default="",
                ),
                "pattern": _string(
                    "Glob of files to fetch. Default *.md. Matched against each blob path.",
                    default="*.md",
                ),
                "token": _string(
                    "GitHub personal access token. Omit to use the GITHUB_TOKEN environment "
                    "variable. Leave both unset for a public repository."
                ),
                "store_path": _store(),
            },
            "required": ["repo"],
        },
    },
    # ------------------------------------------------------------------
    # Query intelligence & snapshot
    # ------------------------------------------------------------------
    "locus_expand_query": {
        "description": (
            "Rewrite a query by appending canonical names and first-hop neighbours "
            "for entities the words already match. Returns original, expanded, "
            "added_terms and entity_matches. Does not search and does not change the store. "
            "Pass expanded to locus_retrieve, or call locus_retrieve with expansion rm3 "
            "for a different, feedback-based expansion. max_expansions caps added terms."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": _string("Query text to expand. Unmatched words are left as written."),
                "max_expansions": _integer(
                    "Maximum extra terms to append. Default 5.",
                    default=5,
                ),
                "store_path": _store(),
            },
            "required": ["query"],
        },
    },
    "locus_multi_retrieve": {
        "description": (
            "Run each query independently and fuse the lists with reciprocal rank fusion. "
            "Returns queries and results (chunk_id, doc_path, score, provenance, content "
            "cut to 600 characters). limit above 20 is capped. An empty queries list "
            "returns no results. Does not record bulletin hits. "
            "Use locus_retrieve for one query, locus_expand_query when you want a "
            "rewritten string instead of hits, locus_retrieve_read to refine from passages."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "queries": _array(
                    "string",
                    "Query variants, for example a typo and a rephrase. Each is searched, then fused.",
                ),
                "limit": _integer(
                    "Maximum fused hits. Default 5. Values above 20 are capped at 20.",
                    default=5,
                ),
                "as_of": _string(
                    "Point-in-time filter YYYY-MM-DD for every variant. "
                    "Also selects hybrid mode on each retrieve."
                ),
                "store_path": _store(),
            },
            "required": ["queries"],
        },
    },
    "locus_timeline": {
        "description": (
            "List one entity's graph facts sorted by valid_from. Undated facts come last. "
            "Returns entity, event_count and timeline (date, valid_to, predicate, object, source). "
            "Use locus_query_entity for the same facts unsorted, locus_contradictions "
            "for conflicts. as_of drops facts not valid that day. Does not change the graph."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "entity": _string("Entity name or registered alias."),
                "as_of": _string("Keep facts valid on YYYY-MM-DD. Omit for the full timeline."),
                "store_path": _store(),
            },
            "required": ["entity"],
        },
    },
    "locus_snapshot": {
        "description": (
            "Archive this store (corpus, graph, bulletin, resolver and the SQLite files) "
            "to a .tar.gz. Appends .tar.gz if output_path does not end in .gz, and "
            "overwrites an existing file at the destination. Returns path, store_path, "
            "files_archived and size_bytes. The live store is not deleted. "
            "Use locus_snapshot_info to look inside an archive, locus_restore to extract one."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "output_path": _string(
                    "Destination archive path, for example backup.tar.gz. "
                    "An existing file there is overwritten. .tar.gz is appended when missing."
                ),
                "store_path": _store(),
            },
            "required": ["output_path"],
        },
    },
    "locus_restore": {
        "description": (
            "Extract a snapshot archive into store_path (default .locus-restored). "
            "The target must be a relative path inside the server working directory; "
            "anything else is refused. An existing directory is refused unless overwrite "
            "is true, and only an empty directory or an existing Locus store is wiped. "
            "Does not modify the archive. Use locus_snapshot to create one, "
            "locus_snapshot_info to inspect without extracting."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "snapshot_path": _string("Path to the .tar.gz archive produced by locus_snapshot."),
                "store_path": _string(
                    "Directory to extract into. Default .locus-restored. "
                    "Must stay inside the server working directory. "
                    "Refused if it exists unless overwrite is true.",
                    default=".locus-restored",
                ),
                "overwrite": _boolean(
                    "Wipe store_path before extracting. Default false. "
                    "Only an empty directory or an existing Locus store can be wiped.",
                    default=False,
                ),
            },
            "required": ["snapshot_path"],
        },
    },
    "locus_snapshot_info": {
        "description": (
            "List the files inside a snapshot archive without extracting it. "
            "Returns snapshot, archive_size_bytes, uncompressed_bytes, file_count and files. "
            "A missing archive returns an error. Does not write to disk. "
            "Use locus_restore to extract, locus_snapshot to create an archive."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "snapshot_path": _string("Path to the .tar.gz archive to inspect."),
            },
            "required": ["snapshot_path"],
        },
    },
    # ------------------------------------------------------------------
    # Document intelligence
    # ------------------------------------------------------------------
    "locus_related_docs": {
        "description": (
            "Find documents most similar to doc_path by TF-IDF cosine over the "
            "existing term index. No embeddings and no network. Returns doc_path and "
            "related (other paths and scores), at most limit (default 5). "
            "An unknown doc_path returns no neighbours. "
            "Use locus_retrieve to search by words, locus_inspect to describe one "
            "document. Does not change the store."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "doc_path": _string("Indexed document to compare against."),
                "limit": _integer("How many similar documents to return. Default 5.", default=5),
                "store_path": _store(),
            },
            "required": ["doc_path"],
        },
    },
    "locus_diff": {
        "description": (
            "Compare a folder to the index and list files that are new, changed, "
            "deleted or unchanged. Does not modify the corpus, the graph or the files. "
            "Uses the same default file set as locus_index. "
            "Call this before locus_sync. Use locus_index to apply an incremental update, "
            "locus_forget to drop one document."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": _string("File or directory to compare with the index. A leading ~ is expanded."),
                "pattern": _string(_PATTERN_DESC),
                "store_path": _store(),
            },
            "required": ["path"],
        },
    },
    # ------------------------------------------------------------------
    # Annotations & feedback
    # ------------------------------------------------------------------
    "locus_annotate": {
        "description": (
            "Store a label and optional note on a chunk. Another label on the same "
            "chunk is kept; the same label replaces its note. Returns chunk_id, label "
            "and note. Does not change chunk text or the graph. "
            "Use locus_get_annotations to read them, locus_chunks_with_label to find "
            "chunks, locus_mark_relevant when you want a retrieval boost instead of a label."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "chunk_id": _string("Chunk id to label. The chunk does not have to still be indexed."),
                "label": _string("Label string, for example important, outdated or reviewed."),
                "note": _string("Optional free-text note stored with the label. Omit for no note."),
                "store_path": _store(),
            },
            "required": ["chunk_id", "label"],
        },
    },
    "locus_get_annotations": {
        "description": (
            "Return every label and note stored on chunk_id, oldest first. "
            "Returns chunk_id and annotations (label, note, created_at). "
            "An unlabelled chunk returns an empty list. "
            "Use locus_annotate to write a label, locus_chunks_with_label to search "
            "by label. Does not change labels."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "chunk_id": _string("Chunk id whose labels you want."),
                "store_path": _store(),
            },
            "required": ["chunk_id"],
        },
    },
    "locus_chunks_with_label": {
        "description": (
            "Return chunk ids that carry label, newest first. Returns label and chunk_ids. "
            "An unused label returns an empty list. "
            "Use locus_get_annotations to read notes for one chunk, locus_annotate to add "
            "a label. Does not change labels."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "label": _string("Label to look up, matched as stored."),
                "store_path": _store(),
            },
            "required": ["label"],
        },
    },
    "locus_mark_relevant": {
        "description": (
            "Remember that chunk_id was useful for query, so a later rerank adds +0.25 "
            "for that pair. Returns chunk_id, query and signal relevant. "
            "The opposite is locus_mark_irrelevant (-0.40); marking the same pair again "
            "replaces the previous signal. Does not change chunk text. "
            "Use locus_annotate for a human label that does not affect ranking."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "chunk_id": _string("Chunk id to boost for this query."),
                "query": _string("Query text the boost applies to. Matched by a hash of the text."),
                "store_path": _store(),
            },
            "required": ["chunk_id", "query"],
        },
    },
    "locus_mark_irrelevant": {
        "description": (
            "Remember that chunk_id was not useful for query, so a later rerank subtracts "
            "0.40 for that pair. Returns chunk_id, query and signal irrelevant. "
            "The opposite is locus_mark_relevant (+0.25); marking the same pair again "
            "replaces the previous signal. Does not change chunk text or delete the chunk."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "chunk_id": _string("Chunk id to penalise for this query."),
                "query": _string("Query text the penalty applies to. Matched by a hash of the text."),
                "store_path": _store(),
            },
            "required": ["chunk_id", "query"],
        },
    },
}


# ----------------------------------------------------------------------
# Tool profiles
# ----------------------------------------------------------------------
# "core" is the default: a small, retrieval-focused set ("search your documents,
# and see why"). "full" serves every tool in TOOLS. Choose with --profile or
# LOCUS_MCP_PROFILE; the flag wins over the env var.

PROFILE_ENV = "LOCUS_MCP_PROFILE"
DEFAULT_PROFILE = "core"

CORE_TOOLS: tuple[str, ...] = (
    "locus_index",
    "locus_retrieve",
    "locus_retrieve_read",
    "locus_explain",
    "locus_status",
    "locus_inspect",
    "locus_related_docs",
    "locus_forget",
)

PROFILES: dict[str, tuple[str, ...]] = {
    "core": CORE_TOOLS,
    "full": tuple(TOOLS),
}


def resolve_profile(flag: str | None = None, environ: dict | None = None) -> str:
    """Return the active profile name: *flag*, else $LOCUS_MCP_PROFILE, else core.

    Raises ValueError for an unknown name so callers can exit with a clear message.
    """
    import os
    env = os.environ if environ is None else environ
    raw = flag if flag is not None else env.get(PROFILE_ENV)
    if raw is None or not str(raw).strip():
        return DEFAULT_PROFILE
    name = str(raw).strip().lower()
    if name not in PROFILES:
        source = "--profile" if flag is not None else PROFILE_ENV
        raise ValueError(
            f"Unknown {source} value {raw!r}; choose one of: {', '.join(PROFILES)}"
        )
    return name


def profile_tools(profile: str | None) -> tuple[str, ...]:
    """Tool names served by *profile*. ``None`` means every tool (no gating)."""
    if profile is None:
        return PROFILES["full"]
    return PROFILES[profile]


# ----------------------------------------------------------------------
# Read-only mode
# ----------------------------------------------------------------------
# --read-only or LOCUS_MCP_READ_ONLY=1 serves only the tools whose readOnlyHint
# is true (in whichever profile is active) and opens the store with SQLite's
# mode=ro. OMPA's server takes the same flag and OMPA_MCP_READ_ONLY.

READ_ONLY_ENV = "LOCUS_MCP_READ_ONLY"


def resolve_read_only(flag: bool = False, environ: dict | None = None) -> bool:
    """True when *flag* is set or $LOCUS_MCP_READ_ONLY says so.

    Either one turns it on and neither turns the other off, so a client that
    adds arguments cannot loosen what the environment fixed. Raises ValueError
    for a value that is not a yes or no: a typo must not start a writable server.
    """
    import os
    env = os.environ if environ is None else environ
    raw = (env.get(READ_ONLY_ENV) or "").strip().lower()
    if raw not in ("", "0", "false", "no", "off", "1", "true", "yes", "on"):
        raise ValueError(f"Unknown {READ_ONLY_ENV} value {raw!r}; use 1 or 0")
    return bool(flag) or raw in ("1", "true", "yes", "on")


def read_only_tool(name: str) -> bool:
    """True if *name* may be called in read-only mode."""
    return TOOL_ANNOTATIONS[name]["readOnlyHint"]


# ----------------------------------------------------------------------
# MCP tool annotations (readOnlyHint / destructiveHint / idempotentHint /
# openWorldHint), sent with every tools/list entry. Not related to
# locus/annotations.py, which stores chunk labels.
#
# readOnlyHint is judged by user-visible state: the indexed documents, the
# knowledge graph, aliases, labels, feedback, the cluster registry and files on
# disk. locus_retrieve records hits in the hot-context bulletin by default
# (track=true); that only changes hot-context ranking, so it stays read-only.
# openWorldHint is true only where a call can reach the network: GitHub
# ingest, and the opt-in LLM paths (context_llm on locus_index, llm on
# locus_retrieve_read).  Reviewed 2026-12-13: locus_retrieve_read's llm
# defaults to false, but the hint describes what the tool *may* do, not its
# default, and MCP has no per-argument hint.  Marking it false would let a
# client that gates network tools on this hint allow an llm=true call it
# meant to block, so it stays true and the description says "offline by
# default" instead.
#
# title is a display name, longer than the tool name, and is also copied onto
# the tools/list entry as a top-level title.
# ----------------------------------------------------------------------

def _ro(title: str, open_world: bool = False) -> dict:
    return {
        "title": title,
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": open_world,
    }


def _rw(title: str, *, destructive: bool = False, idempotent: bool = False,
        open_world: bool = False) -> dict:
    return {
        "title": title,
        "readOnlyHint": False,
        "destructiveHint": destructive,
        "idempotentHint": idempotent,
        "openWorldHint": open_world,
    }


TOOL_ANNOTATIONS: dict[str, dict] = {
    # Core RAG
    "locus_index":            _rw("Index files into the store", idempotent=True, open_world=True),
    "locus_retrieve":         _ro("Search indexed documents"),
    "locus_retrieve_read":    _ro("Search, then read and refine", open_world=True),
    "locus_explain":          _ro("Explain why a chunk matched"),
    "locus_status":           _ro("Report full store status"),
    "locus_inspect":          _ro("Inspect one indexed document"),
    "locus_related_docs":     _ro("Find documents similar to one"),
    "locus_forget":           _rw("Remove one indexed document", destructive=True, idempotent=True),
    "locus_sync":             _rw("Wipe and rebuild the index", destructive=True, idempotent=True),
    "locus_diff":             _ro("Preview a reindex without writing"),
    "locus_prepare_context":  _ro("Pack retrieval into an answer context"),
    "locus_multi_retrieve":   _ro("Fuse several queries into one list"),
    "locus_expand_query":     _ro("Expand a query using the graph"),
    "locus_top_terms":        _ro("List the corpus top terms"),
    # Knowledge graph
    "locus_add_fact":         _rw("Add one knowledge-graph fact"),
    "locus_query_entity":     _ro("List facts about one entity"),
    "locus_kg_stats":         _ro("Count knowledge-graph facts"),
    "locus_kg_traverse":      _ro("Walk outward from one entity"),
    "locus_kg_match":         _ro("Match facts by a pattern"),
    "locus_contradictions":   _ro("Find overlapping contradicting facts"),
    "locus_add_alias":        _rw("Register an entity name alias", idempotent=True),
    "locus_suggest_aliases":  _ro("Suggest entity names that may match"),
    "locus_timeline":         _ro("List an entity's facts by date"),
    "locus_reason":           _ro("Find multi-hop graph chains"),
    "locus_find_paths":       _ro("Find graph paths between two entities"),
    "locus_export_kg":        _rw("Export the knowledge graph to a file", destructive=True, idempotent=True),
    # Bulletin and session
    "locus_hot_context":      _ro("Read the hot-context bulletin text"),
    "locus_promote":          _rw("Pin a chunk on the bulletin", idempotent=True),
    "locus_session_start":    _ro("Open a session and show hot context"),
    "locus_wrap_up":          _rw("Age the bulletin and close out"),
    # Cache, health, evaluation
    "locus_cache_stats":      _ro("Report query-cache hit statistics"),
    "locus_clear_cache":      _rw("Clear the in-memory query cache", idempotent=True),
    "locus_doctor":           _ro("Run store health checks"),
    "locus_benchmark":        _ro("Score retrieval against a QA file"),
    # Bridges
    "locus_ingest_ompa":      _rw("Import an OMPA vault into the store", idempotent=True),
    "locus_ingest_github":    _rw("Fetch and index a GitHub repository", open_world=True),
    # Cluster
    "locus_cluster_retrieve": _ro("Search every node in a cluster"),
    "locus_add_node":         _rw("Register a node in the cluster", destructive=True, idempotent=True),
    "locus_remove_node":      _rw("Unregister a node from the cluster", destructive=True, idempotent=True),
    "locus_list_nodes":       _ro("List cluster nodes and their stats"),
    # Snapshots
    "locus_snapshot":         _rw("Archive the store to a tar.gz", destructive=True, idempotent=True),
    "locus_restore":          _rw("Restore a store from a snapshot", destructive=True),
    "locus_snapshot_info":    _ro("Inspect a snapshot archive"),
    # Annotations and feedback
    "locus_annotate":         _rw("Attach a label and note to a chunk"),
    "locus_get_annotations":  _ro("Read labels and notes on a chunk"),
    "locus_chunks_with_label": _ro("List chunk ids that carry a label"),
    "locus_mark_relevant":    _rw("Boost a chunk for a query"),
    "locus_mark_irrelevant":  _rw("Penalise a chunk for a query"),
}
