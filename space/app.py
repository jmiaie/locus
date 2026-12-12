"""
Locus browser demo (a Gradio app, written for a free Hugging Face Space).

The page searches the 14 sample notes of ``locus demo``. The index is built
once at startup in a temporary folder and is only ever read: visitors cannot
add documents, and searches are not recorded (``retrieve`` writes nothing
unless tracking is asked for, and this page never asks). So there is no
visitor data to keep apart.

The examples are ``locus.demo.EXAMPLES``, the same four the terminal demo
runs. No model is called and nothing is sent anywhere.

Run it locally:  pip install "gradio==6.33.0" -r requirements.txt && python app.py
"""

from __future__ import annotations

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


INTRO = f"""
# Locus demo: search a folder of notes, and see why each result came back

[Locus](https://github.com/jmiaie/locus) is explainable search over your own documents, for you or
for an AI agent. This page runs Locus over {INDEXED.get("files", 0)} sample notes from a
made-up company (a handbook, runbooks, decision records, an incident report and meeting notes).
No model is called: results come from a keyword index, and every result says why it is there.

Pick one of the four examples, or type your own question. The index is read-only and your
searches are not stored. This is a public demo server, so please do not type anything private.
"""

OUTRO = (
    """
### What this demo does not show

"""
    + "\n".join(f"- {line}" for line in demo.LIMITS)
    + """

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
    page.queue(max_size=32, default_concurrency_limit=4)
    return page


app = build()

if __name__ == "__main__":
    # A Space turns Gradio's server-side rendering on.  With it this page came up blank on the
    # Space (Gradio 6.33.0), so the page is rendered in the browser instead.
    app.launch(ssr_mode=False)
