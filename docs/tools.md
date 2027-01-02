# MCP tools

Full reference for the 48 MCP tools and the four prompts.

Register the server with:

```bash
claude mcp add locus -- locus mcp --store /path/to/.locus
```

With nothing installed, use `uvx locus-rag@latest mcp --store /path/to/.locus` so the client asks for the newest release. Install and upgrade: [install.md](install.md).

That is the same process as `python3 -m locus.mcp.server --store /path/to/.locus` (Windows: `py -3 -m locus.mcp.server --store C:\path\to\.locus`). Tool calls use that store. The core profile ignores `store_path`. The full profile accepts it only inside `LOCUS_STORE_ROOTS` (or the working directory and the store's parent). `locus_index` only indexes paths inside `LOCUS_INDEX_ROOTS`, with the same default.

## Tool profiles

The server has two tool profiles. **`core` is the default**: 8 core tools for "search your documents, and see why". **`full`** serves every tool in the table below.

| Tool | Read-only | Why it is in `core` |
|:---|:---|:---|
| `locus_index` | no | Build or update the index (unchanged files are skipped) |
| `locus_retrieve` | yes | The main search call, with provenance on every hit |
| `locus_retrieve_read` | yes | Search, read, and follow identifiers for multi-step questions |
| `locus_explain` | yes | Why a chunk came back for a query |
| `locus_status` | yes | What is indexed, and which profile is running |
| `locus_inspect` | yes | Top terms and entities of one document |
| `locus_related_docs` | yes | Similar documents, no embeddings |
| `locus_forget` | no (destructive) | Remove a document that should not be searched |

Knowledge-graph, bulletin and session, cluster, snapshot, annotation, feedback and bridge tools are in `full` only. To get every tool back:

```bash
claude mcp add locus -- locus mcp --store /path/to/.locus --profile full
# or set the env var for the server process
LOCUS_MCP_PROFILE=full locus mcp --store /path/to/.locus
```

`--profile` wins over `LOCUS_MCP_PROFILE`. An unknown value exits with an error. `locus serve` (HTTP) and `python -m locus.mcp.server` take the same flag and env var. Calling a tool that the active profile hides returns a tool error (`isError: true`) that names `--profile full`. In `core`, the `locus_status` description also says that more tools exist under `full`, and the server prints one line to stderr at startup.

### Read-only mode

For a workflow that should search and never change anything:

```bash
locus --store /path/to/.locus index ./docs          # build the index first
claude mcp add locus -- locus mcp --store /path/to/.locus --read-only
# or set the env var for the server process
LOCUS_MCP_READ_ONLY=1 locus mcp --store /path/to/.locus
```

`locus serve` and `python -m locus.mcp.server` take the same flag and variable. Either one turns the mode on, and neither turns the other off.

- **Listed and allowed:** the tools marked read-only, within the active profile. That is every `core` tool except `locus_index` and `locus_forget`. Calling any other tool returns an error with `isError: true` and `"read_only": true`.
- **Hit tracking is off,** even if a call sends `track: true`.
- **The store is opened read-only by SQLite,** so it also works on a read-only mount. Nothing is created, upgraded or re-indexed. A missing store stops the server at startup.
- **Other stores** a `full` profile call names (`store_path`, a cluster's nodes) must exist and are opened the same way. A cluster node that cannot be opened is left out, and the reply names it under `unavailable`. Resources and prompts follow the same `store_path` rules as tools in this mode.
- **Updates from outside are seen.** Run `locus index` from another process and the next call uses the new index. Changes to a cluster's registry are followed too.

Check it from the client: `locus_status` returns `"read_only": true`. Versions up to 1.6.0 do not know the flag and exit with an error.

It limits changes, not reading or the network. `locus_retrieve_read` with `llm: true` still calls the model you configured, and in `full`, `locus_diff`, `locus_benchmark` and `locus_snapshot_info` still read the path they are given.

### Citations

Each hit of `locus_retrieve`, `locus_retrieve_read`, `locus_multi_retrieve` and `locus_cluster_retrieve`, and the result of `locus_explain`, has a `citation`:

```json
{
  "path": "runbooks/restore.md",
  "line_start": 12,
  "line_end": 18,
  "content_sha256": "9f2c...",
  "indexed_at": "2026-12-22T00:01:30+00:00",
  "basis": "indexed"
}
```

- `content_sha256` is the SHA-256 of the whole source file **as it was indexed**, which is the version the returned text comes from; `basis` says so. It is not a hash of the file as it is now. Run `sha256sum` on the file and compare to see whether it changed since. For inline text it is the hash of the UTF-8 `content` that was sent.
- `line_start` and `line_end` are 1-based and inclusive, and count lines in that same version. They cover the whole chunk, also when `content` is cut to 600 characters. (With the `heading_context` chunking option, `content` starts with a copy of the headings above it, which can stand outside that range.) With `parent`, they cover the section or document, and each entry of `spans` has its own.
- `null` means not known: lines of HTML and RST files, lines of documents last indexed by 1.6 or older (run `locus index` once), and the hash after an index option changed and before the next `index`.

### Dense re-rank (opt-in)

Off by default: the server ranks with BM25 only, needs no model and makes no network calls. To re-rank every search with embeddings:

```bash
pip install "locus-rag[dense-lite]"           # fastembed on ONNX Runtime, no PyTorch
claude mcp add locus -- locus mcp --store /path/to/.locus --rerank dense
# or set the env var for the server process
LOCUS_MCP_RERANK=dense locus mcp --store /path/to/.locus
```

`--rerank` wins over `LOCUS_MCP_RERANK`; the values are `off` and `dense`. `locus serve` (HTTP) and `python -m locus.mcp.server` take the same flag and env var. With `dense`, every engine the server opens (the `--store` one, a `store_path` a call passes in the `full` profile, and the nodes of a cluster that `locus_cluster_retrieve` searches) uses the dense re-rank of [features.md](features.md#dense-re-rank-and-date-aware-ranking-optional-off-by-default): fastembed when `locus-rag[dense-lite]` is installed, otherwise sentence-transformers from `locus-rag[dense]`. If neither is installed the server exits at startup with the install command. `locus_status` reports the engine's re-rank under `rerank` (mode, backend and model), and the server prints one line to stderr at startup when it is on. The tool list and arguments do not change.

| (LongMemEval-S, 470 questions) | R@5 | MRR@10 | R_all@5 | nDCG@10 |
|---|---|---|---|---|
| `--rerank off` (default) | 0.9766 | 0.9107 | 0.8596 | 0.9043 |
| `--rerank dense` | 0.9787 | 0.9343 | 0.8872 | 0.9305 |

MRR@10, R_all@5 and nDCG@10 improve significantly; preference questions gain most (MRR 0.572 to 0.793). Measured again on 2026-12-13 through the server's own engines with `--rerank off` and `--rerank dense` (same numbers as the 2026-12-11 run); report, per-type results and latency in [`benchmarks/published/2026-12-13-rerank-off-on/`](../benchmarks/published/2026-12-13-rerank-off-on/).

Why it is opt-in: `locus-rag[dense-lite]` installs about 188 MB, the model downloads 87 MB on the first search (into `$FASTEMBED_CACHE_PATH`, default `~/.cache/fastembed`; `HF_HUB_OFFLINE=1` works after that), and the first search on a new corpus embeds every candidate document, about 7 s on 4 CPU threads. Later searches use the embedding cache. Turning it on downloads nothing until that first search.

[`glama.json`](../glama.json) at the repository root names `jmiaie` as maintainer so the Glama listing can be claimed. It does not change the server.

### Tool annotations

Every `tools/list` entry, in both profiles, carries a top-level `title` and an MCP `annotations` object with the same `title`, plus `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`, so clients can auto-approve read-only tools. Read-only is judged by what a user can see: documents, knowledge graph, aliases, labels, feedback, the cluster registry and files on disk. `locus_retrieve` records hits in the hot-context bulletin by default (`track: true`) and is still marked read-only; pass `track: false` for a call that writes nothing, or start the server in [read-only mode](#read-only-mode). Destructive tools are `locus_forget`, `locus_sync`, `locus_restore`, `locus_remove_node`, `locus_add_node` (replaces a node of the same name), and `locus_export_kg` and `locus_snapshot` (overwrite their output file). `openWorldHint` is true only for `locus_ingest_github` and for the opt-in LLM paths of `locus_index` (`context_llm`) and `locus_retrieve_read` (`llm`).

## MCP Tools

<details>
<summary><strong>All 48 tools</strong></summary>

| Tool | Description |
|:---|:---|
| `locus_index` | Index a file or directory; skips unchanged files. Without `pattern`, indexes Markdown, `.txt`, `.rst`, `.adoc`, `.html`/`.htm` and common code and config files (env `LOCUS_INDEX_EXTENSIONS` overrides; `pattern: "**/*.md"` for Markdown only); binary files are skipped, and inside virtual-environment, tool-cache and editor folders only Markdown is taken. Opt-in `contextual` (extractive BM25 prefix; `context_llm` appends one LLM sentence) and `toc` (heading tree) |
| `locus_retrieve` | BM25 retrieval (FTS5) with optional hybrid re-rank — returns chunks with provenance tags. Opt-in `toc` constrains BM25 to heading-tree sections |
| `locus_retrieve_read` | Bounded retrieve-then-read loop over `locus_retrieve` (heuristic, or an optional caller-configured LLM). Fuses steps with RRF |
| `locus_explain` | Explain *why* a chunk was retrieved for a query |
| `locus_add_fact` | Add a temporal KG triple (subject–predicate–object) |
| `locus_query_entity` | Query all KG facts about an entity; supports `as_of` |
| `locus_kg_stats` | Triple count, entity count, source count |
| `locus_kg_traverse` | BFS graph walk from a starting entity |
| `locus_kg_match` | Wildcard pattern match (`*` matches any) |
| `locus_contradictions` | Find conflicting triples (same predicate, different objects) |
| `locus_add_alias` | Register entity alias → canonical mapping |
| `locus_suggest_aliases` | Suggest entity name pairs that may be duplicates |
| `locus_hot_context` | Get the hot-tier bulletin board for context injection |
| `locus_promote` | Pin a chunk to Tier 0 (never auto-archived) |
| `locus_session_start` | Warm open: corpus + KG + bulletin stats + hot context |
| `locus_wrap_up` | Session close: tick bulletin decay, return summary |
| `locus_status` | Full store status: corpus, KG, bulletin, budget, resolver |
| `locus_forget` | Remove a document from the corpus |
| `locus_sync` | Full reindex: wipe and rebuild from directory (same default file set as `locus_index`) |
| `locus_doctor` | Health diagnostics — PASS / WARN / FAIL per check |
| `locus_export_kg` | Export KG to GraphML / JSONL / DOT |
| `locus_ingest_ompa` | Import an OMPA vault (markdown + KG triples) |
| `locus_benchmark` | Recall@K + MRR evaluation against a QA JSON file |
| `locus_cluster_retrieve` | Cross-node retrieval fused via RRF |
| `locus_add_node` | Register a named node in the cluster |
| `locus_remove_node` | Unregister a node |
| `locus_list_nodes` | List nodes with corpus and KG stats |
| `locus_prepare_context` | Retrieve, re-rank and pack results into a token budget |
| `locus_cache_stats` | Query cache size, hit rate, hits, misses |
| `locus_clear_cache` | Invalidate the query result cache |
| `locus_reason` | Multi-hop KG reasoning over the entities in a question |
| `locus_find_paths` | Shortest KG paths between two entities |
| `locus_inspect` | A document's chunks, top terms, entities and links |
| `locus_top_terms` | Corpus-wide top terms by document frequency |
| `locus_ingest_github` | Fetch and index markdown from a GitHub repository |
| `locus_expand_query` | Expand a query via KG aliases and first-hop neighbours |
| `locus_multi_retrieve` | Run several query variants and fuse with RRF |
| `locus_timeline` | Chronological KG facts for an entity |
| `locus_snapshot` | Archive the store to a `.tar.gz` |
| `locus_restore` | Restore a store from a snapshot (MCP: relative target inside the working dir) |
| `locus_snapshot_info` | List a snapshot's files and sizes |
| `locus_related_docs` | Similar documents by TF-IDF cosine (no embeddings) |
| `locus_diff` | Preview new / changed / deleted files before re-indexing (same default file set as `locus_index`) |
| `locus_annotate` | Attach a label and note to a chunk |
| `locus_get_annotations` | Labels and notes on a chunk |
| `locus_chunks_with_label` | Chunk IDs carrying a label |
| `locus_mark_relevant` | Persist a relevance boost for a chunk and query |
| `locus_mark_irrelevant` | Persist a relevance penalty for a chunk and query |

</details>

### MCP Prompts

Four templates rendered with live context before delivery to the model:

| Prompt | What it pre-fills |
|:---|:---|
| `locus_research` | Retrieved chunks for a topic |
| `locus_entity_summary` | All KG facts + document context for an entity |
| `locus_timeline` | Temporal fact diff for an entity between two dates |
| `locus_contradiction_analysis` | Contradictions framed for human resolution |
