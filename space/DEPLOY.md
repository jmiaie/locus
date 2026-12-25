# Publishing the Locus browser demo

This folder is a complete Hugging Face Space: `README.md` (the Space card and its settings), `app.py`, `requirements.txt` and the `samples/` folder (the files for "Use sample files"). Nothing in the repository publishes it. Publishing is a manual step.

## What it needs

- A Hugging Face account. The free CPU tier (`cpu-basic`) is enough: the app holds one small read-only index in memory and calls no model.
- No secrets, no tokens, no persistent storage. Uploaded files live on the Space's temporary disk and are meant to disappear.
- Gradio's `mcp` extra, which `requirements.txt` installs, for the MCP server.

## Steps

1. Create a Space named for example `locus-demo`, SDK Gradio, hardware CPU basic. Create it private first if you want to look before others can.
2. Upload `README.md`, `app.py`, `requirements.txt` and the `samples/` folder from this folder to the root of the Space. `DEPLOY.md` is not needed there.
3. Wait for the build. The Space installs Locus from the line in `requirements.txt`.
4. Open the Space, click each of the four example buttons and compare with `docs/demo.md`.
5. When it looks right, switch the Space to public and add its link to the README.

## Run it locally

```bash
cd space
pip install "gradio[mcp]==6.33.0" -r requirements.txt   # or: pip install "gradio[mcp]==6.33.0" -e ..  from a checkout
python app.py                                      # http://127.0.0.1:7860, MCP at /gradio_api/mcp/
pytest ../tests/test_space.py                      # the page's handlers, without a server
LOCUS_DEMO_DIR=/tmp/my-sandboxes python app.py     # keep sandboxes in a folder used for nothing else
```

## Updating a published Space

Upload the changed files to the Space again; it rebuilds by itself. A rebuild after a change to `app.py` alone may keep the Locus it installed before. To make the Space install a newer Locus, raise the release in `requirements.txt` (`locus-rag==<version>`) and upload it; the release must be on PyPI first, or the build fails. To show code that is not released yet, use `locus-rag @ git+https://github.com/jmiaie/locus@<commit you tested>` in the Space's copy of that file only. Either way the line says which code the Space runs. To go back, restore the earlier files from the Space's own history (a Space is a git repository).

Keep a note here of where the Space lives and what it runs:

- Published at: https://huggingface.co/spaces/jmiaie/locus-demo (public since 2026-12-12 UTC, free CPU basic hardware)
- What is live: the Space's Files tab shows its `app.py` and the Locus release or commit named in its `requirements.txt`. First deployed 2026-12-11 UTC.

## The MCP server

`app.launch(..., mcp_server=True)` makes the Space an MCP server at `https://jmiaie-locus-demo.hf.space/gradio_api/mcp/` (streamable HTTP; Gradio also serves SSE at `/gradio_api/mcp/sse`). Gradio turns every public endpoint into a tool, so the page's buttons stay private and the only public endpoints are the three functions given to `gr.api`: `search_notes`, `list_notes` and `read_note`. On the Space Gradio prefixes their names with the Space name (`locus_demo_search_notes` and so on). They return JSON and refuse bad input with an error the agent can read. `read_note` serves only the 14 sample note paths, so no tool reaches any other file on the Space. The index is read-only, so all agents share it safely.

Why: the maintainer asked on 2026-12-12 for a way to let any agent try Locus without installing it. Two ways were weighed: turning on Gradio's built-in MCP server in the existing free Space, or running the full server over HTTP on a host of its own with a sign-in key. The first was chosen because it is free, needs no new host and reuses the read-only sample index, so it is safe to open to anyone. The full server stays the way to use Locus on your own notes. The tools are three small functions rather than the page's buttons, because the buttons return page Markdown; the buttons stay private.

