"""
``locus demo``: a small sample folder and four worked examples.

The sample notes in ``notes/`` belong to a made-up company (see ``ABOUT.md``).
The demo copies them into a folder of its own, indexes them into a store
inside that folder, and runs four questions that each show one thing Locus
does. It never reads or writes the default ``.locus`` store.

Everything here calls the public engine API (``sync``, ``retrieve``,
``retrieve_read``, ``explain_many``), so what the demo prints is what the CLI
and the MCP tools return for the same question. No network, no model.

The examples are data (``EXAMPLES``) so that the terminal demo, the hosted
demo in ``space/`` and the tests all run the same questions.
"""

from __future__ import annotations

import re
import shlex
import shutil
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "NOTES_DIR", "MARKER", "DEFAULT_DIR", "Run", "Example", "EXAMPLES", "LIMITS",
    "Hit", "RunResult", "prepare", "open_engine", "ask", "run_example", "command_for",
    "render_example", "run_cli",
]

NOTES_DIR = Path(__file__).resolve().parent / "notes"
ABOUT_FILE = Path(__file__).resolve().parent / "ABOUT.md"
MARKER = ".locus-demo"
DEFAULT_DIR = "locus-demo"
TOP = 3


@dataclass(frozen=True)
class Run:
    """One retrieval inside an example: a label, the CLI flags and the matching API arguments."""
    label: str
    flags: str = ""
    filters: dict | None = None
    read: bool = False
    limit: int = TOP
    brief: bool = False       # print one line per hit (file and section), no passage text
    highlight: str = ""       # in a brief run, the document whose passage is printed anyway
    expect_top: str = ""
    expect_in: tuple[str, ...] = ()
    expect_absent: tuple[str, ...] = ()


@dataclass(frozen=True)
class Example:
    key: str
    title: str
    question: str
    shows: str
    runs: tuple[Run, ...]
    takeaway: str
    explain: bool = False


EXAMPLES: tuple[Example, ...] = (
    Example(
        key="why",
        title="Ask a question and see why each result came back",
        question="what should I do if a deploy looks wrong?",
        shows="Every result names its file and section, and Locus can say which of your words matched.",
        runs=(Run(label="results", expect_top="runbooks/deploy.md"),),
        takeaway=(
            "Matched terms are word stems, so 'looks' matches 'look'. The reason is computed from "
            "the index, not written by a model, so it is the same every time."
        ),
        explain=True,
    ),
    Example(
        key="as-of",
        title="Ask what was in force on a date",
        question="how many unused days can I carry over?",
        shows="Two time-off policies answer this question. A date picks the one that applied then.",
        runs=(
            Run(label="no date: both policies match", limit=2,
                expect_in=("handbook/time-off-2025.md", "handbook/time-off-2026.md")),
            Run(label="as of 2025-06-01", flags="--in-force 2025-06-01", filters={"as_of": "2025-06-01"},
                limit=1, expect_top="handbook/time-off-2025.md"),
            Run(label="as of 2026-06-01", flags="--in-force 2026-06-01", filters={"as_of": "2026-06-01"},
                limit=1, expect_top="handbook/time-off-2026.md",
                expect_absent=("handbook/time-off-2025.md",)),
        ),
        takeaway=(
            "This works from two frontmatter fields in the notes: 'effective' (the start date) and "
            "'supersedes' (the note it replaces). Notes without them are matched by 'date'."
        ),
    ),
    Example(
        key="follow",
        title="Follow a reference from one note to another",
        question="how did we fix the payment outage in February?",
        shows="The incident report says the fix was runbook RB-03. The read loop searches for that ID too.",
        runs=(
            Run(label="plain search: the runbook is not in the top 5", limit=5, brief=True,
                expect_top="incidents/2026-02-14-checkout-outage.md",
                expect_absent=("runbooks/rotate-api-keys.md",)),
            Run(label="with the read loop: the runbook is found", flags="--read", read=True, limit=5,
                brief=True, highlight="runbooks/rotate-api-keys.md",
                expect_top="incidents/2026-02-14-checkout-outage.md",
                expect_in=("runbooks/rotate-api-keys.md",)),
        ),
        takeaway=(
            "The loop looks for ID-like tokens (RB-03, INC-07, ADR-002) in the top three passages "
            "and searches for them once more. It follows IDs only. It does not understand prose."
        ),
    ),
    Example(
        key="filter",
        title="Narrow a question to one kind of document",
        question="what happens when a vendor credential expires?",
        shows="The same question, asked of everything, of the runbooks only and of the incident reports only.",
        runs=(
            Run(label="everything", limit=3, expect_top="runbooks/rotate-api-keys.md",
                expect_in=("incidents/2026-02-14-checkout-outage.md",)),
            Run(label="runbooks only: the procedure", flags="--type runbook", filters={"type": "runbook"},
                limit=2, expect_top="runbooks/rotate-api-keys.md",
                expect_absent=("incidents/2026-02-14-checkout-outage.md",)),
            Run(label="incident reports only: what went wrong last time", flags="--type incident",
                filters={"type": "incident"}, limit=2,
                expect_top="incidents/2026-02-14-checkout-outage.md",
                expect_absent=("runbooks/rotate-api-keys.md",)),
        ),
        takeaway=(
            "'type' is a frontmatter field in each note. Filters also take a path pattern, tags, a "
            "date range and any other frontmatter field."
        ),
    ),
)

