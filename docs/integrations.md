# Framework integrations

Locus ships thin adapters for three agent frameworks. Each is an optional extra, so `pip install locus-rag` still installs no dependencies, and importing `locus` never imports a framework.

| Framework | Install | Import |
|:---|:---|:---|
| LangChain | `pip install "locus-rag[langchain]"` | `from locus.integrations.langchain import LocusRetriever` |
| LlamaIndex | `pip install "locus-rag[llamaindex]"` | `from locus.integrations.llamaindex import LocusRetriever` |
| OpenAI Agents SDK | `pip install "locus-rag[openai-agents]"` | `from locus.integrations.openai_agents import locus_search_tool, locus_explain_tool` |

If the framework is missing, importing the adapter raises an `ImportError` that names the extra to install.

All three adapters:

- take an existing `LocusEngine` (`engine=`) or open one from a `store_path=`. They never index; run `engine.index(...)` or `locus index` first.
- return the same fields for every hit: `doc_path`, `chunk_id`, `score`, `provenance` (the `via=` tag, for example `bm25` or `bm25+kg`), `entities` and, with `explain=True` (the default), `explanation`, the plain-English narrative from `LocusEngine.explain`. The explanations for one query are computed in one `explain_many` batch. Pass `explain=False` to skip them.
- accept `limit` and `retrieve_kwargs`, a dict passed to `LocusEngine.retrieve` (for example `{"filters": {"tags": ["auth"]}}` or `{"mode": "bm25"}`).

The examples below use the three notes from the [README quick start](../README.md#quick-start). Runnable versions that need no API key are in [`examples/integrations/`](../examples/integrations/).

## LangChain

`LocusRetriever` is a `langchain_core.retrievers.BaseRetriever`, so it works anywhere a retriever does, including `invoke`, `ainvoke`, `batch` and retrieval chains.

```python
from locus import LocusEngine
from locus.integrations.langchain import LocusRetriever

engine = LocusEngine(store_path=".locus")
retriever = LocusRetriever(engine=engine, limit=3)

docs = retriever.invoke("how are JWT tokens validated?")
docs[0].page_content          # 'Auth\n\nJWT tokens are validated on every request by the gateway.'
docs[0].metadata["doc_path"]  # 'auth.md'
docs[0].metadata["provenance"]  # 'bm25'
docs[0].metadata["explanation"]
# "Chunk from 'auth.md' (section: 'Auth'). Retrieved because: BM25: terms [jwt, token, valid] appear in this chunk."
```

`LocusRetriever(store_path=".locus")` opens the store for you.

## LlamaIndex

`LocusRetriever` is a `llama_index.core.retrievers.BaseRetriever` returning `NodeWithScore` objects. Each `TextNode` uses the chunk id as its `id_` and carries the same metadata. Only `doc_path` and `provenance` are shown to the LLM and the embedder; `chunk_id`, `score`, `entities` and `explanation` stay in the metadata and out of the prompt.

```python
from locus import LocusEngine
from locus.integrations.llamaindex import LocusRetriever

engine = LocusEngine(store_path=".locus")
retriever = LocusRetriever(engine=engine, limit=3)

nodes = retriever.retrieve("how are JWT tokens validated?")
nodes[0].node.metadata["doc_path"]  # 'auth.md'
nodes[0].score                      # the Locus score

# With an LLM of your choice:
# from llama_index.core.query_engine import RetrieverQueryEngine
# query_engine = RetrieverQueryEngine.from_args(retriever, llm=my_llm)
```

## OpenAI Agents SDK

`locus_search_tool(engine)` returns a `FunctionTool` named `locus_search`. The model passes one argument, `query`; `limit`, `explain` and `retrieve_kwargs` are fixed when you build the tool. The tool returns a JSON list of passages with `content` and the fields above. `locus_explain_tool(engine)` adds `locus_explain(chunk_id, query)`, which returns the full `LocusEngine.explain` result (matched terms, entities, knowledge-graph context and the narrative).

```python
from agents import Agent, Runner
from locus import LocusEngine
from locus.integrations.openai_agents import locus_explain_tool, locus_search_tool

engine = LocusEngine(store_path=".locus")
agent = Agent(
    name="docs",
    instructions="Answer from the docs. Cite doc_path for every claim.",
    tools=[locus_search_tool(engine, limit=5), locus_explain_tool(engine)],
)
# Runner.run_sync(agent, "How are JWT tokens validated?")  # needs a model and an API key
```

Use `name=` to rename a tool, for example when one agent searches two stores.

## Versions tested

The adapter tests in `tests/test_integrations.py` pass with:

| | Newest tested | Oldest tested |
|:---|:---|:---|
| Python | 3.13 | 3.11 |
| `langchain-core` | 1.9.4 | 0.3.0 |
| `llama-index-core` | 0.14.26 | 0.11.0 |
| `openai-agents` | 0.27.0 | 0.2.0 |

The CI job installs only the base package, so these tests skip there; run them locally with the extras installed.
