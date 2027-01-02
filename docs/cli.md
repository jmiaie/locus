# CLI reference

The main commands of the `locus` command line (`locus-rag` is the same program). `locus --help` lists every command. Install or upgrade: [install.md](install.md). Moved here from the README. Back to the [README](../README.md).

## CLI Reference

```
locus [--store PATH] COMMAND [args]
```

| Command | Description |
|:---|:---|
| `demo` | Try Locus on a sample folder: copies 14 notes to `./locus-demo`, indexes them and runs four worked examples; `--dir PATH`, `--reset`. Never touches `--store`. See [demo.md](demo.md) |
| `index <path>` | Index files. Default file set: Markdown, `.txt`, `.rst`, `.adoc`, `.html`/`.htm` and common code and config files (`.py .js .ts .tsx .jsx .go .rs .java .rb .c .h .cpp .sh .sql .yaml .yml .toml .json`), case-insensitive; binary files skipped; inside virtual-environment, tool-cache and editor folders (`.venv`, `site-packages`, `.mypy_cache`, `.vscode` and similar) only Markdown is taken. `--pattern GLOB` indexes only that glob (`--pattern '**/*.md'` or env `LOCUS_INDEX_EXTENSIONS=md` for Markdown only); chunking `--chunk-words --overlap-words --heading-context --boundaries words\|lines`; `--follow-symlinks no\|inside\|all` (default no) |
| `retrieve <query>` | Retrieve; `--limit 5 --mode bm25\|hybrid --as-of 2024-01-01 --track --raw`; filters `--path --exclude-path --type --tag --any-tag --date-from --date-to --in-force --meta K=V --filters JSON`; `--expand rm3`; `--parent section\|doc`; `--llm rewrite\|multi\|hyde` (optional, network) |
| `explain <chunk_id>` | Explain retrieval; `--query "..."` |
| `status` | Corpus + KG + bulletin + budget stats |
| `session-start` | Warm context open |
| `wrap-up` | Session close + bulletin tick |
| `add-fact S P O` | Add KG triple; `--valid-from --valid-to --source` |
| `query-entity <name>` | KG entity facts; `--as-of` |
| `add-alias A B` | Register alias A → canonical B |
| `contradictions [entity]` | Find conflicting KG triples |
| `kg-view [entity]` | See the KG as a picture: writes one offline HTML page and opens it; `--out PATH --notes PATH --no-open`. See [See the graph](features.md#see-the-graph) |
| `kg-traverse <start>` | BFS traversal; `--depth 2 --direction out` |
| `kg-match` | Pattern match; `--subject --predicate --obj --as-of` |
| `forget <doc_path>` | Remove document from corpus |
| `sync <path>` | Full reindex (same default file set as `index`; `--pattern GLOB`) |
| `reindex` | Rebuild the search index from stored chunks; `--backend fts5\|legacy` |
| `watch <path>` | Auto-reindex on changes (same default file set as `index`); `--interval 5` |
| `mcp` | Start MCP stdio server; `--profile core\|full --rerank off\|dense --read-only` ([details](tools.md#tool-profiles)) |
| `serve` | Start HTTP JSON-RPC server; `--host 127.0.0.1 --port 7391 --token --cors-origin --read-only`. Threaded, 15s socket timeout, 1 MB body cap. Put TLS in a reverse proxy for any non-loopback bind. |
| `ingest-ompa <vault>` | Import OMPA vault |
| `benchmark <qa.json>` | Recall@K + MRR; `--k 1,3,5` |
| `doctor` | Health check report |
| `export-kg <path>` | Export KG; `--format graphml\|jsonl\|dot` |
