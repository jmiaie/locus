<!-- mcp-name: io.github.jmiaie/locus -->
<div align="center">

# Locus

**Search your documents, and see why.**

Read-only, explainable retrieval over a folder of files, served to your agent over MCP.<br>
Zero runtime dependencies: no LLM, no GPU, no vector database.

[![PyPI](https://img.shields.io/pypi/v/locus-rag?color=blue&label=PyPI)](https://pypi.org/project/locus-rag/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green?logo=opensourceinitiative&logoColor=white)](https://github.com/jmiaie/locus/blob/main/LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP%20Registry-listed-blueviolet?logo=modelcontextprotocol&logoColor=white)](https://registry.modelcontextprotocol.io/?q=io.github.jmiaie/locus)
[![Python versions](https://img.shields.io/pypi/pyversions/locus-rag)](https://pypi.org/project/locus-rag/)
[![CI](https://github.com/jmiaie/locus/actions/workflows/ci.yml/badge.svg)](https://github.com/jmiaie/locus/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/version-1.7.1-blue)](https://github.com/jmiaie/locus/blob/main/CHANGELOG.md)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen)](https://github.com/jmiaie/locus/blob/main/pyproject.toml)
[![48 MCP Tools](https://img.shields.io/badge/MCP%20tools-48-blueviolet)](https://github.com/jmiaie/locus/blob/main/docs/tools.md)

</div>

| If you want to | Use |
|:---|:---|
| Search documents you already have, and see why each result came back | **Locus** (this repo) |
| Give an agent a memory it can write to and cite | **[OMPA](https://github.com/jmiaie/ompa)** |

Not sure which? [Locus vs OMPA](https://github.com/jmiaie/locus/blob/main/docs/locus-vs-ompa.md).

**Benchmark:** LongMemEval-S (470 questions): R@5 **0.977**, MRR@10 **0.911**, **2.3 ms** per query, **0** LLM calls. [Method and caveats](#benchmarks).

**Install** (needs [uv](https://docs.astral.sh/uv/); nothing to `pip install`):

```bash
# 1. index your folder (here ~/notes)
uvx locus-rag@latest --store ~/.locus index ~/notes
# 2. add the MCP server (Claude Code shown)
claude mcp add locus -- uvx locus-rag@latest mcp --store ~/.locus
# 3. ask your agent: "Search my notes for how JWT tokens are validated, and say why each result matched."
```

Other clients: [Install](#install).

<div align="center">

<img alt="Terminal demo of the Locus quick start: three notes are created, indexed with locus index, searched with locus retrieve, and the top hit is explained with locus explain." src="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/demo.gif" width="760">

**Works with** Claude Desktop · Claude Code · Cursor · VS Code · Codex · Windsurf · Python

[Quick start](#quick-start) &nbsp;·&nbsp;
[Install](#install) &nbsp;·&nbsp;
[Benchmarks](#benchmarks) &nbsp;·&nbsp;
[How it works](#how-it-works) &nbsp;·&nbsp;
[MCP tools](#mcp-tools) &nbsp;·&nbsp;
[CLI](#cli)

</div>

---

## Quick start

Try it in a terminal, no agent needed. Thirty seconds, Python 3.11+.

```bash
pip install locus-rag     # macOS / Linux: python3 -m pip install locus-rag · Windows: py -3 -m pip install locus-rag

mkdir notes
printf '# Auth\n\nJWT tokens are validated on every request by the gateway.\n' > notes/auth.md
printf '# Billing\n\nInvoices are sent on the first of the month.\n' > notes/billing.md
printf '# Deploy\n\nProduction deploys require a green CI run.\n' > notes/deploy.md
locus index ./notes
locus retrieve "how are JWT tokens validated?"
```

The last two commands print:

```
{
  "files": 3,
  "chunks": 3,
  "triples": 0
}

[1] auth.md  score=1.4692  via=bm25
------------------------------------------------------------
Auth

JWT tokens are validated on every request by the gateway.
```

You should see `auth.md` and `via=bm25`. `1.4692` is FTS5's score for this three-note corpus (SQLite 3.45). The corpus is three notes on purpose: with one note, BM25 IDF collapses, so the note is still the hit but its score is tiny (the CLI prints a score such as `0.000003`).

**No notes at hand?** `locus demo` creates a sample folder of 14 notes and walks through four questions: why a result matched, what was in force on a date, following a reference from one note to another, and narrowing to one kind of document. It writes only inside `./locus-demo`. The command arrived in release 1.4.1. With [uv](https://docs.astral.sh/uv/) and nothing installed: `uvx locus-rag@latest demo`. Guide: [four worked examples](https://github.com/jmiaie/locus/blob/main/docs/demo.md). Or try the same examples in a browser, with nothing to install: [Locus demo on Hugging Face](https://huggingface.co/spaces/jmiaie/locus-demo). Agents can try it too: the demo is an MCP server at `https://jmiaie-locus-demo.hf.space/gradio_api/mcp/` with three read-only tools over the sample notes and a private sandbox where an agent can add and search a few documents of its own; the page has the same as a "Your own files" tab.

Python:

```python
from locus import LocusEngine

engine = LocusEngine(store_path=".locus")
engine.index("./notes")
chunks = engine.retrieve("JWT authentication flow", limit=5)
for chunk in chunks:
    print(f"{chunk.doc_path}  via={chunk.provenance}")
print(engine.explain(chunks[0].chunk_id, query="JWT")["narrative"])
```

LangChain, LlamaIndex and the OpenAI Agents SDK: optional adapters, for example `pip install "locus-rag[langchain]"`. See [docs/integrations.md](https://github.com/jmiaie/locus/blob/main/docs/integrations.md).

## Install or upgrade

These commands install the newest release, or upgrade one you already have. Each was checked against PyPI `locus-rag` 1.7.1.

```bash
uv tool install --upgrade locus-rag     # install or upgrade the locus / locus-rag commands
pip install -U locus-rag                # same, into the current Python environment
uvx locus-rag@latest --version          # run the newest release with nothing installed
```

`uvx locus-rag` (no `@latest`) keeps the copy `uvx` cached on an earlier run, and `uvx` uses a version installed with `uv tool install` when one is present. `@latest` asks for the newest release. Pin a release, for example `uvx locus-rag@1.7.1`, when a setup must stay on one version. After `uv tool install` or `pip install`, `locus --version` prints the installed release. More detail: [docs/install.md](https://github.com/jmiaie/locus/blob/main/docs/install.md).

## Install

Every client runs the same server command, `uvx locus-rag@latest mcp --store /path/to/.locus`. `uvx` is part of [uv](https://docs.astral.sh/uv/); it downloads and runs Locus on demand, so there is no separate install step. `@latest` makes that start pick up a new release instead of a cached copy. Build the store first with `uvx locus-rag@latest --store /path/to/.locus index /path/to/folder`. Use an absolute store path in config files.

| Client | How to add Locus |
|:---|:---|
| Claude Code | `claude mcp add locus -- uvx locus-rag@latest mcp --store /path/to/.locus` |
| Codex | `codex mcp add locus -- uvx locus-rag@latest mcp --store /path/to/.locus` |
| VS Code | Run the `code --add-mcp` command below. |
| Claude Desktop | Settings > Developer > Edit Config opens `claude_desktop_config.json`. Add the JSON block below, then restart the app. |
| Cursor | Add the JSON block below to `~/.cursor/mcp.json` (every project) or `.cursor/mcp.json` (one project). |
| Windsurf | Use the app's "Open MCP config file" action and add the JSON block below. |

The JSON block for Claude Desktop, Cursor and Windsurf:

```json
{
  "mcpServers": {
    "locus": {
      "command": "uvx",
      "args": ["locus-rag@latest", "mcp", "--store", "/path/to/.locus"]
    }
  }
}
```

The VS Code command:

```bash
code --add-mcp '{"name":"locus","type":"stdio","command":"uvx","args":["locus-rag@latest","mcp","--store","/path/to/.locus"]}'
```

<details>
<summary>Config-file forms for Codex and VS Code, and client notes</summary>

Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.locus]
command = "uvx"
args = ["locus-rag@latest", "mcp", "--store", "/path/to/.locus"]
```

VS Code, in `.vscode/mcp.json` (the top-level key is `servers`, not `mcpServers`):

```json
{
  "servers": {
    "locus": {
      "type": "stdio",
      "command": "uvx",
      "args": ["locus-rag@latest", "mcp", "--store", "/path/to/.locus"]
    }
  }
}
```

These forms were checked against each vendor's documentation on 2026-12-11. If a client has moved its settings since, use its own "add MCP server" screen with the command `uvx` and the arguments shown. The package argument is `locus-rag@latest` so a client start asks for the newest release.

</details>

**Tool profile.** The server starts with the `core` profile: 8 core tools to index, search, read and explain. Add `--profile full` to the server command (or set `LOCUS_MCP_PROFILE=full`) for all 48 MCP tools. See [MCP tools](#mcp-tools).

**Read-only.** Add `--read-only` (or set `LOCUS_MCP_READ_ONLY=1`) to serve search without any way to change the index: writing tools are neither listed nor run, and the store is opened read-only. Each hit's `citation` gives the source lines and the SHA-256 of the file as indexed, so a workflow log can show later what was read. See [docs/tools.md](https://github.com/jmiaie/locus/blob/main/docs/tools.md#read-only-mode).

**Dense re-rank (opt-in).** Add `--rerank dense` to the server command (or set `LOCUS_MCP_RERANK=dense`) to re-rank every search with embeddings. It needs `pip install "locus-rag[dense-lite]"` (with `uvx`: `uvx --from "locus-rag[dense-lite]@latest" locus-rag mcp --store /path/to/.locus --rerank dense`) and downloads an 87 MB model on the first search. On LongMemEval-S it lifted MRR@10 from 0.911 to 0.934. It is off by default because of that download and because the first search on a new corpus takes several seconds. See [docs/tools.md](https://github.com/jmiaie/locus/blob/main/docs/tools.md#dense-re-rank-opt-in).

**Local models.** llama.cpp, LM Studio, Jan, Open WebUI and Ollama: setup, what was run and how small models did with the core tools are in [docs/local-models.md](https://github.com/jmiaie/locus/blob/main/docs/local-models.md). On 1.4.0, start the server from the folder that holds `.locus`; that page explains why. Release 1.4.1 removed the cause; if `uvx` already downloaded 1.4.0, run `uvx locus-rag@latest mcp ...` once or pin a release from 1.4.1 on, such as `locus-rag@1.7.1`.

**Without `uvx`.** After `pip install locus-rag`, the same server is `locus mcp --store /path/to/.locus`, or `python3 -m locus.mcp.server --store /path/to/.locus` (Windows: `py -3 -m locus.mcp.server --store C:\path\to\.locus`). Each tool call uses that store. The default core profile ignores a `store_path` argument. `--profile full` accepts one only inside `LOCUS_STORE_ROOTS` (or the working directory and the store's parent). `locus_index` only reads paths inside `LOCUS_INDEX_ROOTS` (the same default).

### Python package

```bash
pip install locus-rag          # macOS / Linux: python3 -m pip install locus-rag · Windows: py -3 -m pip install locus-rag
```

**Zero runtime dependencies.** Locus uses only Python stdlib: `sqlite3`, `re`, `pathlib`, `threading`, `http.server`, `hashlib`, `math`, `json`. **Requirements:** Python 3.11+.

Optional extras:

```bash
pip install "locus-rag[langchain]"      # LangChain retriever
pip install "locus-rag[llamaindex]"     # LlamaIndex retriever
pip install "locus-rag[openai-agents]"  # OpenAI Agents SDK tools
pip install "locus-rag[rerank]"         # optional cross-encoder reranker (sentence-transformers + PyTorch)
pip install "locus-rag[dense]"          # optional dense re-rank (sentence-transformers + PyTorch)
pip install "locus-rag[dense-lite]"     # the same dense re-rank on ONNX Runtime via fastembed, no PyTorch
pip install "locus-rag[ompa]"           # OMPA vault bridge
pip install "locus-rag[bench]"          # rank_bm25 baseline for benchmarks
pip install "locus-rag[dev]"            # pytest, coverage
```

Locus is listed on the official [MCP Registry](https://registry.modelcontextprotocol.io/?q=io.github.jmiaie/locus) as `io.github.jmiaie/locus`, described by [`server.json`](https://github.com/jmiaie/locus/blob/main/server.json). Clients that install from the registry run the published package version. To follow new releases, use `uvx locus-rag@latest mcp --store PATH`.

Since 1.1.0 the wheel installs both a `locus` and a `locus-rag` console script (same CLI). On 1.0.0, which has only `locus`, use `uvx --from locus-rag locus mcp`.

Containers and offline bundles: [docs/deployment.md](https://github.com/jmiaie/locus/blob/main/docs/deployment.md).

## Why Locus

Most agent-memory libraries call an LLM to extract facts before anything can be searched. Locus indexes the text itself. Results say why they came back (`via=bm25`, matched terms, linked entities). The default path is local and deterministic, and Locus only reads the folder you index: its own data lives in the store directory.

Sibling library: **[OMPA](https://github.com/jmiaie/ompa)** is the vault an agent writes memory into. Use Locus for document retrieval; use OMPA for persistent session memory. [When to use which](https://github.com/jmiaie/locus/blob/main/docs/locus-vs-ompa.md).

## Benchmarks

On the full LongMemEval-S set (470 questions) Locus reaches **R@5 0.977** and **MRR@10 0.911** at **2.3 ms** per query, with **0 LLM calls**. An opt-in dense re-rank plus date-aware ranking lifts MRR to **0.937**. The dense re-rank also runs without PyTorch (`locus-rag[dense-lite]`): on these 470 questions its top-10 lists matched the PyTorch re-rank on every question. R@5 is the share of questions with an answer session in the top 5. Method and caveats: [docs/benchmarks.md](https://github.com/jmiaie/locus/blob/main/docs/benchmarks.md) and [`benchmarks/README.md`](https://github.com/jmiaie/locus/blob/main/benchmarks/README.md).

On a 30-question stratified subset, run in one harness against default open-source libraries (not hosted vendor services; low power):

| System | MRR@10 |
| --- | --- |
| OMPA (hybrid search) | 0.967 |
| Letta archival API | 0.957 |
| **Locus** | **0.917** |
| Letta agent | 0.800 |
| mem0 | 0.722 |
| LangMem | 0.606 |
| Graphiti, cosine floor removed / default search | 0.547 / 0.428 |

In that run Locus made 0 LLM calls. mem0 made 49 calls per question, LangMem 53 and Graphiti 218 (gpt-4o-mini, upper bounds from gateway logs, including pilot runs). Per-question rows: [`benchmarks/published/2026-10-24-headtohead/`](https://github.com/jmiaie/locus/tree/main/benchmarks/published/2026-10-24-headtohead/).

The full tables (LongMemEval-S by question type, BEIR SciFact and NFCorpus, scaling to 100,000 documents, cost against LLM-memory libraries, and why vendors' published numbers are not comparable) are in [docs/benchmarks.md](https://github.com/jmiaie/locus/blob/main/docs/benchmarks.md). That page also shows how to score Locus on your own questions with `locus benchmark`.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/architecture-dark.svg">
  <img alt="Locus architecture: agent → interfaces (MCP, CLI, Python, HTTP) → BM25 stage 1 → optional re-rank → results with provenance; SQLite memory layer with temporal KG." src="https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/architecture-light.svg" width="100%">
</picture>

Locus has three layers: memory, retrieval and interface. Memory is SQLite: an FTS5 BM25 index, a temporal knowledge graph and an entity alias table. Retrieval runs in two stages. Stage 1 is always BM25. Stage 2 is an optional re-rank of the BM25 candidates with five graph and metadata signals (knowledge graph, link walk, structural, recency and link popularity), fused with weighted Reciprocal Rank Fusion. BM25 alone is the default because the hybrid re-rank did not beat it on the public BEIR test sets. The interfaces are the CLI, MCP over stdio, HTTP JSON-RPC and the Python API.

Layer diagram, the retrieval pipeline, analyzers and re-rank weights: [docs/architecture.md](https://github.com/jmiaie/locus/blob/main/docs/architecture.md).

## Features

- **Explanations.** `engine.explain(chunk_id, query=...)` returns the matched terms, linked entities and a plain-English narrative for any result.
- **Temporal knowledge graph.** Triples are extracted from prose during indexing. Query facts as of a date, traverse, pattern-match and find contradictions. `locus kg-view` [draws it](https://github.com/jmiaie/locus/blob/main/docs/features.md#see-the-graph) as one offline page in your browser.
- **Metadata filters.** Restrict results by path, frontmatter type, tags, date range or any frontmatter field. Filters never change scores.
- **Incremental, deterministic indexing.** Unchanged files are skipped, changed files are replaced in place, and symlinks are not followed by default. Markdown, text, reStructuredText, AsciiDoc, HTML and common code and config files are indexed by default.
- **Opt-in ranking extras, each measured.** Hybrid re-rank, RM3 query expansion, parent-child retrieval, a cross-encoder reranker, a dense re-rank (with or without PyTorch), date-aware ranking, LLM query rewriting and structure-aware retrieval. All are off by default.
- **Operations.** `locus doctor` health checks, a file watcher, a multi-node cluster, snapshots, knowledge-graph export (GraphML, JSONL, DOT) and an OMPA vault importer.

Each feature with its options and measured effect: [docs/features.md](https://github.com/jmiaie/locus/blob/main/docs/features.md). Structure-aware retrieval: [docs/structure-retrieval.md](https://github.com/jmiaie/locus/blob/main/docs/structure-retrieval.md).

## MCP tools

The full list of all 48 MCP tools, and the four prompts, is in [docs/tools.md](https://github.com/jmiaie/locus/blob/main/docs/tools.md). By default the server runs the `core` profile (the retrieval subset); start it with `--profile full` for every tool. See [tool profiles](https://github.com/jmiaie/locus/blob/main/docs/tools.md#tool-profiles). Every tool carries a display `title` and MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), so clients can auto-approve read-only tools. [`glama.json`](glama.json) names the maintainer for the Glama listing.

A no-dependency walkthrough in a checkout of this repo: `pip install -e .` then `python examples/mcp_sales_demo.py` (`--keep` leaves the temp store).

## CLI

```
locus [--store PATH] COMMAND [args]
```

The commands you will use most are `index`, `retrieve`, `explain`, `status`, `watch`, `mcp`, `serve` and `doctor`. `locus --version` prints the installed version, and `locus --help` lists every command. The main commands and their flags are in [docs/cli.md](https://github.com/jmiaie/locus/blob/main/docs/cli.md).

## Locus and OMPA

Locus is the **explainable retrieval** layer. Pair it with OMPA when the agent also needs a vault it writes. [When to use Locus vs OMPA](https://github.com/jmiaie/locus/blob/main/docs/locus-vs-ompa.md).

| Layer | Project | Role |
|---|---|---|
| Explainable retrieval | **Locus** ([`locus-rag`](https://pypi.org/project/locus-rag/)) | Search your documents, and see why. BM25 + temporal KG, zero GPU, MCP-native |
| Vault memory | **[OMPA](https://github.com/jmiaie/ompa)** ([PyPI](https://pypi.org/project/ompa/)) | Vault · palace · temporal KG · agent lifecycle hooks |

If you already use OMPA, `locus ingest-ompa ~/path/to/ompa-vault --store .locus` imports the vault's markdown and knowledge-graph triples. Details: [OMPA bridge](https://github.com/jmiaie/locus/blob/main/docs/features.md#ompa-bridge).

## Use cases

- **Agent search over your own files.** Index a notes vault, a docs folder or a codebase and give Claude Code, Cursor
  or Claude Desktop a `locus_retrieve` tool that explains its answers.
- **Regulated and audited work.** `explain()` shows the matched terms and KG facts behind each result, and retrieval
  is deterministic, so a reviewer can reproduce it.
- **Point-in-time questions.** `as_of="2024-01-01"` returns only facts valid on that date: spec revisions, change
  orders, leases, org charts. See the synthetic [construction demo](https://github.com/jmiaie/locus/tree/main/examples/construction).
- **On-prem and air-gapped.** No model downloads on the default path; a container image and an offline bundle are
  described in [docs/deployment.md](https://github.com/jmiaie/locus/blob/main/docs/deployment.md).
- **Bigger corpora.** About 93 ms p50 per query at 100k documents on one node, or a built-in
  [multi-node cluster](https://github.com/jmiaie/locus/blob/main/docs/features.md#multi-node-cluster).

## Roadmap

From [`docs/ROADMAP.md`](https://github.com/jmiaie/locus/blob/main/docs/ROADMAP.md); dates are not commitments.

- **Next:** idempotent re-ingest of OMPA vaults; KG invalidation that follows OMPA; vault-relative provenance; a
  one-page OMPA + Locus bundle quick start.
- **Later:** RRF weights tuned on public dev splits; an optional reduced `--profile bundle` tool set; reading OMPA's
  KG in place; HTTP hardening for remote use.
- **Measured headroom:** questions that need several sessions at once (R_all@5 0.74 to 0.77 on multi-session and
  temporal questions) are the largest remaining gap on LongMemEval-S.
- **Not planned:** a runtime vector database inside Locus. Dense scoring stays an opt-in extra.

## Contributing

See [CONTRIBUTING.md](https://github.com/jmiaie/locus/blob/main/CONTRIBUTING.md). All contributions welcome: bug reports, feature requests, PRs.

```bash
git clone https://github.com/jmiaie/locus
cd locus
pip install -e ".[dev]"
pytest tests/ -v
```

## License

MIT. See [LICENSE](https://github.com/jmiaie/locus/blob/main/LICENSE).

## Acknowledgements

Locus is architecturally descended from [OMPA](https://github.com/jmiaie/ompa) (Obsidian-MemPalace-Agnostic). OMPA's three-layer vault → palace → KG design builds on [MemPalace](https://github.com/MemPalace/mempalace) and [obsidian-mind](https://github.com/breferrari/obsidian-mind), which OMPA's README credits. The tiered bulletin board, temporal KG schema, and session lifecycle patterns are direct adaptations. The OMPA bridge enables seamless import of existing OMPA vaults.
