# Locus vs OMPA: when to use which

Both libraries are by Micap AI. They share a local-first stance (SQLite, no required LLM calls to store or search) and both publish LongMemEval-S numbers from the same question set. The scores differ, and the libraries are not the same product. Do not merge them. Install only the one that matches the job, or both if you have both jobs.

## One-line choice

- **Use Locus** when you have documents (notes, specs, RFIs, or other markdown) and you need retrieval you can explain.
- **Use OMPA** when an AI agent needs a citable memory that survives sessions: a markdown vault, a palace, and an optional audit trail.
- **Use both** when an agent must remember decisions *and* search a document corpus. [Cortex](https://github.com/jmiaie/cortex-core) sits in front: it routes a query to memory and search backends, escalates when it is unsure, and fuses their answers. CognitionOS is a private, compliance-oriented layer on top of both and is not a public install.

## Side by side

| | Locus | OMPA |
| --- | --- | --- |
| Job | Explainable retrieval over your files | Persistent agent memory (write path + search) |
| Package | `pip install locus-rag` (this repo, 1.4.0) | `pip install ompa` |
| Requires | Python 3.11+, zero runtime dependencies | Python 3.10+, Typer / Rich / python-frontmatter; optional `ompa[semantic]` for local embeddings |
| You point it at | A folder of documents (Markdown, text, HTML, RST, AsciiDoc and code by default; `--pattern '**/*.md'` for Markdown only) | A vault (`ompa init`) |
| Typical commands | `locus index ./notes` then `locus retrieve "…"` | `ompa init`, `ompa write-note`, `ompa search`, `ompa session-start` |
| What you get back | Chunks tagged `via=bm25` on the default path. `--mode hybrid` can also tag `kg`, `link`, `structural`, `recency`, or `link_pop`. `explain` returns a narrative | Notes with path, line span, and content hash |
| Memory shape | Chunk index + temporal knowledge graph | Vault + palace (wings/rooms) + temporal knowledge graph |
| MCP | `locus mcp --store /path/to/.locus` | `uvx --from ompa ompa-mcp`, or `ompa-mcp` after `pip install ompa` |
| Docs | https://github.com/jmiaie/locus | https://jmiaie.github.io/ompa/ |
| LongMemEval-S (470 questions, shared harness) | R@5 0.977, MRR@10 0.911; opt-in dense re-rank plus date-aware ranking lifts MRR to 0.937 | R@5 0.981, MRR@10 0.933 |

Figures are from the published harness in the two repos, with caveats in each benchmark README. They are not a claim about hosted vendor services. OMPA's own 1.1.0 benchmark script also reports R@5 0.979 for hybrid search; the table uses the later shared run, which is the number both READMEs quote.

## Pick Locus if

- You want “search this directory and tell me why this chunk came back.”
- You care about a zero-dependency, deterministic, local index.
- You are building RAG over existing documentation, not a session log.
- You want a 30-second CLI try path: install, index, retrieve.

## Pick OMPA if

- The agent should still know last week's decision after the context window is gone.
- You want verbatim markdown the human can open in a vault, not a summary of what was said.
- You need citations, optional hash-chained audit, or right-to-erasure.
- You are wiring Claude Code, Cursor, or another MCP client as a memory layer, not as a doc search tool.

## Use both if

- The agent writes memory into OMPA and, in the same product, searches a document set with Locus.
- You want a routing gate in front of more than one “brain” (see Cortex).

Locus ships `OMPABridge` in the core. It reads the vault's markdown and `.palace/knowledge_graph.sqlite3` with the standard library (`locus ingest-ompa`). `pip install "locus-rag[ompa]"` is an optional extra that installs `ompa>=0.3.0` beside Locus; the bridge does not import that package. OMPA can sit beside Locus without replacing it.

## What not to do

- Do not install both just to compare benchmarks. They are measured on the same question set, but they index different kinds of state.
- Do not treat [`agnostic-obsidian`](https://github.com/jmiaie/agnostic-obsidian) as a third library. That repo is a historical name and portfolio mirror of OMPA. Use https://github.com/jmiaie/ompa.
- Do not call OMPA “vectorless RAG.” Locus searches documents you already have. OMPA is the memory an agent writes. The overlap is the temporal graph and local search, not the product.

## Install either in thirty seconds

```bash
# Retrieval over files (three notes: a single note gets a tiny score such as 0.000001, because BM25 IDF collapses)
pip install locus-rag
mkdir notes
printf '# Auth\n\nJWT tokens are validated on every request by the gateway.\n' > notes/auth.md
printf '# Billing\n\nInvoices are sent on the first of the month.\n' > notes/billing.md
printf '# Deploy\n\nProduction deploys require a green CI run.\n' > notes/deploy.md
locus index ./notes
locus retrieve "how are JWT tokens validated?"
# [1] auth.md  score=1.4692  via=bm25

# Memory for an agent. The CLI command is write-note, not write.
pip install ompa
mkdir my-vault && cd my-vault && ompa init
ompa write-note "We decided to use Postgres for sessions." --file-path work/decisions/postgres.md
ompa search "Postgres sessions"
```

The same OMPA write is `Ompa.write(...)` in the [OMPA README](https://github.com/jmiaie/ompa#quick-start). Without a semantic extra, `ompa search` is keyword-only (BM25). The `ompa` and `ompa-mcp` commands arrived in OMPA 1.3.0; on 1.2.1 and earlier the same commands are `ao` and `ao-mcp`, which keep working.
