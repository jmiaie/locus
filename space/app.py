"""
Locus browser demo (a Gradio app, written for a free Hugging Face Space).

The page searches the 14 sample notes of ``locus demo``. The index is built
once at startup in a temporary folder and is only ever read: visitors cannot
add documents, and searches are not recorded (``retrieve`` writes nothing
unless tracking is asked for, and this page never asks). So the sample
search holds no visitor data.

The same search is also an MCP server (``launch(mcp_server=True)``), so an
agent can connect to ``https://jmiaie-locus-demo.hf.space/gradio_api/mcp/``
and call three read-only tools: ``search_notes``, ``list_notes`` and
``read_note``. They see the same 14 notes and nothing else. The page's own
buttons stay private; only the three functions given to ``gr.api`` are
offered to agents.

A visitor can also try their own files: the "Your own files" tab indexes a
few uploaded text files into a private, throwaway store. Agents get the same
over MCP with ``start_sandbox``, ``add_document``, ``search_sandbox``,
``list_sandbox_documents`` and ``delete_sandbox``. Each sandbox is a folder
whose name is a random id made on the server; a browser holds its handle in
``gr.State`` and an agent holds the id. A sandbox is deleted on request, about
30 minutes after its last use, and at startup. Uploads never touch the sample
index. This is a public server, so the page says not to upload anything
confidential. So that one caller cannot take every slot, a visitor (told
apart by a salted hash of their IP address, never the address itself) holds
at most 5 sandboxes at once, browser and MCP together; starting a sixth
removes that visitor's oldest, unless every one of the five was used in the
last 30 seconds (``LOCUS_DEMO_OWN_GRACE``), in which case the sixth is
refused. On a Space, a caller with no readable public address is still
capped (by session, or together with other unidentified callers). New
sandboxes are also limited across everyone, and each visitor's requests are
limited per minute. ``LOCUS_DEMO_PER_VISITOR`` changes the per-visitor number
(0 turns that one limit off).

The examples are ``locus.demo.EXAMPLES``, the same four the terminal demo
runs. No model is called and nothing is sent anywhere.

Run it locally:  pip install "gradio[mcp]==6.33.0" -r requirements.txt && python app.py
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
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
    """A calendar date written YYYY-MM-DD.  Locus compares dates as text, so other forms that
    Python reads as dates (2026-W25-1, 20260615) are refused rather than filtering wrongly."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _quote(hit) -> str:
    """The passage as a Markdown quote, line by line, so a list in a note stays a list."""
    lines = getattr(hit, "lines", None) or [hit.text or "(heading only)"]
    return "\n".join("> " + ln.lstrip("#").strip() if ln.startswith("#") else "> " + ln for ln in lines)


def _plain(text: str) -> str:
    """Visitor text for display inside a code span: no backticks, no line breaks."""
    return " ".join(text.replace("`", "'").split())


def search(question, as_of, doc_type, read, limit, request: gr.Request = None):
    if not _allow_call(request):
        return TOO_MANY
    question = " ".join((question or "").split())[:MAX_QUERY]
    as_of = (as_of or "").strip()
    if not question:
        return "Type a question first."
    if as_of and not _valid_date(as_of):
        return "Write the date as YYYY-MM-DD, for example 2025-06-01, or leave it empty."
    if doc_type not in TYPES:
        doc_type = "any"
    run = _run_for(question, as_of, doc_type, _yes(read), int(limit))
    with _lock:
        result = demo.ask(ENGINE, question, run)
    command = demo.command_for(question, run, "locus-demo/.locus", cli="locus")
    return _render(result, command)


def _render(result, command: str) -> str:
    """A search result as page Markdown: the command, the read loop's searches, then each hit and why."""
    out = [f"The same search in a terminal:\n\n```bash\n{command}\n```"]
    if result.steps:
        out.append("The read loop ran these searches:\n\n" + "\n".join(f"- `{_plain(s)}`" for s in result.steps))
    if not result.hits:
        out.append(
            "**No results.** Locus matches words (and their stems), plus a short list of "
            "close equivalents. Try words that appear in the notes, or remove a filter."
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


def show_note(path, request: gr.Request = None):
    if not _allow_call(request):
        return TOO_MANY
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
    question: str, in_force_on: str = "", doc_type: str = "", follow_ids: bool = False, limit: int = 5,
    request: gr.Request = None,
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
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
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
    run = _run_for(question, in_force_on, doc_type, _yes(follow_ids), limit)
    with _lock:
        result = demo.ask(ENGINE, question, run)
    return json.dumps(_result_json(question, run, result), ensure_ascii=False)


def _result_json(question: str, run, result) -> dict:
    """A search result as plain data for an agent."""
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
            "No results. Locus matches words and their stems, plus a short list of "
            "close equivalents. Try words that appear in the notes, or drop a filter."
        )
    return out


def list_notes(request: gr.Request = None) -> str:
    """List the 14 sample notes that search_notes searches: each note's path, kind of document (type) and title. Pass a path to read_note to read the whole note.

    Returns:
        A JSON list of {"path", "type", "title"} objects.
    """
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
    return json.dumps(NOTE_INDEX, ensure_ascii=False)


