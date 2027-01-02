# Local models

Locus is a stdio MCP server, so a local model can use it through a front end that starts stdio MCP servers. This page says what was tested, what was written from vendor documentation and not tested, and how small models did with the 8 core tools. Current MCP setup examples use `uvx locus-rag@latest mcp ...` ([install.md](install.md)); the configs below are the ones that were run or copied on 2026-12-11.

Measured 2026-12-11 with `locus-rag` 1.4.0 from PyPI. The test script, every transcript and the full method are in [`benchmarks/published/2026-12-11-local-models/`](https://github.com/jmiaie/locus/blob/main/benchmarks/published/2026-12-11-local-models/README.md).

## Short version

- **On 1.4.0, start the server from the folder that holds your `.locus` store, with `--store .locus`.** On 1.4.0 the tool list advertises `.locus` as a path default. Every model tested here, including the 7B one, sent that path back on most calls, and the `mcpo` bridge always does. With the README's command those calls read an empty store. Release 1.4.1 fixes it. Details in [Known issue](#known-issue-in-140-the-store_path-default).
- **Model size.** With that setup, the one 7B model tried (Qwen2.5 7B) passed 7 of 8 tasks. That is 8 runs with one seed, so treat it as a hint. The two 3B models passed 15 of 24 each. Qwen2.5 1.5B passed 7 of 24 and is too small for these tools.
- **Context.** A first request with the 8 core tools is about 2,200 prompt tokens with Qwen2.5 and about 2,650 with Llama 3.2. Use a context length of 8,192 or more.
- **How you ask matters with small models.** Say "search my notes for ...". Ask for a search and its explanation in two messages. If OMPA is loaded too, name Locus in the request.
- **What was tested.** llama.cpp's `llama-server` on CPU with four models (Qwen2.5 1.5B, 3B and 7B, Llama 3.2 3B, all Q4_K_M) and 8 short notes. Most runs used a test script acting as the MCP client; the `mcp.json` setup below, where `llama-server` loads Locus itself, was run once with Qwen2.5 3B. The `mcpo` bridge was tested without a model. LM Studio, Jan, Open WebUI and Ollama were not run, and no front end was driven by hand.

## Known issue in 1.4.0: the `store_path` default

Every core tool accepts an optional `store_path`, and the tool list advertises `".locus"` as its default. When a call includes `store_path`, the server uses that path instead of the store it was started with. A relative path is resolved against the server's working directory, and a store that does not exist yet is created empty.

Two things put that default into calls:

- **Models copy it.** With the README's command (`uvx locus-rag mcp --store /absolute/path/.locus`, started from some other folder), Qwen2.5 3B sent `store_path` in 18 of 24 runs, Llama 3.2 3B in 20 of 24 and Qwen2.5 1.5B in 11 of 24. Those calls read an empty `./.locus`, and the model reported "0 documents" or "store is empty". Qwen2.5 7B sent it in 6 of its 8 runs.
- **`mcpo` fills it in.** `mcpo` 0.0.22 adds schema defaults to every call. With the README's command, a search returned `"store is empty, call locus_index first"`.

Your real store is not changed by this. The side effect is an empty `.locus` folder wherever the front end started the server, which is safe to delete. If a model then indexes into it, later searches read that second copy.

**Workaround, tested:** make sure the `.locus` folder in the server's working directory is your real store. Keep the store in a folder as `.locus`, start the server from that folder, and pass `--store .locus`, written exactly as the tool list writes it. The models send the path just as often; it then points at the real store. This is the one place where the README's advice to use an absolute store path does not apply.

To check a setup, ask for the number of indexed documents. An answer of 0 means the server's working directory is not the folder that holds your store.

The workaround does not help when a model invents some other path. `"."` was seen a few times; it makes the server treat the working directory itself as a store, which reads as empty and leaves a few `.sqlite3` files and a `corpus` folder there.

This page describes 1.4.0 as released. **Fixed in 1.4.1:** the core tool list no longer lists `store_path`, no tool advertises `".locus"` as its default, and an empty `store_path` is read as not set. The argument is still accepted, and `--profile full` still lists it. With that tool list and the README's command, Qwen2.5 3B passed 19 of 24 and sent no path argument in any run, against 7 of 24 on 1.4.0, and `mcpo` 0.0.22 started from another folder read the real store. All four models were run again with it later, and none sent `store_path` in any run; see [After the fix](#after-the-fix-141-and-later). So with 1.4.1 and the default `core` profile the workaround is not needed for this issue, though Llama 3.2 3B did a little better with it on 1.4.0. With `--profile full`, `store_path` is still listed (without a default) and was not tested with a model, so keep the workaround there. Keeping it does no harm. If `uvx` already downloaded 1.4.0, run the server once as `uvx locus-rag@latest mcp --store ...`, or pin a release from 1.4.1 on, such as `uvx locus-rag@1.7.1 mcp --store ...`; plain `uvx locus-rag` can keep using the copy it has.

## After the fix (1.4.1 and later)

The same test was run again on `main` after the fix, with the README's command and no folder setup, on 2026-12-11 and 12. The method, every transcript and the test builds are in [`benchmarks/published/2026-12-12-after-the-fix/`](https://github.com/jmiaie/locus/blob/main/benchmarks/published/2026-12-12-after-the-fix/README.md). Passed runs:

| Model | 1.4.0 with the folder workaround | 1.4.1, README command | 1.5.0 (new `locus_status` description) |
|---|---|---|---|
| Qwen2.5 7B | 7/8 | 7/8 | not run |
| Qwen2.5 3B | 15/24 | 19/24 | 18/24 |
| Llama 3.2 3B | 30/48 | 21/48 | 26/48 |
| Qwen2.5 1.5B | 7/24 | 6/24 | 7/24 |

Rows with 48 runs used six seeds, rows with 24 runs three, and the 7B row one. Differences of 2 or 3 passes in 48 runs are about what changing the seed alone moves.

- **Use the default.** Start the server with the README's command; no folder setup is needed. No model sent `store_path` in any of the 160 runs with the fix that loaded Locus.
- **`locus_status` says what it counts after 1.4.1.** Its description in 1.4.0 and 1.4.1 is "Full status: corpus, KG, bulletin, budget, resolver." Once `store_path` was no longer listed, Llama 3.2 3B stopped calling it for "how many documents" (0 of 6 runs). With a description that names documents and chunks, it called it in all 15 runs tried.
- **Llama 3.2 3B still did a little better on 1.4.0 with the folder workaround** (30 of 48 against 26). Test builds that list `store_path` again got 25 to 29 of 48, so none is in a release; the details are in the benchmark folder.
- **A llama.cpp error with Llama 3.2 3B.** On the index task, `llama-server` sometimes rejected the request with "Unexpected empty grammar stack" (HTTP 500) before any tool ran: 2 of 6 runs with the fix, never with the 1.4.0 tool list (120 runs). The cause was not found. If you see it, send the request again.

### Why there is no switch for the old tool list

Decided 2026-12-12 by the maintainer, after the measurements above. The question was whether to keep the 1.4.0 tool list, with `store_path` and its `".locus"` default, for the cases where it did better.

- With the README's command (no folder setup), the fixed tool list did as well as or better than 1.4.0 for every model tried.
- 1.4.0 did better in one case on Locus, and only with the folder workaround: Llama 3.2 3B got 30 of 48 runs that way against 21 of 48 on 1.4.1. (On OMPA the same was true for Qwen2.5 3B, 43 against 38.)
- The plainer `locus_status` description brought Llama 3.2 3B to 26 of 48, most of that gap, without listing the path again.
- A switch that restores the 1.4.0 list got 29 of 48 in a test build, but only with the folder workaround. Turned on without it, the server reads an empty store again, which is the bug 1.4.1 fixed. A gain of about 3 runs in 48 is close to what changing the seed alone moves, so it did not justify a setting that can bring the bug back.

The test builds are kept as diffs in the benchmark folder, so the decision can be checked again with other models.

## Setup

You need [uv](https://docs.astral.sh/uv/) installed, so that `uvx` is on the path. Desktop apps do not always see your shell's path; LM Studio's release notes say `uvx` has to be on the system path. If a server fails to start, try the full path that `which uvx` prints.

Pick a folder to hold the store. The store is a folder named `.locus` inside it; your notes can live anywhere.

```bash
cd /path/to/project
uvx locus-rag --store .locus index /path/to/your/notes
```

That creates `/path/to/project/.locus`. If you already have a store, for example `~/.locus` from the README quick start, use its parent folder and skip this step. Write full paths in config files: a front end does not expand `~` in `cwd` or inside quotes, and Locus 1.4.0 does not expand it in `--store`.

Tested on Linux x86_64 only. macOS should work the same way and was not tested. Windows has no `sh`; see the note under LM Studio.

### llama.cpp `llama-server` (tested)

`llama-server` can load stdio MCP servers itself. Its [README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) marks the option as experimental. Tested with llama.cpp commit `f5e6915`; older builds may not have `--mcp-servers-config`. Save this as `mcp.json`:

```json
{
  "mcpServers": {
    "locus": {
      "command": "uvx",
      "args": ["locus-rag", "mcp", "--store", ".locus"],
      "cwd": "/path/to/project"
    }
  }
}
```

```bash
llama-server -m model.gguf --jinja -c 8192 --mcp-servers-config mcp.json
```

`llama-server` prefixes each tool with the server name, so the tools appear as `locus_locus_retrieve`, `locus_locus_status` and so on. `--jinja` is the option for the model's own tool-call template; it is already on by default in the tested build.

What was tested: with exactly this config and Qwen2.5 3B, `llama-server` listed the 8 tools and 6 of the 8 tasks passed (one seed). The two failures were the model's: it sent `store_path: "."` on one call and a made-up chunk id on another. The test called the same `/tools` and `/v1/chat/completions` endpoints the built-in chat page uses. The chat page was not opened in a browser, so where tools are switched on in that page was not checked.

### LM Studio (from vendor documentation, not tested)

LM Studio has been able to load MCP servers since 0.3.17, local ones included. Its [documentation](https://lmstudio.ai/docs/app/mcp) (read 2026-12-11) says to open the **Program** tab in the right sidebar, choose **Install > Edit mcp.json**, and that the file "follows Cursor's `mcp.json` notation". That page prints only a remote (URL) example, so the block below is Cursor's shape for a local command, not a copy of an LM Studio example:

```json
{
  "mcpServers": {
    "locus": {
      "command": "sh",
      "args": ["-c", "cd '/path/to/project' && exec uvx locus-rag mcp --store .locus"]
    }
  }
}
```

The `cd` sets the working directory, because that documentation shows no `cwd` field. `exec` replaces the shell with the server, so the front end talks to the server directly. Keep the single quotes if the path has spaces. This command form was tested with a plain MCP client on Linux, including a path with a space, not inside LM Studio.

On Windows, which was not tested, the equivalent is `"command": "cmd"` with `"args": ["/c", "cd /d C:\\path\\to\\project && uvx locus-rag mcp --store .locus"]`.

LM Studio's documentation warns that MCP servers can "use excessive amounts of tokens" and "trigger frequent context overflows" with local models. See [Context](#context).

### Jan (from vendor documentation, not tested)

Jan has marked MCP support stable since v0.6.9. Its [documentation](https://docs.jan.ai/desktop/integrations/mcp-servers) (read 2026-12-11) says to open **Settings > MCP Servers > + Add MCP Server** and enter:

| Field | Value |
|---|---|
| Transport | `STDIO` |
| Command | `sh` |
| Args | two arguments: `-c` and `cd '/path/to/project' && exec uvx locus-rag mcp --store .locus` |
| Env | none |

How Jan splits the Args field was not checked. If the server does not start, put the command in a two-line script and use the script as the command, with no arguments:

```sh
#!/bin/sh
cd '/path/to/project' && exec uvx locus-rag mcp --store .locus
```

Jan's documentation also says to enable tool calling in the model's parameters for local models.

### Open WebUI through `mcpo` (bridge tested, Open WebUI not tested)

Open WebUI's built-in MCP support is for Streamable HTTP servers. For stdio servers its [documentation](https://docs.openwebui.com/features/tools/mcp) (read 2026-12-11) says to run them behind [`mcpo`](https://github.com/open-webui/mcpo) and add the `mcpo` URL as an OpenAPI connection, not an MCP one.

1. Start the bridge from the folder that holds `.locus`:

   ```bash
   cd /path/to/project
   uvx mcpo --port 8000 -- uvx locus-rag mcp --store .locus
   ```

2. In Open WebUI, open **Settings > Integrations**. In the **Tools** section, next to **Connectors**, click **+** and choose **OpenAPI**.
3. Enter the URL `http://127.0.0.1:8000`.

What was tested: `mcpo` 0.0.22 listed all 8 tools as HTTP endpoints. Started from the folder that holds `.locus`, `POST /locus_retrieve` returned the expected note. Started from another folder with the README's command, it returned `"store is empty, call locus_index first"`. The requests and replies are in the benchmark folder (`results/mcpo-check.txt`).

The bridge exposes `locus_index` and `locus_forget` over HTTP with no password. `mcpo` listens on 127.0.0.1 by default; add its `--api-key` option unless only you can reach that port. If Open WebUI runs in Docker, 127.0.0.1 is the container, not your machine; that case was not tested.

### Ollama (not tested; no MCP loading found in its documentation)

There is no tested path for Ollama on this page. Ollama serves models and supports tool calling through its API. Its documentation pages on [tool calling](https://docs.ollama.com/capabilities/tool-calling), the CLI and [context length](https://docs.ollama.com/context-length) (read 2026-12-11) do not mention loading MCP servers, so Locus needs an MCP client in front of Ollama: Open WebUI with `mcpo` as above, or a client such as [`mcphost`](https://github.com/mark3labs/mcphost), whose README documents Ollama models and local MCP servers. Ollama could not be installed on the test machine, so none of this was tested.

Ollama's documentation gives a default context of 4,096 tokens on machines with less than 24 GiB of VRAM and recommends a much larger one for tools and agents (`OLLAMA_CONTEXT_LENGTH`). A first request with the Locus tool list is more than half of 4,096.

## Results

These tables come from a test script acting as the MCP client. Each cell shows passed runs out of total runs. A run is one user message with no system prompt, default `llama-server` sampling (temperature 0.8), context 8,192 and up to 6 model turns. It passes when the model called an accepted tool with arguments the server accepted and, where the task has one, the final reply contains the expected fact or the store shows the expected change. Tasks and pass rules are in the [benchmark folder](https://github.com/jmiaie/locus/blob/main/benchmarks/published/2026-12-11-local-models/README.md).

"README's command" is `uvx locus-rag mcp --store /absolute/path/.locus` started from another folder. "Setup on this page" is the working-directory workaround; the result files call it `pinned`. The two columns use the same seeds, so they differ only in what the server did with each call.

| Model | README's command | Setup on this page | Right tool on the first call | Median time per run |
|---|---|---|---|---|
| Qwen2.5 7B | not run | 7/8 (one seed) | 8/8 | 49.7 s |
| Qwen2.5 3B | 7/24, of which 4 reached the real store | 15/24 | 20/24 | 22.7 s |
| Llama 3.2 3B | 8/24, of which 2 reached the real store | 15/24 | 16/24 | 21.7 s |
| Qwen2.5 1.5B | 4/24, of which 2 reached the real store | 7/24 | 10/24 | 9.2 s |

Two of the eight tasks (index a folder, list similar documents) have no check on what came back, so they pass even when the call went to the empty store. One of Llama 3.2 3B's 8 passes with the README's command is a false match: the pass rule found "45" inside a made-up chunk id, `12345`. The rules were not changed after the runs, so it is counted and named here. The time is the median wall-clock time of a whole run on a 4 vCPU machine with no GPU, including starting the MCP server.

Per task, with the setup on this page:

| Task | Qwen2.5 7B | Qwen2.5 3B | Llama 3.2 3B | Qwen2.5 1.5B |
|---|---|---|---|---|
| Count the indexed documents (`locus_status`) | 1/1 | 3/3 | 2/3 | 0/3 |
| Index a folder (`locus_index`) | 1/1 | 3/3 | 3/3 | 2/3 |
| "Search my notes: how often are API keys rotated?" | 1/1 | 1/3 | 1/3 | 0/3 |
| "According to my notes, what was the root cause of ...?" | 1/1 | 0/3 | 0/3 | 0/3 |
| Search, then explain the top result (`locus_explain`) | 0/1 | 0/3 | 0/3 | 0/3 |
| Inspect a document (`locus_inspect`) | 1/1 | 2/3 | 3/3 | 3/3 |
| Find similar documents (`locus_related_docs`) | 1/1 | 3/3 | 3/3 | 2/3 |
| Remove a document (`locus_forget`) | 1/1 | 3/3 | 3/3 | 0/3 |

### Locus and OMPA in the same chat

With both servers loaded (16 tools, about 3,830 prompt tokens on a first request with Qwen2.5), one seed each:

| Model | How the servers were loaded | Passed |
|---|---|---|
| Qwen2.5 3B | test script as MCP client | 12/16 |
| Qwen2.5 3B | `llama-server` loads both | 9/16 |
| Qwen2.5 7B | test script as MCP client | 12/16 |

Two things to expect:

- **"Search my notes" can go to either server.** In these runs, with both models, it went to OMPA's search tools. Those runs are scored as failures because the task was written for Locus, but it is a fair reading of the request. Name the product: "search Locus for ...".
- **A wrong tool can be a destructive one.** With Qwen2.5 3B, "Remember this for later: ..." called `locus_forget` with part of the sentence as a document name. Nothing matched, so nothing was removed, and the model still reported a removal.

At a context length of 4,096 with both servers loaded, the two tool lists leave almost no room: a single search result pushed the request to 4,228 tokens and `llama-server` refused it.

## Where small models struggle

From the transcripts, with the setup on this page. The per-task table above shows how often; this list shows how.

- **Two steps in one request.** For "search, then explain why the top result matched", Qwen2.5 3B stopped after the search and wrote its own explanation, or called `locus_explain` with the placeholder `top_retrieved_chunk_id`. Llama 3.2 3B searched with invented date filters and got nothing, stopped after the search, or produced a malformed call. The 7B model asked for both calls in the same turn, before it had seen a chunk id, and made one up. Ask in two messages: search first, then "explain the first result".
- **A question that does not say "search".** For "According to my notes, what was the root cause of ...?", Qwen2.5 3B answered without a tool or with a wrong path, Llama 3.2 3B called `locus_status`, and Qwen2.5 1.5B asked for more detail or printed a query as text. Only the 7B model searched.
- **The wrong tool for a search.** Even with "search my notes", Qwen2.5 3B called `locus_related_docs` with the question as a document name in one run and `locus_index` with an invented folder (`/path/to/notes`) in another. Llama 3.2 3B called `locus_status` in one run and searched for the words "search notes" in another.
- **No tool call at all.** Qwen2.5 1.5B made no tool call in 7 of 24 runs (3 answers from its own knowledge, 4 refusals or requests for more detail) and printed the tool call as text in 2 more.
- **Invented arguments.** A made-up `store_path` (`"."`) in 2 of Qwen2.5 3B's 24 runs. Llama 3.2 3B filled optional arguments with guesses, for example date filters from 2022 on a search that then returned nothing.
- **Malformed tool calls.** Llama 3.2 3B produced a tool call that `llama-server` rejected (HTTP 500, "does not match the expected peg-native format") in 1 of 24 runs, and in 3 of 24 with the README's command.
- **A reply that restates the result.** Llama 3.2 3B sometimes described the JSON it got back instead of answering the question.
- **A call that did nothing but was reported as done.** Seen with the README's command: `locus_forget` on a document that is not in the store returns `removed_chunks: 0` without an error, and the models reported the document as removed.

## Context

- **Tool list size.** A first request with the 8 core tools: 2,201 prompt tokens with Qwen2.5's template and 2,654 with Llama 3.2's, of which the one-line question is a few tokens. The `full` profile (48 tools) was not measured with a local model; expect it to need far more context.
- **Results are short by default.** `locus_retrieve` returns 5 chunks unless the model asks for more.

## Python frameworks instead of MCP

The LangChain, LlamaIndex and OpenAI Agents SDK adapters in [integrations.md](integrations.md) work with any chat model those frameworks support, including a local OpenAI-compatible server. Tested once: the LangChain `LocusRetriever` in an LCEL chain, with `ChatOpenAI(base_url="http://127.0.0.1:8090/v1")` pointed at `llama-server` and Qwen2.5 3B, answered "API keys are rotated every 45 days." from the test notes. In this path your code calls the retriever, the model does not choose a tool, so the tool-calling problems above do not apply. The LlamaIndex and OpenAI Agents adapters were not tested with a local model.

## Limits of this test

- **Small and narrow.** 8 short notes and 8 tasks covering 7 of the 8 core tools (two search tasks; `locus_retrieve_read` is only an accepted alternative), 3 seeds each, one seed for the 7B model. A difference of two or three runs is noise. This shows whether a model can drive the tools, not retrieval quality. Retrieval quality is in [benchmarks.md](benchmarks.md).
- **Model choice.** These are small instruct models with tool-call templates that fit a 15 GB, CPU-only machine. They are not the newest, and newer or larger models were not tested and may do better. Sampling was the `llama-server` default (temperature 0.8); a lower temperature may do better on tool calling and was not tested.
- **One runtime.** llama.cpp at commit `f5e6915` on Linux x86_64, Q4_K_M files, no system prompt, English only. LM Studio, Jan, Open WebUI and Ollama were not run. Their tool-call parsing and default prompts differ, so results there can be better or worse. A GPU or Apple Silicon machine should be much faster; that was not measured.
- **Simple pass rules.** They are string and call checks written before the runs. A few passes and failures are debatable, and every transcript is published so they can be re-scored.
