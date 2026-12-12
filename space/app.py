"""
Locus browser demo (a Gradio app, written for a free Hugging Face Space).

The page searches the 14 sample notes of ``locus demo``. The index is built
once at startup in a temporary folder and is only ever read: visitors cannot
add documents, and searches are not recorded (``retrieve`` writes nothing
unless tracking is asked for, and this page never asks). So there is no
visitor data to keep apart.

The same search is also an MCP server (``launch(mcp_server=True)``), so an
agent can connect to ``https://jmiaie-locus-demo.hf.space/gradio_api/mcp/``
and call three read-only tools: ``search_notes``, ``list_notes`` and
``read_note``. They see the same 14 notes and nothing else. The page's own
buttons stay private; only the three functions given to ``gr.api`` are
offered to agents.

The examples are ``locus.demo.EXAMPLES``, the same four the terminal demo
runs. No model is called and nothing is sent anywhere.

Run it locally:  pip install "gradio[mcp]==6.33.0" -r requirements.txt && python app.py
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import date
from pathlib import Path

import gradio as gr

from locus import demo
from locus.memory.chunker import _extract_frontmatter

MAX_QUERY = 300  # characters
_lock = threading.Lock()

_work = Path(tempfile.mkdtemp(prefix="locus-space-"))
NOTES, STORE, _ = demo.prepare(_work / "locus-demo")
ENGINE, INDEXED = demo.open_engine(NOTES, STORE)
NOTE_PATHS = sorted(p.relative_to(NOTES).as_posix() for p in NOTES.rglob("*.md"))
# The kinds of document on offer are whatever `type:` the sample notes declare.
TYPES = ["any"] + sorted(
    {
        str(_extract_frontmatter((NOTES / p).read_text(encoding="utf-8"))[0].get("type", "")).strip()
        for p in NOTE_PATHS
    }
    - {""}
)
BY_KEY = {e.key: e for e in demo.EXAMPLES}


def _run_for(question: str, as_of: str, doc_type: str, read: bool, limit: int) -> demo.Run:
    filters: dict = {}
    flags = []
    if as_of:
        filters["as_of"] = as_of
        flags.append(f"--in-force {as_of}")
    if doc_type and doc_type != "any":
        filters["type"] = doc_type
        flags.append(f"--type {doc_type}")
    if read:
        flags.append("--read")
    return demo.Run(label="results", flags=" ".join(flags), filters=filters or None, read=bool(read), limit=limit)


def _valid_date(text: str) -> bool:
    try:
        return text.isascii() and len(text) == 10 and bool(date.fromisoformat(text))
    except ValueError:
        return False


def _quote(hit) -> str:
    """The passage as a Markdown quote, line by line, so a list in a note stays a list."""
    lines = getattr(hit, "lines", None) or [hit.text or "(heading only)"]
    return "\n".join("> " + ln.lstrip("#").strip() if ln.startswith("#") else "> " + ln for ln in lines)


def _plain(text: str) -> str:
    """Visitor text for display inside a code span: no backticks, no line breaks."""
    return " ".join(text.replace("`", "'").split())


def search(question, as_of, doc_type, read, limit):
    question = " ".join((question or "").split())[:MAX_QUERY]
    as_of = (as_of or "").strip()
    if not question:
        return "Type a question first."
    if as_of and not _valid_date(as_of):
        return "Write the date as YYYY-MM-DD, for example 2025-06-01, or leave it empty."
    if doc_type not in TYPES:
        doc_type = "any"
    run = _run_for(question, as_of, doc_type, bool(read), int(limit))
    with _lock:
        result = demo.ask(ENGINE, question, run)
    command = demo.command_for(question, run, "locus-demo/.locus", cli="locus")
    out = [f"The same search in a terminal:\n\n```bash\n{command}\n```"]
    if result.steps:
        out.append("The read loop ran these searches:\n\n" + "\n".join(f"- `{_plain(s)}`" for s in result.steps))
    if not result.hits:
        out.append(
            "**No results.** Locus matches words (and their stems), not meanings. "
            "Try words that appear in the notes, or remove a filter."
        )
    for h in result.hits:
        where = f"`{h.doc_path}` > {h.section}" if h.section else f"`{h.doc_path}`"
        matched = ", ".join(h.matched_terms) or "none in this passage"
        if h.followup:
            why = (
                "*Why:* not found by your words. The read loop found it when it searched for the IDs "
                "named in the top passages (see the searches above)."
            )
            detail = f"keyword match · words of yours in this passage: {matched}"
        else:
            why = f"*Why:* {h.narrative}"
            score = "" if result.steps else f"score {h.score:.2f} · "
            detail = f"{score}keyword match · matched terms: {matched}"
        out.append(f"**{h.rank}. {where}**\n\n{_quote(h)}\n\n{detail}\n\n{why}")
    return "\n\n".join(out)


def load_example(key):
    """Fill the form with one of the four worked examples (its most telling variation)."""
    example = BY_KEY[key]
    run = example.runs[0 if key == "why" else 1]
    filters = run.filters or {}
    as_of, doc_type = filters.get("as_of", ""), filters.get("type", "any")
    note = f"**{example.title}.** {example.shows}\n\n**What to notice:** {example.takeaway}"
    return (
        example.question,
        as_of,
        doc_type,
        run.read,
        note,
        search(example.question, as_of, doc_type, run.read, 5),
    )


def show_note(path):
    if path not in NOTE_PATHS:
        return "Pick a note."
    return f"```markdown\n{(NOTES / path).read_text(encoding='utf-8').strip()}\n```"


# ---------------------------------------------------------------------------
# MCP tools (read-only).  Gradio lists each function given to gr.api as a tool,
# with the docstring as its description, so the docstrings are written for an
# agent that has never seen this page.
# ---------------------------------------------------------------------------


def _meta(rel: str) -> tuple[dict, str]:
    return _extract_frontmatter((NOTES / rel).read_text(encoding="utf-8"))


def _title(rel: str) -> str:
    meta, body = _meta(rel)
    if meta.get("title"):
        return str(meta["title"]).strip()
    for line in body.splitlines():
        if line.startswith("#"):
            return line.lstrip("#").strip()
    return rel


NOTE_INDEX = [
    {"path": rel, "type": str(_meta(rel)[0].get("type", "")).strip(), "title": _title(rel)} for rel in NOTE_PATHS
]


def search_notes(
    question: str, in_force_on: str = "", doc_type: str = "", follow_ids: bool = False, limit: int = 5
) -> str:
    """Search the 14 sample notes of a made-up company (handbook, runbooks, decision records, an incident report, meeting notes) with Locus, and say why each result matched. Keyword search (BM25 with stemming), not semantic: use words that appear in the notes. Read-only; nothing is stored.

    Args:
        question: What to look for, in plain words, for example "deploy freeze" or "how many vacation days carry over". At most 300 characters.
        in_force_on: Optional date YYYY-MM-DD. Only notes in force on that date are searched (notes carry valid_from and valid_to dates). Empty for no date filter.
        doc_type: Optional kind of document, such as runbook, incident or policy (list_notes shows each note's type). Empty for any.
        follow_ids: If true, run Locus's read loop: after the first search it searches again for IDs (like INC-07 or RB-03) named in the top passages, and marks the results found that way.
        limit: How many results to return, 1 to 8.

    Returns:
        JSON with "results" (each with rank, path, section, passage, matched_terms, why and found_by_follow_up), "read_loop_searches", and "cli" (the same search as a locus command).
    """
    question = " ".join((question or "").split())[:MAX_QUERY]
    in_force_on = (in_force_on or "").strip()
    doc_type = (doc_type or "").strip() or "any"
    if not question:
        raise gr.Error("question is empty. Give a few words to search for.")
    if in_force_on and not _valid_date(in_force_on):
        raise gr.Error("in_force_on must be a date written YYYY-MM-DD, for example 2025-06-01, or empty.")
    if doc_type not in TYPES:
        raise gr.Error("doc_type must be one of: " + ", ".join(t for t in TYPES if t != "any") + ", or empty.")
    try:
        limit = max(1, min(8, int(limit)))
    except (TypeError, ValueError):
        limit = 5
    run = _run_for(question, in_force_on, doc_type, bool(follow_ids), limit)
    with _lock:
        result = demo.ask(ENGINE, question, run)
    out = {
        "question": question,
        "filters": run.filters or {},
        "read_loop_searches": list(result.steps),
        "results": [
            {
                "rank": h.rank,
                "path": h.doc_path,
                "section": h.section,
                "passage": "\n".join(getattr(h, "lines", None) or [h.text]),
                "matched_terms": list(h.matched_terms),
                "why": (
                    "Not found by the question's words: the read loop found it by searching for the IDs "
                    "named in the top passages."
                    if h.followup
                    else h.narrative
                ),
                "score": None if result.steps else round(float(h.score), 3),
                "found_by_follow_up": bool(h.followup),
            }
            for h in result.hits
        ],
        "cli": demo.command_for(question, run, "locus-demo/.locus", cli="locus"),
    }
    if not result.hits:
        out["hint"] = (
            "No results. Locus matches words and their stems, not meanings. "
            "Try words that appear in the notes, or drop a filter."
        )
    return json.dumps(out, ensure_ascii=False)


def list_notes() -> str:
    """List the 14 sample notes that search_notes searches: each note's path, kind of document (type) and title. Pass a path to read_note to read the whole note.

    Returns:
        A JSON list of {"path", "type", "title"} objects.
    """
    return json.dumps(NOTE_INDEX, ensure_ascii=False)


def read_note(path: str) -> str:
    """Read one whole sample note, frontmatter included, by the path that list_notes or search_notes gives (for example "runbooks/deploy.md"). Only the 14 sample notes can be read.

    Args:
        path: The note's path inside the notes folder, for example "runbooks/deploy.md".

    Returns:
        JSON with "path" and "text" (the Markdown file as written).
    """
    path = (path or "").strip()
    if path not in NOTE_PATHS:
        raise gr.Error("Unknown note. Call list_notes for the 14 paths that can be read.")
    return json.dumps({"path": path, "text": (NOTES / path).read_text(encoding="utf-8")}, ensure_ascii=False)


INTRO = f"""
# Locus demo: search a folder of notes, and see why each result came back

[Locus](https://github.com/jmiaie/locus) is explainable search over your own documents, for you or
for an AI agent. This page runs Locus over {INDEXED.get("files", 0)} sample notes from a
made-up company (a handbook, runbooks, decision records, an incident report and meeting notes).
No model is called: results come from a keyword index, and every result says why it is there.

Pick one of the four examples, or type your own question. The index is read-only and your
searches are not stored. This is a public demo server, so please do not type anything private.

**For agents:** this page is also an MCP server with three read-only tools over the same notes.
See "Connect an agent" at the bottom of the page.
"""

OUTRO = (
    """
### What this demo does not show

"""
    + "\n".join(f"- {line}" for line in demo.LIMITS)
    + """

### Connect an agent (MCP)

This page is also an MCP server, at `https://jmiaie-locus-demo.hf.space/gradio_api/mcp/` (streamable
HTTP). It has three read-only tools over the same 14 notes: `search_notes`, `list_notes` and
`read_note` (on the Space their names start with `locus_demo_`). For Claude Code:

```bash
claude mcp add --transport http locus-demo https://jmiaie-locus-demo.hf.space/gradio_api/mcp/
```

The free Space sleeps when nobody has used it for a while, so the first call after that can take
a minute while it wakes.

### Run it yourself

```bash
uvx locus-rag@latest demo                                      # the same four examples in your terminal
uvx locus-rag --store ~/.locus index ~/notes                   # index a folder of your own
claude mcp add locus -- uvx locus-rag mcp --store ~/.locus     # give it to an agent
```

Source for this page: [`space/app.py`](https://github.com/jmiaie/locus/blob/main/space/app.py). MIT licensed.
The sample notes are invented and were written for this demo.
"""
)


def build() -> gr.Blocks:
    # Buttons are not offered as API endpoints.  LOCUS_DEMO_API=undocumented opens them for a local test.
    quiet = {"api_visibility": os.environ.get("LOCUS_DEMO_API", "private")}
    with gr.Blocks(title="Locus demo", analytics_enabled=False) as page:
        gr.Markdown(INTRO)
        with gr.Tabs():
            with gr.Tab("Search"):
                with gr.Row():
                    buttons = [
                        (gr.Button(f"{i}. {e.title}", size="sm"), e.key) for i, e in enumerate(demo.EXAMPLES, 1)
                    ]
                about = gr.Markdown()
                question = gr.Textbox(label="Question", value=demo.EXAMPLES[0].question, max_length=MAX_QUERY)
                with gr.Row():
                    as_of = gr.Textbox(label="In force on (YYYY-MM-DD, optional)", value="", max_length=10)
                    doc_type = gr.Dropdown(TYPES, value="any", label="Kind of document")
                    read = gr.Checkbox(label="Follow IDs found in the top results (read loop)", value=False)
                    limit = gr.Slider(1, 8, value=5, step=1, label="Results")
                go = gr.Button("Search", variant="primary")
                results = gr.Markdown()
            with gr.Tab("The sample notes"):
                gr.Markdown("The folder Locus indexed. Each note is a plain Markdown file with a few lines of frontmatter.")
                picker = gr.Dropdown(NOTE_PATHS, value=NOTE_PATHS[0], label="Note")
                note_text = gr.Markdown(show_note(NOTE_PATHS[0]))
        gr.Markdown(OUTRO)

        inputs = [question, as_of, doc_type, read, limit]
        go.click(search, inputs, results, **quiet)
        question.submit(search, inputs, results, **quiet)
        for button, key in buttons:
            button.click(
                lambda k=key: load_example(k), None, [question, as_of, doc_type, read, about, results], **quiet
            )
        picker.change(show_note, picker, note_text, **quiet)

        # The agent tools.  They are the only public endpoints, so they are the MCP server's only tools.
        for fn in (search_notes, list_notes, read_note):
            gr.api(fn, api_name=fn.__name__)
    page.queue(max_size=32, default_concurrency_limit=4)
    return page


app = build()

if __name__ == "__main__":
    # A Space turns Gradio's server-side rendering on.  With it this page came up blank on the
    # Space (Gradio 6.33.0), so the page is rendered in the browser instead.
    # mcp_server=True serves the gr.api functions above as MCP tools at /gradio_api/mcp/.
    app.launch(ssr_mode=False, mcp_server=True)