def read_note(path: str, request: gr.Request = None) -> str:
    """Read one whole sample note, frontmatter included, by the path that list_notes or search_notes gives (for example "runbooks/deploy.md"). Only the 14 sample notes can be read.

    Args:
        path: The note's path inside the notes folder, for example "runbooks/deploy.md".

    Returns:
        JSON with "path" and "text" (the Markdown file as written).
    """
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
    path = (path or "").strip()
    if path not in NOTE_PATHS:
        raise gr.Error("Unknown note. Call list_notes for the 14 paths that can be read.")
    return json.dumps({"path": path, "text": (NOTES / path).read_text(encoding="utf-8")}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Your own files: a private, throwaway sandbox per browser session or agent.
# ---------------------------------------------------------------------------

BOX_BASE = Path(os.environ.get("LOCUS_DEMO_DIR", Path(tempfile.gettempdir()) / "locus-space-sandboxes"))
BOX_PREFIX = "sandbox-"
BOX_TTL = 30 * 60  # seconds a sandbox lives after its last use
BOX_SWEEP_EVERY = 5 * 60  # seconds between sweeps
MAX_BOXES = 30  # cpu-basic: beyond this an idle sandbox makes room; if none is idle, new visitors wait
PAGE_RESERVE = 10  # browser visitors may use every slot; agents cannot take the last 10
BOX_BUSY_GRACE = 5 * 60  # a sandbox used this recently is never removed to make room
PER_VISITOR = int(os.environ.get("LOCUS_DEMO_PER_VISITOR", "5"))  # live sandboxes per visitor; 0 = no limit
# Sliding windows. High values in tests; the defaults are what a public Space runs.
REQUESTS_PER_MINUTE = int(os.environ.get("LOCUS_DEMO_REQUEST_RATE", "30"))
UPLOADS_PER_MINUTE = int(os.environ.get("LOCUS_DEMO_UPLOAD_RATE", "10"))
CREATES_PER_MINUTE = int(os.environ.get("LOCUS_DEMO_CREATE_RATE", "20"))
_RATE_WINDOW = 60.0
# A visitor's own sandbox used this recently is not replaced by their next one, so a sandbox that is
# still being set up or searched is never removed from under the call that uses it.
OWN_GRACE = int(os.environ.get("LOCUS_DEMO_OWN_GRACE", "30"))  # seconds
MAX_FILES = 10  # documents per sandbox
MAX_FILE_BYTES = 200_000  # per document
MAX_BOX_BYTES = 1_000_000  # all documents in one sandbox
UPLOAD_TYPES = (".md", ".markdown", ".txt", ".rst", ".adoc", ".html", ".htm")
_SID = re.compile(r"\A[0-9a-f]{32}\Z")
_box_lock = threading.Lock()  # creating, sweeping and deleting sandboxes
_box_locks: dict[str, threading.Lock] = {}  # one call at a time per sandbox
_SALT = os.urandom(16)  # per process, so the visitor keys below mean nothing outside it
_owners: dict[str, str] = {}  # sandbox folder name -> visitor key
_kinds: dict[str, str] = {}  # sandbox folder name -> "page" or "api"
_born: dict[str, int] = {}  # sandbox folder name -> creation order, for mtime ties
_born_seq = 0
_windows: dict[str, deque] = {}
_window_lock = threading.Lock()

BOX_BUSY = "The demo is full right now: every sandbox is in use. Please try again in a few minutes."
API_FULL = (
    "The demo is full for new agent sandboxes right now. Please try again in a few minutes."
)
CREATE_FAST = "Too many new sandboxes at once. Please wait a minute and try again."
TOO_MANY = "Too many requests. Please wait a minute and try again."
VISITOR_FULL = (
    f"You already have {PER_VISITOR} sandboxes, all used in the last {OWN_GRACE} seconds. "
    "Wait a little and try again, or delete one you no longer need."
)
NO_BOX = (
    "No live sandbox has that id. Sandboxes are deleted about 30 minutes after their last use, "
    "when the same caller starts more than 5, and all of them when the server restarts. "
    "Call start_sandbox for a new one."
)
CONFIDENTIAL = (
    "This is a public demo on Hugging Face's servers. Do not upload anything confidential or personal. "
    "Your files are kept only in a private temporary folder for this session and deleted when you press "
    "Delete, or about 30 minutes after you last use them."
)


SAMPLES_DIR = Path(__file__).resolve().parent / "samples"  # invented files for people with none to hand
SAMPLE_QUESTIONS = (
    ("How long do I have to return a bike?", False),
    ("What torque for the stem bolts?", False),
    ("The battery shows a blinking red light", True),  # the read loop follows TKT-118 to the release notes
)


def _sample_items() -> list[tuple[str, bytes]]:
    return [(p.name, p.read_bytes()) for p in sorted(SAMPLES_DIR.iterdir()) if p.suffix in UPLOAD_TYPES]


class BoxBusy(Exception):
    """Every sandbox slot is in recent use."""


class Refused(ValueError):
    """A document or request the sandbox does not take; the message says why."""


# Headers a reverse proxy sets to the visitor's address. Used only when
# X-Forwarded-For has no public hop (Hugging Face's edge sometimes leaves the
# socket peer as a private 10.x address and puts the visitor in one of these).
# A public address already present in X-Forwarded-For always wins, so a caller
# cannot replace it by sending one of these itself.
_PROXY_IP_HEADERS = (
    "cf-connecting-ip",
    "true-client-ip",
    "fly-client-ip",
    "fastly-client-ip",
    "x-real-ip",
    "x-client-ip",
)


def _header(headers, name: str) -> str:
    """One header value, case-insensitive, from a dict, Gradio header object, or Starlette Headers."""
    if not headers:
        return ""
    wanted = name.lower()
    getter = getattr(headers, "get", None)
    if getter is not None:
        for key in (wanted, name):
            try:
                value = getter(key, None)
            except TypeError:
                value = getter(key)
            if value:
                return str(value)
    try:
        pairs = list(headers.items())
    except Exception:
        return ""
    for key, value in pairs:
        if str(key).lower() == wanted and value:
            return str(value)
    return ""


def _parse_ip(token: str):
    """An IP from one proxy hop, or None. Accepts a port, brackets, and IPv4-mapped IPv6."""
    text = (token or "").strip().strip('"').strip("'")
    if not text or text.lower() == "unknown":
        return None
    if text.lower().startswith("for="):
        text = text[4:].strip().strip('"')
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            return None
        text = text[1:end]
    elif text.count(":") == 1 and "." in text:
        host, _, port = text.rpartition(":")
        if port.isdigit():
            text = host
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return address


def _public(address) -> bool:
    if address is None:
        return False
    if address.is_multicast or address.is_unspecified or address.is_reserved or address.is_loopback or address.is_link_local:
        return False
    return bool(address.is_global)


def _bucket(address) -> bytes:
    """IPv4 as itself; IPv6 as its /64, so one host cannot rotate the lower bits."""
    if isinstance(address, ipaddress.IPv6Address):
        return address.packed[:8]
    return address.packed


def _digest(material: bytes) -> str:
    return hashlib.sha256(_SALT + material).hexdigest()[:16]


def _on_space() -> bool:
    return bool(os.environ.get("SPACE_ID"))


def _client_ip(request):
    """The visitor's public address, or None when the request does not carry one.

    The trusted value is the last public hop in ``X-Forwarded-For`` (then the
    socket peer). Hugging Face's proxy appends the address it saw; a caller
    can only forge earlier hops. ``Forwarded`` and single-IP proxy headers are
    consulted only when that chain has no public address.
    """
    if request is None:
        return None
    headers = getattr(request, "headers", None) or {}
    hops = []
    for part in _header(headers, "x-forwarded-for").split(","):
        parsed = _parse_ip(part)
        if parsed is not None:
            hops.append(parsed)
    client = getattr(getattr(request, "client", None), "host", None)
    if client:
        parsed = _parse_ip(str(client))
        if parsed is not None:
            hops.append(parsed)
    for hop in reversed(hops):
        if _public(hop):
            return hop
    forwarded = []
    for segment in _header(headers, "forwarded").split(","):
        for piece in segment.split(";"):
            if piece.strip().lower().startswith("for="):
                parsed = _parse_ip(piece.strip())
                if parsed is not None:
                    forwarded.append(parsed)
    for hop in reversed(forwarded):
        if _public(hop):
            return hop
    for name in _PROXY_IP_HEADERS:
        parsed = _parse_ip(_header(headers, name))
        if _public(parsed):
            return parsed
    return None


def _owner(request) -> str | None:
    """Who is calling: a salted hash of their address, or None when it cannot be told.

    Locally (no public address, and not a Space) there is no key, and the
    per-visitor limit is off. On a Space a missing address does not turn the
    limit off: a page call is keyed by its Gradio session, and a call with
    neither address nor session shares one key with every other such caller.
    """
    if request is not None:
        address = _client_ip(request)
        if address is not None:
            return _digest(_bucket(address))
    if not _on_space():
        return None
    session = getattr(request, "session_hash", None) if request is not None else None
    if session:
        return _digest(b"session\0" + str(session).encode())
    return _digest(b"anonymous")


def _allow_keys(keys: list[tuple[str, int]]) -> bool:
    """True if every sliding-window bucket still has room. A refusal records nothing."""
    now = time.monotonic()
    with _window_lock:
        buckets = []
        for key, limit in keys:
            if limit <= 0:
                continue
            hits = _windows.setdefault(key, deque())
            while hits and now - hits[0] >= _RATE_WINDOW:
                hits.popleft()
            if len(hits) >= limit:
                return False
            buckets.append(hits)
        for hits in buckets:
            hits.append(now)
        if len(_windows) > 4000:
            stale = [key for key, hits in _windows.items() if not hits or now - hits[-1] >= _RATE_WINDOW]
            for key in stale:
                _windows.pop(key, None)
        return True


def _caller_id(request) -> str:
    address = _client_ip(request) if request is not None else None
    if address is not None:
        return _digest(_bucket(address))
    if _on_space():
        return "anon"
    return "local"


def _allow_call(request) -> bool:
    """Per-IP and, when the page sent one, per-session request budget.

    A missing address does not put every session into one bucket: each browser
    session keeps its own. Callers with neither an address nor a session share
    one bucket, which is what stops a script the proxy could not identify.
    """
    keys = []
    address = _client_ip(request) if request is not None else None
    session = getattr(request, "session_hash", None) if request is not None else None
    if address is not None:
        keys.append(("fn:ip:" + _digest(_bucket(address)), REQUESTS_PER_MINUTE))
    if session:
        keys.append(("fn:sess:" + _digest(str(session).encode()), REQUESTS_PER_MINUTE))
    if not keys:
        keys.append(("fn:" + _caller_id(request), REQUESTS_PER_MINUTE))
    return _allow_keys(keys)


def _allow_http(scope_headers, client_host: str | None, upload: bool) -> bool:
    """The same budgets, applied to the raw HTTP request before it enters Gradio's queue."""
    request = type("R", (), {})()
    request.headers = scope_headers
    request.client = type("C", (), {"host": client_host})()
    limit = UPLOADS_PER_MINUTE if upload else REQUESTS_PER_MINUTE
    prefix = "upload" if upload else "http"
    keys = [(f"{prefix}:ip:" + _caller_id(request), limit)]
    if upload:
        keys.append((f"{prefix}:all", max(limit * 3, limit)))
    return _allow_keys(keys)


def _yes(value) -> bool:
    """A yes/no option.  Only true (or the text "true") is yes, so a "false" sent as text is no."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _box_remove(path: Path) -> None:
    """Delete one sandbox folder.  Only ever a direct child of BOX_BASE made by this app."""
    path = Path(path)
    if path.parent == BOX_BASE and path.name.startswith(BOX_PREFIX) and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    _box_locks.pop(path.name[len(BOX_PREFIX) :], None)
    _owners.pop(path.name, None)
    _kinds.pop(path.name, None)
    _born.pop(path.name, None)


def _box_retire(path: Path, idle_for: float | None = None) -> bool:
    """Remove a sandbox unless a call is running in it, or (with *idle_for*) it was used in the
    last *idle_for* seconds.  The age is read again here, just before removing.  True if gone."""
    lock = _box_locks.get(path.name[len(BOX_PREFIX) :])
    if lock is not None and not lock.acquire(blocking=False):
        return False
    try:
        if idle_for is not None:
            try:
                if time.time() - path.stat().st_mtime < idle_for:
                    return False
            except OSError:  # already gone
                pass
        _box_remove(path)
        return True
    finally:
        if lock is not None:
            lock.release()


def _boxes() -> list[Path]:
    """Sandbox folders, least recently used first.  A folder removed meanwhile is skipped."""
    if not BOX_BASE.exists():
        return []
    found = []
    for p in BOX_BASE.iterdir():
        try:
            if p.is_dir() and not p.is_symlink() and p.name.startswith(BOX_PREFIX):
                # mtime can stay identical for folders created in the same tick.
                # The creation counter keeps "oldest" meaning first created.
                found.append((p.stat().st_mtime, _born.get(p.name, 0), p))
        except OSError:
            continue
    found.sort(key=lambda pair: (pair[0], pair[1]))
    return [p for _, _, p in found]


def _box_sweep(everything: bool = False) -> None:
    for p in _boxes():
        if everything:
            _box_remove(p)
        else:
            _box_retire(p, idle_for=BOX_TTL)


def _box_sweep_forever() -> None:
    while True:
        time.sleep(BOX_SWEEP_EVERY)
        try:
            with _box_lock:
                _box_sweep()
        except OSError:
            pass


def _new_box(owner: str | None = None, kind: str = "api") -> Path:
    with _box_lock:
        BOX_BASE.mkdir(parents=True, exist_ok=True)
        _box_sweep()
        boxes = _boxes()
        if owner and PER_VISITOR > 0:
            # This visitor's oldest sandboxes make room for the new one.
            mine = [p for p in boxes if _owners.get(p.name) == owner]
            for p in list(mine):
                if len(mine) < PER_VISITOR:
                    break
                if _box_retire(p, idle_for=OWN_GRACE):
                    mine.remove(p)
                    boxes.remove(p)
            if len(mine) >= PER_VISITOR:  # all in use: refuse rather than go over the limit
                raise BoxBusy(VISITOR_FULL)
        if kind != "page":
            # Agents share every slot except PAGE_RESERVE, which stays available to the page.
            api_boxes = [p for p in boxes if _kinds.get(p.name) != "page"]
            api_cap = max(1, MAX_BOXES - PAGE_RESERVE)
            if len(api_boxes) >= api_cap:
                for p in api_boxes:
                    if _box_retire(p, idle_for=BOX_BUSY_GRACE):
                        boxes.remove(p)
                        break
                else:
                    raise BoxBusy(API_FULL)
        if len(boxes) >= MAX_BOXES:
            for p in boxes:  # the least recently used one that has been idle long enough
                if _box_retire(p, idle_for=BOX_BUSY_GRACE):
                    break
            else:
                raise BoxBusy
        if not _allow_keys([("sandbox-create", CREATES_PER_MINUTE)]):
            raise BoxBusy(CREATE_FAST)
        global _born_seq
        _born_seq += 1
        path = BOX_BASE / f"{BOX_PREFIX}{uuid.uuid4().hex}"
        (path / "docs").mkdir(parents=True)
        _kinds[path.name] = "page" if kind == "page" else "api"
        _born[path.name] = _born_seq
        if owner:
            _owners[path.name] = owner
    return path


def _box_docs(path: Path) -> list[Path]:
    docs = path / "docs"
    return sorted(p for p in docs.iterdir() if p.is_file() and not p.is_symlink()) if docs.is_dir() else []


def _safe_name(name: str) -> str:
    """A plain file name for a document: letters, digits, '.', '-' and '_' only, with an allowed type."""
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(str(name or "")).name).strip(".-_")[:80]
    if not base:
        raise Refused("Give the document a name, for example notes.md.")
    if Path(base).suffix.lower() not in UPLOAD_TYPES:
        if Path(base).suffix:
            raise Refused(
                f"{base}: only text files are taken ({', '.join(UPLOAD_TYPES)}). "
                "PDF and Word files are not: Locus reads text, and the demo has no converter."
            )
        base += ".md"
    return base


def _store(path: Path, items: list[tuple[str, bytes]]) -> list[str]:
    """Check *items* against the limits, write them into the sandbox, and index the sandbox again."""
    current = {p.name: p.stat().st_size for p in _box_docs(path)}
    staged: dict[str, bytes] = {}
    for name, data in items:
        safe = _safe_name(name)
        if len(data) > MAX_FILE_BYTES:
            raise Refused(f"{safe} is {len(data):,} bytes; the limit is {MAX_FILE_BYTES:,} per file.")
        if b"\x00" in data[:8192]:
            raise Refused(f"{safe} looks like a binary file. Only text files are taken.")
        staged[safe] = data
    names = set(current) | set(staged)
    if len(names) > MAX_FILES:
        raise Refused(f"A sandbox holds at most {MAX_FILES} files. Delete it to start over.")
    total = sum(v for k, v in current.items() if k not in staged) + sum(len(v) for v in staged.values())
    if total > MAX_BOX_BYTES:
        raise Refused(f"A sandbox holds at most {MAX_BOX_BYTES:,} bytes in all. Delete it to start over.")
    before = {k: (path / "docs" / k).read_bytes() for k in staged if k in current}
    for safe, data in staged.items():
        (path / "docs" / safe).write_text(data.decode("utf-8", errors="replace"), encoding="utf-8")
    try:
        # Index from scratch (at most 10 small files) with Locus's default file set, not just Markdown.
        _box_engine(path).sync(str(path / "docs"))
    except Exception as exc:  # put the sandbox back as it was, so one bad file cannot break it
        for safe in staged:
            if safe in before:
                (path / "docs" / safe).write_bytes(before[safe])
            else:
                (path / "docs" / safe).unlink(missing_ok=True)
        _box_engine(path).sync(str(path / "docs"))
        names = ", ".join(sorted(staged))
        raise Refused(f"Locus could not index {names} ({type(exc).__name__}). Nothing was added.") from None
    return sorted(staged)


def _box_engine(path: Path):
    from locus.core import LocusEngine
    from locus.memory.chunker import normalize_chunking

    return LocusEngine(
        store_path=str(path / ".locus"), retrieval_mode="bm25", analyzer="porter+english",
        chunking=normalize_chunking(None),
    )


def _box_search(path: Path, question: str, follow_ids: bool, limit: int):
    if not _box_docs(path):
        raise Refused("This sandbox has no documents yet. Add a file first.")
    run = _run_for(question, "", "any", _yes(follow_ids), limit)
    return run, demo.ask(_box_engine(path), question, run)


# Browser side.  The session holds {"path": ...}; Gradio drops it about 30 minutes after last use.


def _box_drop(session: dict | None) -> None:
    if session and session.get("path"):
        with _box_lock:
            _box_remove(Path(session["path"]))


def _box_open(session: dict | None, create: bool, owner: str | None = None, kind: str = "page") -> tuple[dict | None, Path | None]:
    path = Path(session["path"]) if session and session.get("path") else None
    if path is None or not path.is_dir():
        if not create:
            return None, None
        path = _new_box(owner, kind=kind)
        session = {"path": str(path)}
    os.utime(path)  # mark it as in use for the sweep
    return session, path


def _doc_list(path: Path | None) -> str:
    docs = _box_docs(path) if path else []
    if not docs:
        return "No files in your sandbox."
    used = sum(p.stat().st_size for p in docs)
    names = ", ".join(f"`{_plain(p.name)}`" for p in docs)
    return f"In your sandbox ({len(docs)} of {MAX_FILES} files, {used:,} of {MAX_BOX_BYTES:,} bytes): {names}"


def upload_files(session, files, request: gr.Request = None):
    if not _allow_call(request):
        return session, TOO_MANY
    files = [f for f in (files or []) if f]
    if not files:
        return session, "Choose one or more text files first."
    items = []
    for f in files:
        fpath = Path(getattr(f, "name", f))
        try:
            if fpath.stat().st_size > MAX_FILE_BYTES:
                return session, f"{_plain(fpath.name)} is too large: the limit is {MAX_FILE_BYTES:,} bytes per file."
            items.append((fpath.name, fpath.read_bytes()))
        except OSError:
            return session, "A file could not be read. Please try again."
        finally:
            try:
                fpath.unlink()  # Gradio's copy of the upload; the sandbox keeps its own
            except OSError:
                pass
    try:
        session, path = _box_open(session, create=True, owner=_owner(request))
        with _box_locks.setdefault(path.name[len(BOX_PREFIX) :], threading.Lock()):
            added = _store(path, items)
    except BoxBusy as exc:
        return session, str(exc) or BOX_BUSY
    except Refused as exc:
        return session, f"Not added: {_plain(str(exc))}"
    names = ", ".join(f"`{_plain(n)}`" for n in added)
    return session, f"Indexed {names}. Now ask a question about them.\n\n{_doc_list(path)}"


def load_samples(session, request: gr.Request = None):
    """Copy the invented sample files into this visitor's own sandbox, under the same rules as an upload."""
    if not _allow_call(request):
        return session, TOO_MANY
    try:
        session, path = _box_open(session, create=True, owner=_owner(request))
        with _box_locks.setdefault(path.name[len(BOX_PREFIX) :], threading.Lock()):
            added = _store(path, _sample_items())
    except BoxBusy as exc:
        return session, str(exc) or BOX_BUSY
    except Refused as exc:
        return session, f"Not added: {_plain(str(exc))}"
    names = ", ".join(f"`{_plain(n)}`" for n in added)
    return session, f"Added the sample files {names}. Try one of the questions below.\n\n{_doc_list(path)}"


def ask_sample(i: int):
    question, follow = SAMPLE_QUESTIONS[i]
    return question, follow


def search_own(session, question, read, request: gr.Request = None):
    if not _allow_call(request):
        return session, TOO_MANY
    question = " ".join((question or "").split())[:MAX_QUERY]
    if not question:
        return session, "Type a question first."
    session, path = _box_open(session, create=False)
    if path is None:
        return session, "Add a file first. Your sandbox is empty or has expired."
    try:
        with _box_locks.setdefault(path.name[len(BOX_PREFIX) :], threading.Lock()):
            run, result = _box_search(path, question, _yes(read), 5)
    except Refused as exc:
        return session, _plain(str(exc))
    command = demo.command_for(question, run, "your-folder/.locus", cli="locus")
    return session, _render(result, command)


def delete_own(session, request: gr.Request = None):
    if not _allow_call(request):
        return session, TOO_MANY
    _box_drop(session)
    return None, "Your files and their index are deleted."


# Agent side: the same sandbox, named by the id start_sandbox returns (Gradio's MCP server keeps no session).


def _box_for(sandbox_id: str | None) -> tuple[str, Path]:
    sid = (sandbox_id or "").strip().lower()
    if not _SID.match(sid):
        raise gr.Error("sandbox_id must be the 32-character id that start_sandbox returned.")
    path = BOX_BASE / f"{BOX_PREFIX}{sid}"
    if not path.is_dir() or path.is_symlink():
        raise gr.Error(NO_BOX)
    return sid, path


def start_sandbox(with_samples: bool = False, request: gr.Request = None) -> str:
    """Start a private, throwaway sandbox for your own documents, and return its sandbox_id. Pass the id to add_document, search_sandbox, list_sandbox_documents and delete_sandbox. Nobody else can see it. It takes up to 10 text documents (Markdown, plain text, reStructuredText, AsciiDoc or HTML; not PDF), 200,000 bytes each and 1,000,000 in all, and is deleted about 30 minutes after its last use or at once with delete_sandbox. One caller holds at most 5 sandboxes; starting another removes that caller's oldest. This is a public demo on Hugging Face's servers: do not add confidential or personal documents.

    Args:
        with_samples: If true, the sandbox starts with four short invented documents about a made-up bike shop (a returns policy, a support FAQ, a setup guide and firmware release notes), so you can try search_sandbox at once, for example with "how long do I have to return a bike".

    Returns:
        JSON with "sandbox_id", the limits, and "documents" (the sample names, or an empty list).
    """
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
    try:
        path = _new_box(_owner(request), kind="api")
    except BoxBusy as exc:
        raise gr.Error(str(exc) or BOX_BUSY) from None
    added: list[str] = []
    if _yes(with_samples):
        try:
            added = _store(path, _sample_items())
        except Refused as exc:
            with _box_lock:
                _box_remove(path)
            raise gr.Error(str(exc)) from None
    return json.dumps(
        {
            "sandbox_id": path.name[len(BOX_PREFIX) :],
            "documents": added,
            "limits": {
                "deleted_after_idle_minutes": BOX_TTL // 60,
                "max_documents": MAX_FILES,
                "max_bytes_per_document": MAX_FILE_BYTES,
                "max_bytes_in_all": MAX_BOX_BYTES,
                "max_sandboxes_per_caller": PER_VISITOR or None,
                "types": list(UPLOAD_TYPES),
            },
            "warning": "Public demo: do not add confidential or personal documents.",
        }
    )


def add_document(sandbox_id: str, name: str, text: str, request: gr.Request = None) -> str:
    """Add one text document to your sandbox and index it, so search_sandbox finds it at once. A document with the same name replaces the earlier one. Do not add confidential or personal documents: this is a public demo.

    Args:
        sandbox_id: The id that start_sandbox returned.
        name: A file name with its type, for example "meeting-notes.md" or "policy.txt". Markdown, .txt, .rst, .adoc and .html are taken; a name without a type is saved as Markdown.
        text: The document's text, at most 200,000 bytes.

    Returns:
        JSON with the stored name and the documents now in the sandbox.
    """
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
    sid, path = _box_for(sandbox_id)
    with _box_locks.setdefault(sid, threading.Lock()):
        os.utime(path)
        try:
            added = _store(path, [(name, (text or "").encode("utf-8"))])
        except Refused as exc:
            raise gr.Error(str(exc)) from None
        docs = [p.name for p in _box_docs(path)]
    return json.dumps({"stored_as": added[0], "documents": docs}, ensure_ascii=False)


def search_sandbox(
    sandbox_id: str, question: str, follow_ids: bool = False, limit: int = 5, request: gr.Request = None,
) -> str:
    """Search the documents in your sandbox with Locus and say why each result matched, as search_notes does for the sample notes. Keyword search (BM25 with stemming), not semantic.

    Args:
        sandbox_id: The id that start_sandbox returned.
        question: What to look for, in plain words. At most 300 characters.
        follow_ids: If true, run Locus's read loop, which searches again for IDs named in the top passages.
        limit: How many results to return, 1 to 8.

    Returns:
        JSON with "results" (each with rank, path, section, passage, matched_terms and why) and "read_loop_searches".
    """
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
    sid, path = _box_for(sandbox_id)
    question = " ".join((question or "").split())[:MAX_QUERY]
    if not question:
        raise gr.Error("question is empty. Give a few words to search for.")
    try:
        limit = max(1, min(8, int(limit)))
    except (TypeError, ValueError):
        limit = 5
    with _box_locks.setdefault(sid, threading.Lock()):
        os.utime(path)
        try:
            run, result = _box_search(path, question, _yes(follow_ids), limit)
        except Refused as exc:
            raise gr.Error(str(exc)) from None
    return json.dumps(_result_json(question, run, result), ensure_ascii=False)


def list_sandbox_documents(sandbox_id: str, request: gr.Request = None) -> str:
    """List the documents in your sandbox with their sizes in bytes.

    Args:
        sandbox_id: The id that start_sandbox returned.

    Returns:
        JSON with "documents", each with name and bytes.
    """
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
    sid, path = _box_for(sandbox_id)
    os.utime(path)
    docs = [{"name": p.name, "bytes": p.stat().st_size} for p in _box_docs(path)]
    return json.dumps({"documents": docs, "max_documents": MAX_FILES}, ensure_ascii=False)


def delete_sandbox(sandbox_id: str, request: gr.Request = None) -> str:
    """Delete your sandbox, its documents and their index now, instead of waiting for the 30-minute cleanup. The id stops working.

    Args:
        sandbox_id: The id that start_sandbox returned.

    Returns:
        JSON saying it was deleted.
    """
    if not _allow_call(request):
        raise gr.Error(TOO_MANY)
    sid, path = _box_for(sandbox_id)
    with _box_locks.setdefault(sid, threading.Lock()), _box_lock:
        _box_remove(path)
    return json.dumps({"deleted": True})


SANDBOX_TOOLS = (start_sandbox, add_document, search_sandbox, list_sandbox_documents, delete_sandbox)


INTRO = f"""
# Locus demo: search a folder of notes, and see why each result came back

[Locus](https://github.com/jmiaie/locus) is explainable search over your own documents, for you or
for an AI agent. This page runs Locus over {INDEXED.get("files", 0)} sample notes from a
made-up company (a handbook, runbooks, decision records, an incident report and meeting notes).
No model is called: results come from a keyword index, and every result says why it is there.

Pick one of the four examples, or type your own question. The index is read-only and your
searches are not stored. This is a public demo server, so please do not type anything private.

You can also try **your own files** on the "Your own files" tab: a few text files, kept in a private
temporary folder and deleted when you finish or after 30 minutes. Do not upload anything confidential.

**For agents:** this page is also an MCP server, with the same search over the sample notes and a
private sandbox for documents of your own. See "Connect an agent" at the bottom of the page.
"""

OUTRO = (
    """
### What this demo does not show

"""
    + "\n".join(f"- {line}" for line in demo.LIMITS)
    + """

### Connect an agent (MCP)

This page is also an MCP server, at `https://jmiaie-locus-demo.hf.space/gradio_api/mcp/` (streamable
HTTP). Three read-only tools search the same 14 notes: `search_notes`, `list_notes` and `read_note`.
Five more give an agent a private sandbox for documents of its own: `start_sandbox` returns an id,
and `add_document`, `search_sandbox`, `list_sandbox_documents` and `delete_sandbox` take it.
`start_sandbox(with_samples=true)` starts it with the four sample files from the "Your own files" tab. A
sandbox has the same limits as the "Your own files" tab. On the Space the tool names start with
`locus_demo_`. For Claude Code:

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
    # delete_cache: Gradio's own copies of uploads are removed within about 30 minutes as well.
    with gr.Blocks(title="Locus demo", analytics_enabled=False, delete_cache=(300, BOX_TTL)) as page:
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
            with gr.Tab("Your own files"):
                gr.Markdown(
                    f"**{CONFIDENTIAL}**\n\n"
                    f"Up to {MAX_FILES} text files ({', '.join(UPLOAD_TYPES)}), {MAX_FILE_BYTES // 1000} KB each "
                    f"and {MAX_BOX_BYTES // 1_000_000} MB in all. PDF and Word files are not taken: Locus reads text."
                )
                uploads = gr.File(
                    label="Text files", file_count="multiple", file_types=list(UPLOAD_TYPES), type="filepath"
                )
                with gr.Row():
                    upload_btn = gr.Button("Index my files", variant="primary")
                    samples_btn = gr.Button("Use sample files")
                gr.Markdown(
                    "No files to hand? **Use sample files** adds four short invented documents about a made-up "
                    "bike shop to your sandbox: a returns policy (Markdown), a support FAQ (plain text), a setup "
                    "guide (reStructuredText) and firmware release notes (HTML). Download them: "
                    + " · ".join(f"[{p.name}](/gradio_api/file={p})" for p in sorted(SAMPLES_DIR.iterdir()))
                )
                upload_out = gr.Markdown()
                with gr.Row():
                    sample_qs = [gr.Button(q, size="sm") for q, _ in SAMPLE_QUESTIONS]
                own_question = gr.Textbox(label="Ask your files", max_length=MAX_QUERY)
                own_read = gr.Checkbox(label="Follow IDs found in the top results (read loop)", value=False)
                own_btn = gr.Button("Search my files")
                own_results = gr.Markdown()
                delete_btn = gr.Button("Delete my files now", variant="stop")
            with gr.Tab("The sample notes"):
                gr.Markdown("The folder Locus indexed. Each note is a plain Markdown file with a few lines of frontmatter.")
                picker = gr.Dropdown(NOTE_PATHS, value=NOTE_PATHS[0], label="Note")
                note_text = gr.Markdown(show_note(NOTE_PATHS[0]))
        gr.Markdown(OUTRO)

        inputs = [question, as_of, doc_type, read, limit]
        go.click(search, inputs, results, concurrency_limit=2, **quiet)
        question.submit(search, inputs, results, concurrency_limit=2, **quiet)
        for button, key in buttons:
            button.click(
                lambda k=key: load_example(k), None, [question, as_of, doc_type, read, about, results], **quiet
            )
        picker.change(show_note, picker, note_text, **quiet)

        own = gr.State(None, time_to_live=BOX_TTL, delete_callback=_box_drop)
        upload_btn.click(upload_files, [own, uploads], [own, upload_out], **quiet)
        samples_btn.click(load_samples, [own], [own, upload_out], **quiet)
        for i, button in enumerate(sample_qs):
            button.click(lambda i=i: ask_sample(i), None, [own_question, own_read], **quiet).then(
                search_own, [own, own_question, own_read], [own, own_results], **quiet
            )
        own_btn.click(search_own, [own, own_question, own_read], [own, own_results], concurrency_limit=2, **quiet)
        own_question.submit(search_own, [own, own_question, own_read], [own, own_results], concurrency_limit=2, **quiet)
        delete_btn.click(delete_own, [own], [own, upload_out], **quiet)

        # The agent tools.  They are the only public endpoints, so they are the MCP server's only tools.
        # The buttons' endpoints are private (not listed), but a client that copies what the page
        # sends can still call them, as with any Gradio page; they get the same limits.
        for fn in (search_notes, list_notes, read_note, *SANDBOX_TOOLS):
            gr.api(fn, api_name=fn.__name__)
    page.queue(max_size=32, default_concurrency_limit=4)
    return page


class _DemoGate:
    """Stop a flood before it enters Gradio's queue or the upload route.

    Pure ASGI: it does not read the body and does not wrap the response, so
    server-sent events keep streaming. Upload POSTs have their own, tighter
    budget. Queue, call, run and MCP POSTs share the request budget. Gradio's
    own loopback ``/queue/join`` for an MCP tool call is not charged again.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("method") == "POST":
            path = scope.get("path") or ""
            if _http_limited(path):
                headers: dict[str, str] = {}
                for key, value in scope.get("headers") or []:
                    name = key.decode("latin-1").lower()
                    text = value.decode("latin-1")
                    headers[name] = headers[name] + ", " + text if name in headers else text
                client = scope.get("client")
                host = client[0] if client else None
                upload = path.rstrip("/").endswith("/upload")
                # Gradio's MCP server posts to the queue from 127.0.0.1 with
                # x-gradio-user: mcp and the visitor's X-Forwarded-For. The
                # tool call was already charged at /mcp/, so this hop is free.
                # The header only counts from a loopback peer, so it cannot be forged.
                if _mcp_internal_queue_join(path, headers, host):
                    await self.app(scope, receive, send)
                    return
                if not _allow_http(headers, host, upload):
                    detail = "Too many uploads. Please wait a minute and try again." if upload else TOO_MANY
                    body = json.dumps({"detail": detail}).encode()
                    await send({
                        "type": "http.response.start",
                        "status": 429,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                        ],
                    })
                    await send({"type": "http.response.body", "body": body})
                    return
        await self.app(scope, receive, send)


def _loopback_peer(host: str | None) -> bool:
    """True for the socket peer Gradio uses when it calls itself (127.0.0.1 or ::1)."""
    if not host:
        return False
    text = str(host).strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return bool(address.is_loopback)


def _mcp_internal_queue_join(path: str, headers: dict, host: str | None) -> bool:
    """The queue hop Gradio makes for an MCP tool call, not an outside request.

    Both checks are required. An outside caller can send ``x-gradio-user: mcp``
    but cannot make the socket peer loopback, so the header alone does not skip
    the limit.
    """
    if not path.rstrip("/").endswith("/queue/join"):
        return False
    if (headers.get("x-gradio-user") or "").strip().lower() != "mcp":
        return False
    return _loopback_peer(host)


def _http_limited(path: str) -> bool:
    bare = path.rstrip("/")
    return (
        bare.endswith("/upload")
        or bare.endswith("/queue/join")
        or "/call/" in bare
        or "/run/" in bare
        or bare.endswith("/mcp")
        or "/mcp/" in bare
    )


_box_sweep(everything=True)  # a restarted server starts with no sandboxes left over
threading.Thread(target=_box_sweep_forever, daemon=True, name="sandbox-sweep").start()
app = build()

if __name__ == "__main__":
    # A Space turns Gradio's server-side rendering on.  With it this page came up blank on the
    # Space (Gradio 6.33.0), so the page is rendered in the browser instead.
    # mcp_server=True serves the gr.api functions above as MCP tools at /gradio_api/mcp/.
    # allowed_paths: the sample files are offered for download from where they sit.
    from starlette.middleware import Middleware

    app.launch(
        ssr_mode=False,
        mcp_server=True,
        max_file_size=f"{MAX_FILE_BYTES // 1000}kb",
        allowed_paths=[str(SAMPLES_DIR)],
        app_kwargs={"middleware": [Middleware(_DemoGate)]},
    )
