# Publishing the Locus browser demo

This folder is a complete Hugging Face Space: `README.md` (the Space card and its settings), `app.py` and `requirements.txt`. Nothing in the repository publishes it. Publishing is a manual step.

## What it needs

- A Hugging Face account. The free CPU tier (`cpu-basic`) is enough: the app holds one small read-only index in memory and calls no model.
- No secrets, no tokens, no storage.
- Gradio's `mcp` extra, which `requirements.txt` installs, for the MCP server.

## Steps

1. Create a Space named for example `locus-demo`, SDK Gradio, hardware CPU basic. Create it private first if you want to look before others can.
2. Upload the three files `README.md`, `app.py` and `requirements.txt` from this folder to the root of the Space. `DEPLOY.md` is not needed there.
3. Wait for the build. The Space installs Locus from the line in `requirements.txt`.
4. Open the Space, click each of the four example buttons and compare with `docs/demo.md`.
5. When it looks right, switch the Space to public and add its link to the README.

## Run it locally

```bash
cd space
pip install "gradio[mcp]==6.33.0" -r requirements.txt   # or: pip install "gradio[mcp]==6.33.0" -e ..  from a checkout
python app.py                                      # http://127.0.0.1:7860, MCP at /gradio_api/mcp/
pytest ../tests/test_space.py                      # the page's handlers, without a server
```

## Updating a published Space

Upload the changed files to the Space again; it rebuilds by itself. A rebuild after a change to `app.py` alone may keep the Locus it installed before. To make the Space install a newer Locus, raise the release in `requirements.txt` (`locus-rag==<version>`) and upload it; the release must be on PyPI first, or the build fails. To show code that is not released yet, use `locus-rag @ git+https://github.com/jmiaie/locus@<commit you tested>` in the Space's copy of that file only. Either way the line says which code the Space runs. To go back, restore the earlier files from the Space's own history (a Space is a git repository).

Keep a note here of where the Space lives and what it runs:

- Published at: https://huggingface.co/spaces/jmiaie/locus-demo (public since 2026-12-12 UTC, free CPU basic hardware)
- What is live: the Space's Files tab shows its `app.py` and the Locus release or commit named in its `requirements.txt`. First deployed 2026-12-11 UTC.

## The MCP server

`app.launch(..., mcp_server=True)` makes the Space an MCP server at `https://jmiaie-locus-demo.hf.space/gradio_api/mcp/` (streamable HTTP; Gradio also serves SSE at `/gradio_api/mcp/sse`). Gradio turns every public endpoint into a tool, so the page's buttons stay private and the only public endpoints are the three functions given to `gr.api`: `search_notes`, `list_notes` and `read_note`. On the Space Gradio prefixes their names with the Space name (`locus_demo_search_notes` and so on). They return JSON and refuse bad input with an error the agent can read. `read_note` serves only the 14 sample note paths, so no tool reaches any other file on the Space. The index is read-only, so all agents share it safely.

Why: the maintainer asked on 2026-12-12 for a way to let any agent try Locus without installing it. Two ways were weighed: turning on Gradio's built-in MCP server in the existing free Space, or running the full server over HTTP on a host of its own with a sign-in key. The first was chosen because it is free, needs no new host and reuses the read-only sample index, so it is safe to open to anyone. The full server stays the way to use Locus on your own notes. The tools are three small functions rather than the page's buttons, because the buttons return page Markdown; the buttons stay private.

Limits: the free Space sleeps when idle, so the first call after a quiet spell waits for it to wake. Calls go through the page's queue (32 waiting at most, 4 running at a time). There is no sign-in and no per-caller rate limit.

## If the page comes up blank

A Space sets `GRADIO_SSR_MODE=true`, which makes Gradio render the page on the server. With Gradio 6.33.0 the Space then showed "Running" with an empty page (only an unstyled footer). `app.py` therefore calls `app.launch(ssr_mode=False)`. Keep that argument unless you have seen the page work on a Space with server-side rendering on.

## Raising the Gradio version

Change `sdk_version` in `README.md`, install that version locally, run `pytest tests/test_space.py`, click through the page, then upload.

## Keeping it working

- `requirements.txt` pins a release (`locus-rag==1.4.1`, the first one with `locus.demo`). The first deployment, on 2026-12-11, installed Locus from the `main` branch because that release was not out yet; the Space may keep running that copy until this folder's `requirements.txt` is uploaded to it. Upload it only after the pinned release is on PyPI. `tests/test_demo.py` fails if `README.md`, `app.py` or `requirements.txt` here goes back to installing from GitHub.
- `sdk_version` in `README.md` pins Gradio (6.33.0, the version this was tested with). Raise it on purpose, not by accident.
- `python_version` is set to 3.12 because Locus needs Python 3.11 or newer and Spaces default to 3.10.
- The examples and their text come from `locus.demo.EXAMPLES`, which `tests/test_demo.py` checks. `tests/test_space.py` checks this page's handlers when Gradio is installed and is skipped otherwise.
- A free Space sleeps after a period without visitors and takes a short while to wake. That is expected.

## What was and was not tested

Tested on a development machine on 2026-12-11 with Gradio 6.33.0: the page starts, every handler returns the expected results, and a search through the running server works. On the Space on 2026-12-11: the build ran, the page loaded in a desktop browser and example 3 returned the incident report and runbook RB-03. On the public Space on 2026-12-12, without a sign-in: examples 1, 2 and 4 returned the notes that `docs/demo.md` describes. Not tested: the look on a phone screen, and many visitors at once.

MCP server, 2026-12-12. On a development machine with Gradio 6.33.0 and `mcp` 1.30.0: an MCP client (the `mcp` Python SDK over streamable HTTP) listed exactly the three tools, ran the four example searches through `search_notes` (date filter, type filter and read loop included), and `read_note` refused `../../../etc/passwd`; each call took under 0.5 s. On the public Space: the build ran, Hugging Face's MCP server listed `locus_demo_search_notes` with its parameters from the live endpoint, and in a browser example 2 still returned `handbook/time-off-2025.md`. Not tested: tool calls against the live Space from an outside MCP client (the test machine could not reach `*.hf.space`), cold-start time, and many agents at once.
