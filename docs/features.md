# Feature reference

Every feature, with its options and measured effect, plus the cluster, the OMPA bridge, health diagnostics and knowledge-graph export. Moved here from the README. Back to the [README](../README.md).

## Features

### Retrieval
- **BM25 on SQLite FTS5** - inverted index, so query cost tracks the matching postings, not the corpus size (100k docs: ~93 ms p50 vs ~19 s before); pure-Python fallback when FTS5 is not compiled in
- **Optional hybrid re-rank** - KG, link walk, structural, recency and link popularity over the BM25 candidates, fused via weighted RRF (`mode="hybrid"`)
- **Incremental indexing** - changed files replace their chunks, postings and auto-extracted KG triples in place; `forget` removes them; `add_fact` facts are never touched
- **Deterministic, read-only retrieval** - ties broken by index order; nothing is written unless `track=True`
- **Section-aware chunking**
  - Splits at `#` heading boundaries; long sections fall back to word windows (400 words, 50 overlap).
  - Opt-in options (stored with the index):
    - `chunk_words` / `overlap_words` set the window size and overlap.
    - `heading_context` prefixes every window with its heading path (`Spec > 3.1 > Slabs`).
    - `boundaries="lines"` ends windows at line or paragraph breaks.
  - See [Chunking, parent-child and RM3](#chunking-parent-child-retrieval-and-rm3-opt-in).
- **Parent-child retrieval** (`retrieve(..., parent="section"|"doc")`) - matches small chunks, then returns the enclosing section or document. Each result's `spans` cite the matched passages by character offset. Opt-in.
- **RM3 query expansion** (`retrieve(..., expansion="rm3")`) - LLM-free pseudo-relevance feedback. Opt-in.
  - NFCorpus: +0.014 nDCG@10 (significant).
  - Neutral elsewhere.
  - About 5-10× BM25 latency.
- **Cross-encoder reranking** (optional `locus-rag[rerank]` extra) - reranks the BM25 top-k with a local MiniLM cross-encoder. NFCorpus +0.018 (significant); about 400 ms/query on CPU. Opt-in.
- **Symlink-safe indexing** - directory indexing skips symlinks by default, so it never reads outside the indexed tree. Opt in with `follow_symlinks="inside"` or `True` (equivalently `--follow-symlinks inside|all`, or `LOCUS_FOLLOW_SYMLINKS`).
- **Temporal retrieval** - `as_of="2024-01-01"` returns only facts valid on that date
- **Query intent routing** (hybrid) - auto-classifies `kg_first` / `bm25_first` / `balanced` and shifts re-rank weights
- **Checksum dedup** - unchanged files never re-indexed; safe to run `index` on every startup
- **Metadata filters** - restrict results by path glob, frontmatter `type`, tags (all/any), `date` range,
  point-in-time `as_of` (honours `supersedes`) and any frontmatter field (`eq ne in nin gt gte lt lte contains exists`).
  Available in the API (`retrieve(..., filters={...})`), the CLI (`--path --type --tag --date-from --in-force --meta`)
  and the `locus_retrieve` MCP tool (`filters`). Filters never change scores, and the candidate pool deepens until `limit`
  matches are found. See [Metadata filters](#metadata-filters).
- **Optional LLM query rewriting** - `rewrite`, `multi` (RRF merge) and HyDE through any OpenAI-compatible
  endpoint (`locus.llm`, `locus retrieve --llm multi`). Off by default and never imported by the core.
  With `gpt-4o-mini`, HyDE reaches NFCorpus nDCG@10 0.359 (+0.030, significant); none of the three is significant on SciFact.
  Costs about 0.8-2 s and $0.02-0.08 per 1,000 queries. See [LLM query transformations](#llm-query-transformations-optional).
- **Opt-in structure retrieval** - contextual BM25 (a title / heading-path / date line indexed with each chunk), heading-tree constrained BM25, and a bounded retrieve-then-read loop (`locus_retrieve_read`). All off unless you ask. They do not change the default LongMemEval numbers in [Benchmarks](benchmarks.md). Measured on the bundled harness, a look-alike-section set, a small identifier hop, and BRIGHT pony: [Structure-aware retrieval](structure-retrieval.md).

### Knowledge Graph
- **Prose triple extraction** - 14 relation patterns (`leads`, `works_at`, `is_a`, `part_of`, `replaced`, `depends_on`...) auto-run during indexing - no annotation required
- **Entity resolution** - alias table maps name variants to canonical entities transparently
- **Contradiction detection** - surfaces same-predicate triples with different objects and overlapping validity windows
- **BFS traversal** - `kg.traverse("Alice", max_depth=2)` returns the full entity subgraph
- **Pattern matching** - `kg.match("*", "works_at", "Acme")` finds everyone at Acme; `*` is a wildcard
- **KG viewer** - `locus kg-view` draws the graph as one offline page; see [See the graph](#see-the-graph)
- **KG export** - GraphML (Gephi/Cytoscape), JSONL (scripting), DOT (Graphviz)

### Explainability
```python
engine.explain(chunk_id, query="authentication")
# {
#   "bm25_matched_terms": ["jwt", "authentication"],
#   "kg_matched_entities": ["Alice"],
#   "structural_matches": ["date 2025-02-10 in range Q1 2025"],
#   "kg_context": [{"entity": "Alice", "fact_count": 3, "sample_fact": "Alice --leads--> Auth team"}],
#   "narrative": "Chunk from 'auth.md'. Retrieved because: BM25: terms [jwt,
#                 authentication]; KG: Alice links to document..."
# }
```
This is structurally impossible with vector search. No cosine score has a "why."

### MCP Integration
- **48 tools** spanning retrieval, KG operations, reasoning, bulletin management, cluster, evaluation, export, snapshots, annotations and relevance feedback. The default `core` profile serves the retrieval subset; `--profile full` or `LOCUS_MCP_PROFILE=full` serves them all ([tool profiles](tools.md#tool-profiles))
- **Tool annotations**: every tool carries `readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`, so clients can auto-approve read-only tools
- **Read-only mode** - `--read-only` or `LOCUS_MCP_READ_ONLY=1` serves only the tools that change nothing and opens the store read-only ([read-only mode](tools.md#read-only-mode))
- **Citations** - every hit carries its source path, line range and the SHA-256 of the file as indexed ([citations](tools.md#citations))
- **MCP Resources** - all indexed documents browsable as `locus://doc/{path}`
- **4 MCP Prompts** - live-context templates pre-filled with retrieved knowledge before sending to the model
- **HTTP transport** - `locus serve` binds `127.0.0.1` by default; any other host requires `--token <secret>`. No CORS headers unless you pass `--cors-origin <origin>`

### Memory Management
- **Tiered bulletin board** (Tier 0 Pinned / Tier 1 Hot / Tier 2 Archive) with hit-boost + age-decay scoring
- **Persistent hot tier** - `bulletin.sqlite3` survives process restarts
- **Soft token budget** - WARNING / TREND / CRITICAL alerts; never blocks retrieval
- **File watcher** - `locus watch ./docs` auto-reindexes changes; deletions detected

### Operations
- **Health diagnostics** - `locus doctor` checks corpus, KG, bulletin, store size, version
- **Multi-node cluster** - cross-corpus RRF fusion with node-prefixed provenance (`jarv:bm25`)
- **OMPA bridge** - imports OMPA vaults (markdown + KG triples; OMPA's `source_file` maps to Locus `source`)
- **Evaluation** - `locus benchmark qa.json` measures Recall@K and MRR

### Metadata filters

```python
engine.retrieve("slab concrete strength", filters={
    "path": ["specs/*", "rfis/*"],          # glob(s) on the document path (any)
    "exclude_path": "*/archive/*",
    "type": "spec",                          # frontmatter `type` (any of; case-insensitive)
    "tags": ["concrete"], "tags_any": ["mri", "vibration"],
    "date_from": "2026-01-01", "date_to": "2026-06-30",   # frontmatter `date`, inclusive
    "as_of": "2026-02-15",                   # in force on that date: effective/date <= it, not superseded
    "meta": {"status": "Closed", "revision": {"gte": 1}, "spec_section": {"in": ["03 30 00"]}},
})
```

```bash
locus retrieve "slab concrete" --type spec --in-force 2026-02-15 --meta "spec_section=03 30 00"
locus retrieve "roof" --filters '{"path": "change-orders/*", "meta": {"status": {"ne": "Void"}}}'
```

How filters behave:
- They act on the source document's path and frontmatter.
- Tags may be `a, b`, `[a, b]` or `#a #b`. They are split on commas and whitespace.
- Dates compare as ISO strings.
- A document that is missing a field the filter needs does not match.

Invalid keys, operators or dates raise `ValueError`. MCP returns that as an `error`.

### Chunking, parent-child retrieval and RM3 (opt-in)

```python
engine = LocusEngine(".locus", chunking={"chunk_words": 200, "overlap_words": 0,
                                         "heading_context": True, "boundaries": "lines"})
engine.index("docs/")            # chunking is stored with the index; changing it re-chunks on the next index()
hits = engine.retrieve("slab strength", parent="section")   # enclosing sections, best chunk's score
hits[0].spans   # [{"chunk_id": ..., "start": 120, "end": 410, "score": 8.1}, ...] offsets into hits[0].content
engine.retrieve("statin muscle pain", expansion="rm3", rm3={"fb_docs": 10, "fb_terms": 20, "orig_weight": 0.9})
```

```bash
locus index docs/ --chunk-words 200 --overlap-words 0 --heading-context --boundaries lines
locus retrieve "slab strength" --parent section --expand rm3 --raw
```

All three are measured against the current default in [docs/COMPARISON.md](COMPARISON.md#rag-feature-pack-2026-10-23).
Settings were tuned on dev splits only. None was significantly better without a large latency cost, so all three stay opt-in:

- **Chunking options:** no significant change on the BEIR test splits. On LongMemEval R@5 they are slightly worse (not significant).
- **Parent-child retrieval:** worth using for *what it returns*: a full section with cited spans instead of a fragment. With 100-word children it is significantly worse on LongMemEval R@5 (−0.017).
- **RM3:** significantly better on NFCorpus (+0.0136 nDCG@10) and neutral on SciFact, LongMemEval and the construction demo. It costs 5-10× BM25 latency, roughly 10-20 ms instead of 2-3 ms.

### Cross-encoder reranking (optional extra)

```bash
pip install "locus-rag[rerank]" # sentence-transformers + PyTorch; the Locus core stays dependency-free
locus retrieve "statin muscle pain" --rerank --rerank-depth 20
```
```python
from locus.rerank import CrossEncoderReranker
engine = LocusEngine(".locus", reranker=CrossEncoderReranker(depth=20))   # cross-encoder/ms-marco-MiniLM-L-6-v2, CPU
engine.retrieve("statin muscle pain")                 # BM25 top-20 reranked
engine.retrieve("statin muscle pain", rerank=False)   # plain BM25
```

**Measured result** (depth 20 tuned on dev; CPU with 2 threads):
- **Quality:** NFCorpus +0.0179 nDCG@10 (significant). SciFact, LongMemEval R@5 and the construction demo are not significantly changed.
- **Cost:** about **400 ms per query instead of 2-3 ms**, and about 750 MB RSS.

It is opt-in. Use it where a few hundred milliseconds is acceptable, or on a GPU.

The model is downloaded from the Hugging Face Hub on first use; after that, set `HF_HUB_OFFLINE=1`. Hub telemetry is disabled by default.

### Dense re-rank and date-aware ranking (optional, off by default)

```bash
pip install "locus-rag[dense]"   # sentence-transformers + PyTorch; only needed for DenseReranker
```
```python
from locus.dense import DenseReranker
engine = LocusEngine(".locus", reranker=DenseReranker())          # all-MiniLM-L6-v2, CPU, fused with BM25 by RRF
engine.retrieve("can you suggest a hotel for my trip?")             # BM25 + dense
engine.retrieve("can you suggest a hotel for my trip?", rerank=False)  # plain BM25

# Date-aware ranking (stdlib only): documents whose frontmatter `date` falls in the window a query refers to
# ("3 weeks ago", "last Tuesday", "yesterday", "last weekend", "last week", "last month") are boosted.
engine.retrieve("what did I buy two weeks ago?", temporal=True, reference_date="2023-05-30")
LocusEngine(".locus", temporal=True)                                # or make it the engine default
```

- **Dense re-rank:** each candidate document from the BM25 pool (300 chunks) is scored by the best cosine between the query and ~200-word windows of the document. That ranking is fused with the BM25 document ranking by RRF (k=60). Window embeddings are cached per document.
- **`DenseReranker(route="advice")`** fuses only for advice/recommendation-style queries (recommend, suggest, tips, ideas, advice). **This option was tuned post hoc on LongMemEval**: the rule was written after seeing per-type results there. It is not validated on other data and is not a default.
- **Date-aware ranking** recognises point-in-time references only. Duration ranges ("past few months", "last 3 months") are ignored, and so is any window wider than 45 days. Undated documents are never boosted, queries without a time reference are unaffected, and there is no general recency boost.

**Measured on LongMemEval-S** (470 questions, session-level, paired bootstrap B=10,000; harness, rows and the earlier prototype numbers are in [`benchmarks/published/2026-11-12-ranking/`](../benchmarks/published/2026-11-12-ranking/)):

| Setting | MRR@10 | ΔMRR vs BM25 [95% CI] | Notable |
|---|---|---|---|
| BM25 (default) | 0.911 | - | |
| `temporal=True` | 0.912 | +0.001 [−0.008, +0.010], not significant | temporal-reasoning +0.018 (not significant) |
| `DenseReranker()` | 0.934 | **+0.024 [+0.008, +0.040], significant** | preference questions 0.572 → 0.793; R_all@5 +0.028 (significant) |
| `DenseReranker()` + `temporal=True` | 0.937 | **+0.027 [+0.009, +0.045], significant** | temporal-reasoning 0.872 → 0.926 (significant) |
| `DenseReranker(route="advice")` (post hoc) | 0.924 | **+0.013 [+0.006, +0.022], significant** | 12 questions better, 0 worse |

The first dense query on a new ~48-session corpus embeds every candidate document: about 12 s on 2 CPU threads. Later queries hit the embedding cache and take about 20-60 ms. Results are from one dataset. See the benchmark README for caveats and how they compare with the prototype.

**Without PyTorch:** `pip install "locus-rag[dense-lite]"` and use `LiteDenseReranker` (`from locus.dense_lite import LiteDenseReranker`) in place of `DenseReranker`. It runs the same `all-MiniLM-L6-v2` model on ONNX Runtime through fastembed. On LongMemEval-S its top-10 lists matched `DenseReranker()` on 470 of 470 questions, so the numbers in the table above apply unchanged. It installs 29 packages and 188 MB instead of 67 packages and 5,586 MB, with an 87 MB model download, and is not faster on a new corpus (about 7 s on 4 threads). Measured 2026-12-11; report, rows and commands in [`benchmarks/published/2026-12-11-dense-lite/`](../benchmarks/published/2026-12-11-dense-lite/).

### LLM query transformations (optional)

```python
from locus.llm import OpenAICompatibleClient, llm_retrieve
client = OpenAICompatibleClient.from_env()   # OPENROUTER_API_KEY, or OPENAI_API_KEY (+ OPENAI_BASE_URL)
hits = llm_retrieve(engine, "why is the L2 slab thicker?", strategy="multi", client=client, limit=5)
client.usage   # {'calls': 1, 'prompt_tokens': ..., 'completion_tokens': ...}
```

| Strategy | What it sends |
|---|---|
| `rewrite` | One keyword-style rewrite of the query |
| `multi` | 3 alternative queries |
| `hyde` | A short hypothetical answer passage, used as the query |

The original query is always retrieved too, and the lists are merged with RRF (k=60), so a bad rewrite cannot drop the original hits.

**Configuration and safeguards:**
- Calls use temperature 0 and are memoised per client.
- `LOCUS_LLM_MODEL` picks the model.
- `LOCUS_LLM_MAX_TOKENS_TOTAL` caps the total tokens per client.
- Works with any OpenAI-compatible server, including local ones (vLLM, llama.cpp, Ollama).
- The core never imports `locus.llm` and makes no network calls.

**Measured 2026-10-23** with `openai/gpt-4o-mini` via OpenRouter, temperature 0, all BEIR test queries
(SciFact n=300, NFCorpus n=323), paired bootstrap B=10,000. Full table and the exact LLM outputs (so the run
reproduces without an API key) are in [`benchmarks/published/2026-10-23-llm/`](../benchmarks/published/2026-10-23-llm/README.md).

| Strategy | SciFact nDCG@10 (Δ) | NFCorpus nDCG@10 (Δ) | Added p50 latency | $ / 1k queries |
|---|---|---|---|---|
| default (no LLM) | 0.681 | 0.329 | - | 0 |
| `rewrite` | 0.689 (+0.008, ns) | 0.347 (**+0.018, sig.**) | ~0.85 s | $0.015-0.019 |
| `multi` (3) | 0.684 (+0.003, ns) | 0.350 (**+0.021, sig.**) | ~1.1-1.4 s | $0.032-0.048 |
| `hyde` | 0.689 (+0.008, ns) | **0.359 (+0.030, sig.)** | ~1.9-2.1 s | $0.072-0.076 |

The transforms help on short, vocabulary-mismatched queries (NFCorpus) and are neutral on long, precise claims
(SciFact). LongMemEval results for the transforms are not measured yet. Numbers depend on the model; re-measure
with yours.

## Multi-node Cluster

Locus has first-class support for running multiple named nodes - each indexing a different knowledge domain - with cross-node retrieval fused via RRF.

```python
from locus import LocusCluster

cluster = LocusCluster("cluster.json")
cluster.add_node("docs",    "/vaults/docs/.locus")
cluster.add_node("code",    "/vaults/code/.locus")
cluster.add_node("logs",    "/vaults/logs/.locus")

# Query all three simultaneously
chunks = cluster.retrieve("auth system deployment", limit=5)
for c in chunks:
    print(f"{c.provenance}  {c.doc_path}")
    # docs:bm25     auth/jwt.md
    # code:kg       src/auth/middleware.py.md
    # logs:recency  incidents/2025-02-auth-outage.md
```

Each result is tagged `node_name:signal` so you always know which knowledge base contributed which chunk. The registry persists across restarts - add a node once, always available.

## OMPA Bridge

If you already use [OMPA](https://github.com/jmiaie/ompa) as your agent memory layer, Locus can import your vault directly. OMPA's `triples` table (`source_file` column) is mapped onto the Locus KG (`source`). If the table is missing required columns the import raises `OMPASchemaError` rather than silently importing nothing.

```bash
locus ingest-ompa ~/path/to/ompa-vault --store .locus
```

```python
from locus.bridge.ompa import OMPABridge
bridge = OMPABridge(engine, vault_path="~/ompa-vault")
result = bridge.ingest()
# {"vault": "...", "chunks_indexed": ..., "triples_imported": ..., "kg_source": ".../.palace/knowledge_graph.sqlite3"}
```

Markdown files are indexed via the normal pipeline. KG triples from `.palace/knowledge_graph.sqlite3` are copied row by row after a schema check. Safe to re-run - checksum dedup prevents duplicate indexing.

## Health Diagnostics

```bash
locus doctor
```

```
Locus Doctor
============================================
[PASS]  corpus               47 docs | 203 chunks | avg 4.3 chunks/doc
[PASS]  knowledge_graph      1847 triples | 312 entities | 2 contradictions
[WARN]  bulletin             Tier 0 (pinned) is full - oldest entries will be demoted
[PASS]  entity_resolver      14 aliases registered
[PASS]  store_size           3.21 MB at .locus
[PASS]  version              Locus v1.7.1

Result: 5 pass  1 warn  0 fail
```

## See the graph

```bash
locus kg-view                     # the whole graph
locus kg-view Leo Brandt          # start at one entity
locus kg-view --out ../graph.html # write it somewhere else
locus kg-view --notes ~/Notes     # the folder you indexed, for links to Obsidian
```

The command writes one HTML page, `.locus/kg-view.html`, and opens it in your browser. `--no-open` skips that, and so do SSH sessions and computers without a desktop. The address is printed either way.

![The graph page: entities as dots, labelled arrows for facts, and the chosen entity's facts beside them](https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/kg-view.png)

- **Pick an entity** in the picture or in the list to see its facts, their dates and the notes they came from. Then *1 step around* and *2 steps around* draw only its surroundings.
- **Facts true on** chooses the day. Solid lines are true on that day. Tick *Also show ended and future facts* to add ended ones (dashed) and ones that have not started (dotted). Without dated facts these controls are hidden.
- **Move around** by dragging, and zoom with the wheel, a pinch or the buttons. With more than about 30 entities in one picture, only a part of the names shows at first, the best connected ones, so that they stay readable. Zooming in brings the others, and then the words on the lines. Point at a dot to read its name at any time, or press it: the chosen entity always shows its name. With the keyboard, focus the picture and use the arrow keys, `+`, `-` and `0`. The list beside it gives the facts of any entity as text.
- **Large graphs**, with more than 150 entities to show, open as a map. See below.

The page is a copy of the graph from when you ran the command: run it again for newer facts. It works offline and contacts nothing. Only a link to Obsidian leads out of it, to the app on your computer, when you press it. It does hold facts from your notes, so share it with the same care. `locus forget` and `locus sync` delete the page in the store, because it may show facts they remove. A page saved elsewhere with `--out` is yours to delete. Keep it out of your notes folder, because Locus indexes HTML files too.

If your browser cannot open the file (browsers installed as a Linux snap cannot read hidden folders such as `.locus`), use `--out` with a normal folder.

### Map of a large graph

![The map: forty circles, one for each galaxy, with lines between them](https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/kg-map.png)

The map shows the whole graph as groups of entities that belong together. Each circle is a group, sized by how many entities it holds. Each speck in it is an entity, and in a large circle the specks are a sample. Each line stands for the facts between two groups.

- **Go in** by pressing a circle, or its name in the list. Inside are its own groups, and at the bottom a picture of single entities, as on a small graph. A dot between the circles is an entity that links most of them.
- **Go back up** with the path at the top left, the *Up to* button, `Escape` or the browser's Back button. The group you just left gets a ring.
- **Search** tells which group each entity is in. Picking one goes to its place on the map.
- **Linked to**, in the list, says where the facts that leave a group lead.
- **The day** changes the sizes and the lines, and nothing moves. A group with no fact on that day is left out, and the page says how many are.
- **Relations** decide the groups. Press a [layer](#layers), or switch one relation off or on, and the map is made again. Switch off a relation that gives nearly everything one of a few values, such as `status` or `type`: it pulls the map towards those values.
- **Show** switches between the map, *single entities* (150 at first, up to 600) and the surroundings of one entity.

**How it is grouped.** By the links alone: entities with more links among themselves than chance would give form a group. The page tries fine and coarse groupings and keeps the one that changes least from one to the next. A relation that gives each entity one place, shared with a moderate number of others, counts twice: `orbits` and `member_of` do, a tag on half of your notes does not. Names and dates play no part, and folders only in the [folder layer](#folders-as-circles). The same facts always give the same map.

**Where it can differ from what you expect:**

- A group is named after the entity that links most of it, which may not be the name you would give it. A name such as *Galaxy 1 + Galaxy 6* means that two entities hold it together, and often that two groups came out as one.
- With only a few large groups, the map can also open one level lower, with the systems of all galaxies side by side.
- Something linked as strongly to two groups lands in one of them.
- A graph whose links are spread evenly is still cut into groups, and these mean little.
- When there are no groups, such as one entity with a thousand others around it, the page opens with single entities.

**How large.** A made-up universe of 40 galaxies with 102,040 entities and 200,315 facts gives a page of 7.6 MB. It opens in 1 to 2 seconds in desktop Chrome, and in 4 to 5 seconds with the processor slowed down six times, as a stand-in for a phone. Going into a group takes less than a tenth of a second on the desktop. A tangled graph of that size needs about 2.5 seconds more, and one with a million facts can hold the page still for 20 seconds while it opens. Changing to a layer for the first time takes as long as its map needs: half a second to 3 seconds on a desktop with 102,040 entities and 402,245 facts, and up to 12 with the processor slowed down six times. Going back to one of the last six is quicker. The flight shows a sample of about 5,000 entities.

### Layers

![The same made-up universe under two layers. On the left, twelve galaxies in one color each. On the right, five trading ports, each holding the colors of several galaxies](https://raw.githubusercontent.com/jmiaie/locus/main/docs/assets/kg-layers.png)

A layer is a set of relations. Press one above the picture, and the map is made from those relations alone: entities grouped by what they are part of, by who works with whom, or by what depends on what. Entities without such a fact are left out, and a layer that fits one picture opens as single entities. The stars glide to their new circles, and each keeps the color of the circle it was in, so a circle of one color stayed together and a circle of many colors did not.

- **Suggested layers** come from the names of your relations: *People* for `leads` and `member_of`, *Dependencies* for `depends_on` and `uses`, *Part of*, *Links*, *Tags* and a few more. The words are English. A relation that none of them fits is a layer of its own. With more than seven, the smallest share one called *Other*.
- **Two layers of the same relations share one button,** which gives both names: *Default (Links)* when your default view holds nothing but links. A second button would show the same map.
- **Combine layers** under *Relations*, where the same sets have a tick box each. Any mix works, and the map follows.
- **Make your own** there too: tick what belongs in it, type a name and press *Save as layer*. Your browser keeps it for the next page of this graph. It keeps the name of the graph, of the layer and of its relations, and no fact. Two graphs with one name share their layers. Some browsers do not let a page opened from a file save anything: the layer then lasts until you close the page, and the page says so. To remove a layer, press it, then *Remove layer* under *Relations*.
- **The colors** show the layer you came from, after a switch. *Color these circles instead* gives each circle its own color again. Gray means that the entity was in none of the circles shown before. There are six colors, so with more circles than that they repeat. The list beside the picture gives the same as names and shares, and inside a group it names every old group, in the order of the slices: clockwise from the top, the largest first.
- **Back** in the browser returns to the layer before.

The map follows your device's setting for less motion: the circles then change without the flight. A graph that fits one picture has no layers, and neither has one with a single relation.

#### Folders as circles

A layer that only says which folder a note is in (`in_folder`, `in_subfolder` and the like) is not worked out from links. Each folder is a circle with its notes in it.

- **Go in** to see the folders inside, or the names of the notes, in rows. With notes beside inner folders, those notes have a circle too: *work itself*.
- **With one folder around everything,** the map starts with the folders inside it. If there are none, it is a single circle, and the page says so.
- **The day** counts here: each note is in the folder it was in on that day.
- **A line between two folders** stands for a note that is in both. Notes are known by name, so two files called `README.md` are one entity. It is drawn in one of its folders, and its list of facts gives the others.
- **Tick another relation** as well, and the map is made from links again, with the folders as part of them.

### Open a note in Obsidian

When a note lies in an Obsidian vault and is the source of a fact, its name in the list of facts has a link, *Open in Obsidian*, and so has the entity that is the note itself. The page looks for the vault's `.obsidian` folder when it is made, and adds a link only for a Markdown note that was there. Locus finds the folder you indexed by itself when the store is in it. Otherwise name it: `locus kg-view --notes ~/Notes`. It compares a sample of the notes with what was indexed, and refuses a folder where most of them differ. Without Obsidian on the computer, pressing the link does nothing or brings up a message from your browser. Obsidian finds a vault by its name: with two vaults of one name, it may open the other. The page holds the name of the vault and the path of the note inside it, and not where the vault is.

## KG Export & Visualization

```bash
locus export-kg knowledge.graphml   # Gephi / Cytoscape / yEd
locus export-kg knowledge.dot       # Graphviz → PNG/PDF
locus export-kg knowledge.jsonl     # scripting / grep
```

```bash
# Render a quick PNG with Graphviz
dot -Tpng knowledge.dot -o knowledge.png
```