# What the demo does not show.  Printed at the end and repeated in the guide.
LIMITS: tuple[str, ...] = (
    "Locus matches words, not meanings. Ask for 'vacation allowance' and nothing comes back, "
    "because the notes say 'annual leave'. An agent using Locus rewords and asks again.",
    "The sample folder has 14 short notes. It shows how Locus behaves. It says nothing about "
    "accuracy on your documents; the benchmark numbers and their caveats are in the README.",
    "Locus returns passages. It does not write an answer. Your agent or you read the passages.",
)


@dataclass
class Hit:
    rank: int
    chunk_id: str
    doc_path: str
    section: str
    score: float
    provenance: str
    text: str
    matched_terms: list[str] = field(default_factory=list)
    narrative: str = ""


@dataclass
class RunResult:
    run: Run
    hits: list[Hit]
    steps: list[str] = field(default_factory=list)

    @property
    def docs(self) -> list[str]:
        return [h.doc_path for h in self.hits]


# ---------------------------------------------------------------------------
# Folder and index
# ---------------------------------------------------------------------------

def prepare(target: str | Path = DEFAULT_DIR, reset: bool = False) -> tuple[Path, Path, bool]:
    """Create (or reuse) the demo folder.  Returns ``(notes_dir, store_dir, created)``.

    A folder is reused only if an earlier run made it (it holds the marker
    file).  Any other non-empty folder is refused, so the demo cannot write
    into a directory it does not own.  ``reset=True`` puts the sample notes
    back as shipped; without it, notes you edited are kept.
    """
    target = Path(target).expanduser()
    notes, store, marker = target / "notes", target / ".locus", target / MARKER
    if target.exists() and not marker.exists() and any(target.iterdir()):
        raise FileExistsError(
            f"{target} exists and was not made by 'locus demo'. "
            "Pick another folder with --dir, or remove it."
        )
    created = not marker.exists()
    if reset and not created:
        shutil.rmtree(notes, ignore_errors=True)
        shutil.rmtree(store, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    if not notes.exists():
        shutil.copytree(NOTES_DIR, notes)
    if ABOUT_FILE.exists():
        shutil.copyfile(ABOUT_FILE, target / "ABOUT.md")
    marker.write_text("Made by `locus demo`. Safe to delete this folder.\n", encoding="utf-8")
    return notes, store, created


def open_engine(notes: str | Path, store: str | Path):
    """Index *notes* into *store* from scratch and return ``(engine, index_result)``."""
    from ..core import LocusEngine

    engine = LocusEngine(store_path=str(store))
    return engine, engine.sync(str(notes))


# ---------------------------------------------------------------------------
# Running an example
# ---------------------------------------------------------------------------

def _section_and_text(content: str, section: str) -> str:
    """Chunk text without its leading heading line, squeezed to one paragraph."""
    lines = [ln.strip() for ln in content.strip().splitlines() if ln.strip()]
    if lines and section and lines[0].lstrip("# ").strip() == section.strip():
        lines = lines[1:]
    return " ".join(lines)


def ask(engine, question: str, run: Run | None = None, **overrides) -> RunResult:
    """Run one retrieval and attach the explanation of every hit.

    ``ask(engine, "any question")`` is a plain search; pass a :class:`Run`
    (or ``filters=``, ``read=``, ``limit=``) for the variations the examples use.
    """
    run = run or Run(label="results", limit=5)
    if overrides:
        run = Run(**{**run.__dict__, **overrides})
    steps: list[str] = []
    if run.read:
        read = engine.retrieve_read(question, limit=run.limit, filters=run.filters)
        chunks = read.chunks
        steps = [f"search {s.step + 1}: {s.query}" for s in read.steps]
    else:
        chunks = engine.retrieve(question, limit=run.limit, filters=run.filters)
    explained = engine.explain_many([c.chunk_id for c in chunks], query=question) if chunks else []
    hits = []
    for i, (c, why) in enumerate(zip(chunks, explained), 1):
        section = why.get("section", "") or ""
        hits.append(Hit(
            rank=i, chunk_id=c.chunk_id, doc_path=c.doc_path, section=section, score=float(c.score),
            provenance=c.provenance, text=_section_and_text(c.content or "", section),
            matched_terms=list(why.get("bm25_matched_terms", [])), narrative=why.get("narrative", ""),
        ))
    return RunResult(run=run, hits=hits, steps=steps)


def run_example(engine, example: Example) -> list[RunResult]:
    return [ask(engine, example.question, run) for run in example.runs]


def check(example: Example, results: list[RunResult]) -> list[str]:
    """Differences between what an example expects and what came back (empty when it holds)."""
    problems = []
    for res in results:
        run, docs = res.run, res.docs
        if run.expect_top and (not docs or docs[0] != run.expect_top):
            problems.append(f"{example.key} / {run.label}: expected {run.expect_top} first, got {docs[:1]}")
        for doc in run.expect_in:
            if doc not in docs:
                problems.append(f"{example.key} / {run.label}: expected {doc} in the results")
        for doc in run.expect_absent:
            if doc in docs:
                problems.append(f"{example.key} / {run.label}: did not expect {doc} in the results")
    return problems


# ---------------------------------------------------------------------------
# Text output
# ---------------------------------------------------------------------------

def cli_name() -> str:
    """How the reader can call Locus again: the installed command, or uvx when it is not on PATH."""
    return "locus" if shutil.which("locus") else "uvx locus-rag"


def _q(text: str | Path) -> str:
    """Quote for a command line the reader may paste into bash, zsh, PowerShell or cmd."""
    text = str(text)
    if re.fullmatch(r"[A-Za-z0-9_./:~\\-]+", text):
        return text
    if not re.search(r'["$`!]', text):
        return f'"{text}"'
    return shlex.quote(text)


def command_for(question: str, run: Run, store: str | Path, cli: str | None = None) -> str:
    parts = [cli or cli_name(), "--store", _q(store), "retrieve", _q(question)]
    if run.limit != 5:
        parts += ["--limit", str(run.limit)]
    if run.flags:
        parts.append(run.flags)
    return " ".join(parts)


def _wrap(text: str, indent: str, width: int = 96) -> list[str]:
    return textwrap.wrap(text, width=width, initial_indent=indent, subsequent_indent=indent) or []


def _clip(text: str, width: int = 170) -> str:
    return text if len(text) <= width else text[: width - 3].rstrip() + "..."


def render_example(number: int, example: Example, results: list[RunResult], store: str | Path,
                   cli: str | None = None) -> str:
    heading = f"{number}. {example.title}"
    out = [heading, "=" * len(heading), f'Question: "{example.question}"', *_wrap(example.shows, ""), ""]
    for res in results:
        run = res.run
        if len(results) > 1:
            out.append(f"-- {run.label}")
        out.append(f"   $ {command_for(example.question, run, store, cli)}")
        for step in res.steps:
            out.append(f"   {step}")
        if not res.hits:
            out.append("   (no results)")
        for h in res.hits:
            where = f"{h.doc_path}  >  {h.section}" if h.section else h.doc_path
            found = run.brief and h.doc_path == run.highlight
            if run.brief:
                out.append(f"   [{h.rank}] {where}{'   <-- found by the second search' if found else ''}")
            else:
                out.append(f"   [{h.rank}] {where}   (score {h.score:.2f}, via {h.provenance})")
            if h.text and (found or not run.brief):
                out += _wrap(_clip(h.text), "       ")
            if h.matched_terms and not run.brief:
                out.append(f"       matched: {', '.join(h.matched_terms)}")
        out.append("")
    if example.explain and results and results[0].hits:
        top = results[0].hits[0]
        out.append(f"   $ {cli or cli_name()} --store {_q(store)} explain {top.chunk_id} "
                   f"--query {_q(example.question)}")
        out += _wrap(top.narrative, "   ")
        out.append("")
    out += _wrap(f"What to notice: {example.takeaway}", "")
    return "\n".join(out)


def run_cli(target: str = DEFAULT_DIR, reset: bool = False, out=None) -> int:
    """The ``locus demo`` command.  Returns the process exit status."""
    out = out or sys.stdout

    def say(text: str = "") -> None:
        print(text, file=out)

    try:
        notes, store, created = prepare(target, reset=reset)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    engine, indexed = open_engine(notes, store)
    cli = cli_name()

    say("Locus demo: search a folder of notes, and see why each result came back")
    say()
    say(f"{'Created' if created else 'Reusing'} {notes.parent}/")
    say(f"  notes/    {indexed.get('files', 0)} sample notes from a made-up company (open them, edit them)")
    say(f"  .locus/   the index: {indexed.get('chunks', 0)} passages")
    say("Nothing leaves your machine. No model is called. Delete the folder when you are done.")
    problems: list[str] = []
    for number, example in enumerate(EXAMPLES, 1):
        results = run_example(engine, example)
        problems += check(example, results)
        say()
        say(render_example(number, example, results, store, cli))
    say()
    say("What this demo does not show")
    say("============================")
    for line in LIMITS:
        say("\n".join(textwrap.wrap(line, width=96, initial_indent="- ", subsequent_indent="  ")))
    say()
    say("Your turn")
    say("=========")
    say("Ask your own question of the sample notes:")
    say(f'   $ {cli} --store {_q(store)} retrieve "who is the final escalation?"')
    say("Edit a note in notes/, then re-index and ask again:")
    say(f"   $ {cli} --store {_q(store)} sync {_q(notes)}")
    say("Give this index to your agent over MCP (Claude Code shown):")
    say(f"   $ claude mcp add locus-demo -- uvx locus-rag mcp --store {_q(store.resolve())}")
    say("Then do the same with a folder of your own:")
    say(f"   $ {cli} --store ~/.locus index ~/notes")
    if problems:
        # The sample notes were edited, or ranking changed: say so instead of teaching a wrong lesson.
        say()
        say("Note: some results above differ from what the examples describe:")
        for p in problems:
            say(f"- {p}")
        say("If you edited the notes, run 'locus demo --reset' to put the samples back.")
    return 0