Limits: the free Space sleeps when idle, so the first call after a quiet spell waits for it to wake. Calls go through the page's queue (32 waiting at most, 4 running at a time; searches run at most 2 at a time). There is no sign-in. Each address and each browser session is limited to 30 requests a minute, and the upload route to 10 a minute, so one script cannot fill the queue or push files as fast as the network allows.

## Your own files (uploads)

The "Your own files" tab and five MCP tools let a visitor or an agent search a few text files of their own. Why: on 2026-12-12 the maintainer asked for a way to try Locus on one's own files without installing it, kept apart from other visitors and deleted afterwards, the way the OMPA demo's sandbox works. Uploads go to a folder per browser session or per agent (named by a random id made on the server), indexed separately from the sample notes, and deleted on request, about 30 minutes after last use, and at every restart. Files still pass through Hugging Face's servers, so the page says plainly not to upload anything confidential. PDF and Word files are not taken, because Locus reads text and the package has no converter.

How uploads are kept apart and removed:

- Each browser session or agent gets a folder `sandbox-<id>` under the system temp directory (or `LOCUS_DEMO_DIR`), where `<id>` is a random 128-bit hex value made on the server. A browser keeps the folder in its `gr.State`; an agent gets the id from `start_sandbox` and passes it to `add_document`, `search_sandbox`, `list_sandbox_documents` and `delete_sandbox`, because Gradio's MCP server keeps no session. A tool accepts only 32 lowercase hex characters and opens only an existing folder; it never makes one from an id.
- Each sandbox has its own Locus store next to its files. The sample index is never written to.
- File names are reduced to letters, digits, `.`, `-` and `_`, so a name cannot leave the sandbox's `docs` folder. Only `.md`, `.markdown`, `.txt`, `.rst`, `.adoc`, `.html` and `.htm` are taken. A file with a NUL byte near the start is refused as binary. PDF and Word files are refused: Locus reads text and has no converter.
- Limits: 10 files and 1,000,000 bytes per sandbox, 200,000 bytes per file (`launch(max_file_size=...)` also stops a larger upload at Gradio's door), 300 characters per question, 30 sandboxes at once. When 30 exist, a new one takes the place of one idle for 5 minutes or more; otherwise the visitor is asked to try again in a few minutes. Agent sandboxes cannot occupy the last 10 of those slots, so a browser visitor still has room when agents are busy. New sandboxes, from every caller together, are limited to 20 a minute (`LOCUS_DEMO_CREATE_RATE`).
- One visitor holds at most 5 sandboxes at once, browser and agent together; starting a sixth removes that visitor's own oldest one, so one caller cannot take every slot. A visitor is told apart by a salted hash of their address, never the address itself. The address is the last public hop in `X-Forwarded-For` (a port, brackets, or an IPv4-mapped form still counts; IPv6 is grouped by `/64`). When that chain has no public hop, a proxy-set header such as `cf-connecting-ip` or `x-real-ip` is used. A caller cannot replace a public `X-Forwarded-For` hop by sending a header of its own. The salt is new at every start. People behind one shared address share the 5. On a Space (`SPACE_ID` is set), a request with no public address does not turn the limit off: a page call is keyed by its session, and a call with neither address nor session shares one key with every other such caller. A local run with no public address still has no per-visitor key. `LOCUS_DEMO_PER_VISITOR` in the Space's settings changes the number; 0 turns that one limit off. The global creation rate and the 30-slot cap stay.
- Deletion: at once with Delete or `delete_sandbox`; otherwise a sweep every 5 minutes removes a sandbox idle for 30 minutes, so the wait can reach about 35 minutes. Every sandbox is removed when the app starts. Gradio's own copy of an upload is deleted as soon as it has been read, and `delete_cache` removes any left in Gradio's cache after 30 minutes.
- If Locus cannot index a file (see the stemmer issue in `CHANGELOG.md`), the file is removed again, the sandbox is put back as it was, and the visitor is told.
- The page and `start_sandbox` both say: a public demo on Hugging Face's servers, not for confidential documents. That is a warning, not a control.
- Between choosing a file and pressing "Index my files", Gradio holds its copy of the upload in its cache and serves it at a `/gradio_api/file=` address that only that browser is shown. Indexing deletes that copy; an upload never indexed is removed by `delete_cache` within about 35 minutes.

Tested on 2026-12-12. On a development machine: two MCP client sessions passed 21 of 21 checks (separate sandboxes, bad ids refused, PDF and oversize refused, the unindexable file refused with the sandbox left working, delete), and `pytest tests/` passed (681). On the public Space, in a browser without a sign-in: a Markdown file uploaded on the "Your own files" tab was indexed, a search returned its passage with the matched words, Delete removed it, and a search after that said the sandbox was empty. Not tested: live MCP calls from an outside client, many visitors at once, and the free tier's disk under 60 full sandboxes.

## Per-visitor limit and other fixes after review (2026-12-12)

Why: a review of the OMPA demo before merging its MCP endpoint found that one caller could take every sandbox slot in seconds (by calling `start_sandbox` in a loop, or a page button's endpoint directly), so the page told everyone else it was full. This page had the same gap with its 60 slots, and the maintainer asked for a fix to both on 2026-12-12. Changes:

- The per-visitor limit above. Removing a visitor's own oldest sandbox was chosen over refusing a sixth, so a visitor who reloads the page or restarts an agent is never locked out by their own earlier sandboxes.
- Yes/no options (`follow_ids`, `with_samples`) are read strictly. MCP checks types, but a plain HTTP call could send the text "false", which Python treats as true. Now only `true` (or the text "true") is yes.
- The cleanup no longer removes a sandbox while a call runs in it, and reads its age again just before removing it. Listing sandboxes skips a folder removed meanwhile.
- The page's buttons are private, so they are not listed and are not MCP tools. A client that copies what the page sends can still call them, as with any Gradio page; they make sandboxes under the same limits.

Tested on a development machine: `tests/test_space.py` (19 passed, including the limit, a forged header, the yes/no options and the cleanup); the 25 MCP checks; 5 checks over MCP and plain HTTP with `X-Forwarded-For` set (one address keeps only its newest 5, a forged first entry counts to the real address, another address is untouched, a local call has no limit, `with_samples` "false" loads nothing); and 8 direct calls to the "Use sample files" endpoint held 5 sandboxes.

Second review, 2026-12-12 (Copilot on this PR): two gaps in the limit, both fixed. (1) A visitor's newest sandbox could be replaced by their next start while its documents were still being written or indexed, because a sandbox is locked only once a call runs in it; the caller then got an error or an id that no longer worked. (2) When all five of a visitor's sandboxes were busy, none could be replaced and a sixth was made anyway, past the limit. Now a visitor's own sandbox used in the last 30 seconds (`LOCUS_DEMO_OWN_GRACE`) is never replaced, a new one counts as just used, and when none of the five can make room the sixth is refused with a message that says why. A grace period was chosen over holding a lock from creation to the end of setup because it also covers page calls, which take no lock, and needs no change to how the handlers open a sandbox. Tested: `tests/test_space.py` (21 passed), including a sixth start refused while all five were just used, and the oldest replaced after the grace unless a call holds it.

## Sample files

"Use sample files" on the "Your own files" tab, and `start_sandbox(with_samples=true)` over MCP, put four short invented documents from `samples/` into the visitor's or agent's own sandbox: a returns policy (Markdown with frontmatter), a support FAQ (plain text), a setup guide (reStructuredText) and firmware release notes (HTML), about a made-up bike shop. Three suggested-question buttons fill in a question and run it; the third turns on the read loop, which follows ticket `TKT-118` from the FAQ to the release notes. The same files can be downloaded from links on the tab. Why: on 2026-12-12 the maintainer asked for a way to try the upload tab without files to hand, kept separate from the 14 search notes, with a way to download them so a visitor can see what was indexed and try uploading them. The samples go through the same `_store` as an upload, so they count against the same limits and are deleted the same way; loading them twice replaces them. They are invented and mention no real company, person or address (the support address is on `.example`). Only the `samples/` folder is served for download (`launch(allowed_paths=...)`); it holds nothing else.

Tested on 2026-12-12 on a development machine: `pytest tests/test_space.py` (15 passed), and an MCP client checked that `start_sandbox(with_samples=true)` returns the four names, that "how long do I have to return a bike" ranks the returns policy first and that the read loop searches `TKT-118` (25 of 25 checks in all). The download links answered 200, and a file outside `samples/` (`app.py`) answered 403. On the public Space the same day, in a browser: "Use sample files" added the four files (2,787 bytes), the stem-bolt question returned the setup guide's SG-2 section first, the battery question ran the read loop (a second search for `TKT-118`) and returned the release notes first, Delete removed them, a download link showed `returns-policy.md`, and `/gradio_api/file=/app/app.py` was refused ("File not allowed").

## If the page comes up blank

A Space sets `GRADIO_SSR_MODE=true`, which makes Gradio render the page on the server. With Gradio 6.33.0 the Space then showed "Running" with an empty page (only an unstyled footer). `app.py` therefore calls `app.launch(ssr_mode=False)`. Keep that argument unless you have seen the page work on a Space with server-side rendering on.

## Raising the Gradio version

Change `sdk_version` in `README.md`, install that version locally, run `pytest tests/test_space.py`, click through the page, then upload.

## Keeping it working

- `requirements.txt` pins a release (`locus-rag==1.7.0`; `locus.demo` arrived in 1.4.1, 1.5.0 has the Porter stemmer fix that the upload sandbox relies on for long tokens, and 1.6.0 scores stores with fewer than 3 documents sensibly, which a sandbox with one or two uploads is). The first deployment, on 2026-12-11, installed Locus from the `main` branch because that release was not out yet; the Space may keep running that copy until this folder's `requirements.txt` is uploaded to it. Upload it only after the pinned release is on PyPI. `tests/test_demo.py` fails if `README.md`, `app.py` or `requirements.txt` here goes back to installing from GitHub.
- `sdk_version` in `README.md` pins Gradio (6.33.0, the version this was tested with). Raise it on purpose, not by accident.
- `python_version` is set to 3.12 because Locus needs Python 3.11 or newer and Spaces default to 3.10.
- The examples and their text come from `locus.demo.EXAMPLES`, which `tests/test_demo.py` checks. `tests/test_space.py` checks this page's handlers when Gradio is installed and is skipped otherwise.
- A free Space sleeps after a period without visitors and takes a short while to wake. That is expected.

## What was and was not tested

Tested on a development machine on 2026-12-11 with Gradio 6.33.0: the page starts, every handler returns the expected results, and a search through the running server works. On the Space on 2026-12-11: the build ran, the page loaded in a desktop browser and example 3 returned the incident report and runbook RB-03. On the public Space on 2026-12-12, without a sign-in: examples 1, 2 and 4 returned the notes that `docs/demo.md` describes. Not tested: the look on a phone screen, and many visitors at once.

MCP server, 2026-12-12. On a development machine with Gradio 6.33.0 and `mcp` 1.30.0: an MCP client (the `mcp` Python SDK over streamable HTTP) listed exactly the three tools, ran the four example searches through `search_notes` (date filter, type filter and read loop included), and `read_note` refused `../../../etc/passwd`; each call took under 0.5 s. On the public Space: the build ran, Hugging Face's MCP server listed `locus_demo_search_notes` with its parameters from the live endpoint, and in a browser example 2 still returned `handbook/time-off-2025.md`. Not tested: tool calls against the live Space from an outside MCP client (the test machine could not reach `*.hf.space`), cold-start time, and many agents at once.
