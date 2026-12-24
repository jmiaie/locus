"""
Metadata filters for retrieval: restrict results by source path, document
type, tags, dates (range or point-in-time) and arbitrary frontmatter fields.

Filters act on the *document* a chunk belongs to (its path and frontmatter)
and are applied after ranking, so they never change the BM25 scores of the
chunks that pass.  :meth:`LocusEngine.retrieve` deepens the candidate pool
until ``limit`` matching chunks are found or the matches are exhausted, so a
filter never returns fewer results than exist.

Accepted as a :class:`MetadataFilter` or a plain dict (the MCP / JSON form)::

    {
      "path": "specs/**" | ["specs/*", "rfis/*"],   # glob(s) on doc_path, any
      "exclude_path": "archive/**",                  # glob(s), none
      "type": "spec" | ["spec", "rfi"],              # frontmatter `type`, any (case-insensitive)
      "tags": ["concrete", "mri"],                   # doc has ALL of these tags
      "tags_any": ["roofing", "sprinkler"],          # doc has ANY of these tags
      "date_from": "2026-03-01", "date_to": "2026-06-30",   # frontmatter `date` (inclusive)
      "as_of": "2026-04-01",      # in force on that date: effective/date <= as_of and not
                                  # superseded (frontmatter `supersedes`) by then
      "meta": {"status": "Closed",                   # equality (case-insensitive string compare)
               "revision": {"gte": 1},               # ops: eq ne in nin gt gte lt lte contains exists
               "spec_section": {"in": ["03 30 00", "07 54 23"]}}
    }

Dates compare as ISO-8601 strings (``YYYY-MM-DD``).  A document without the
field a date bound needs does not match that bound.  Pure standard library,
deterministic.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any, Callable, Iterable, Mapping, Optional

__all__ = ["MetadataFilter", "match_tags", "parse_tags", "split_tags", "display_tags", "frontmatter_get", "META_OPS"]

META_OPS = ("eq", "ne", "in", "nin", "gt", "gte", "lt", "lte", "contains", "exists")
_KEYS = {"path", "exclude_path", "type", "tags", "tags_any", "date_from", "date_to", "as_of", "meta"}
_DATE = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?")


def _tuple(v: Any) -> tuple[str, ...]:
    if v is None or v == "":
        return ()
    if isinstance(v, str):
        return (v,)
    return tuple(str(x) for x in v)


def frontmatter_get(fm: Mapping[str, Any] | None, key: str, default: Any = None) -> Any:
    """Frontmatter value for *key*, matching the key case-insensitively."""
    if not fm:
        return default
    if key in fm:
        return fm[key]
    want = key.lower()
    for k, v in fm.items():
        if str(k).lower() == want:
            return v
    return default





def _scan_comma_items(text: str) -> list[tuple[str, bool]]:
    """Split on commas that are not inside quotes.

    Returns ``(item, quoted)`` pairs.  A quote opens a quoted item only at
    the start of an item, so the apostrophe in ``don't`` is ordinary text.
    A quoted item keeps its quotes, so later steps can tell it is one tag
    even when it holds a space, a '#' or a comma.
    """
    items: list[tuple[str, bool]] = []
    buf: list[str] = []
    quoted = False
    quote = ""
    item_start = True
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if item_start and ch.isspace():
            i += 1
            continue
        if item_start and ch in '"\'':
            quote = ch
            quoted = True
        item_start = False
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(depth - 1, 0)
        if ch == "," and depth == 0:
            items.append(("".join(buf).strip(), quoted))
            buf = []
            quoted = False
            item_start = True
            i += 1
            continue
        buf.append(ch)
        i += 1
    items.append(("".join(buf).strip(), quoted))
    return [(x, q) for x, q in items if x]








def _quoted_scalar(text: str) -> bool:
    """True when *text* is one quoted scalar, "bar baz" or 'bar baz'."""
    if len(text) < 2 or text[0] not in ("'", '"') or text[-1] != text[0]:
        return False
    inner = text[1:-1]
    if text[0] == "'":
        # In single quotes '' is one quote; any other ' ends the scalar.
        return "'" not in inner.replace("''", "")
    i = 0
    while i < len(inner):
        if inner[i] == chr(92):
            i += 2
            continue
        if inner[i] == '"':
            return False
        i += 1
    return True


# One item of a tag value: (tag, kind).  kind is "plain", "quoted" (a quoted
# item or quoted scalar, kept as one tag) or "hash" (written as a hash tag,
# #foo).  A plain item is also matched by its space-separated words, as
# older versions matched them; a quoted item is not.
_Item = tuple[str, str]

_HASH_RUN = re.compile(r"#[^\s#]+(?:\s+#[^\s#]+)*")


def _unquote_item(item: str) -> str:
    t = item.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        t = t[1:-1].strip()
    return t


def _value_item(text: str, quoted: bool) -> list[_Item]:
    """Read one item of a tag value (quotes still on a quoted item)."""
    t = text.strip()
    if not t:
        return []
    if quoted or _quoted_scalar(t):
        inner = _unquote_item(t)
        was_hash = inner.startswith("#")
        if not inner:
            return []
        if _HASH_RUN.fullmatch(inner):
            # A quoted run of hash tags, "#foo #bar", is those hash tags.
            return [(w.lstrip("#"), "hash") for w in inner.split()]
        inner = inner.lstrip("#").strip()
        # Quoted "#foo bar": one tag "foo bar", also matched by its words,
        # as 1.7.0 matched it.
        return [(inner, "plain" if " " in inner and was_hash else "quoted")] if inner else []
    if t.startswith("#") and len(t) > 1 and not t[1].isspace():
        return [(t.lstrip("#").strip(), "hash")] if t.lstrip("#").strip() else []
    return [(t, "plain")]


def _stored_list_item(part: Any) -> list[_Item]:
    """Read one item of a stored tag list.  The item is already one tag, so it
    is not split again as raw text ("[draft]" and "[a, b]" stay whole).

    Quoted items are stored with their quotes.
    """
    if isinstance(part, (list, tuple, set)):
        return _tag_items(part)
    t = str(part).strip()
    if not t:
        return []
    if _quoted_scalar(t):
        return _value_item(t, True)
    if t.startswith("#") and len(t) > 1 and not t[1].isspace():
        words = t.split()
        if len(words) > 1 and all(w.startswith("#") for w in words):
            return [(w.lstrip("#"), "hash") for w in words if w.lstrip("#")]
        inner = t.lstrip("#").strip()
        return [(inner, "hash")] if inner else []
    if t.startswith("[") and t.endswith("]"):
        # "[draft]" or "[a, b]": one tag, as stored (a quoted "[a, b]" keeps
        # its quotes and is read above).
        return _legacy_items(t) if "," in t or " " in t[1:-1].strip() else [(t, "quoted")]
    # An unquoted item is one tag, and is also matched by its words, as 1.7.0 did.
    return [(t, "plain")]


def _legacy_comment_at(text: str, i: int, depth: int, item_start: bool) -> bool:
    """True when the '#' at *i* starts a comment in tags stored as raw text."""
    if i > 0 and text[i - 1] not in " 	" and not (text[i - 1] == "]" and depth == 0):
        return False
    # A hash-style tag inside a list is not a comment.
    return not (depth > 0 and item_start and i + 1 < len(text) and not text[i + 1].isspace())


def _strip_legacy_comment(text: str) -> str:
    """Drop a trailing comment from tags an older version stored as written.

    Inline lists lose a comment after the list, with or without a space
    ([a, b]#note).  Other comma-separated or hash-style values lose a comment
    that starts with '#' after whitespace.  Plain scalars keep theirs, as the
    frontmatter reader does.  Quotes open only at the start of an item.
    """
    quote = ""
    depth = 0
    item_start = True
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = ""
            continue
        if item_start and ch.isspace():
            continue
        if ch in "'\"" and item_start:
            quote = ch
            item_start = False
            continue
        if ch == "#" and _legacy_comment_at(text, i, depth, item_start):
            after_close = i > 0 and text[:i].rstrip().endswith("]") and text.startswith("[")
            spaced = i + 1 >= len(text) or text[i + 1].isspace()
            is_list = text.startswith("[") or "," in text[:i]
            if after_close or (spaced and is_list):
                return text[:i].rstrip()
        if ch == "[":
            depth += 1
            item_start = True
        elif ch == "]":
            depth = max(depth - 1, 0)
            item_start = False
        elif ch == ",":
            item_start = True
        elif not ch.isspace():
            item_start = False
    return text


def _legacy_flow_whole(text: str) -> bool:
    """True when *text* is one inline list and nothing after its closing ']'."""
    depth = 0
    quote = ""
    item_start = True
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = ""
            continue
        if item_start and ch.isspace():
            continue
        if ch in "'\"" and item_start:
            quote = ch
            item_start = False
            continue
        if ch == "[":
            depth += 1
            item_start = True
        elif ch == "]":
            depth -= 1
            item_start = False
            if depth == 0:
                return text[i + 1:].strip() == ""
        elif ch == ",":
            item_start = True
        elif not ch.isspace():
            item_start = False
    return False


def _strip_quoted_comment(text: str) -> str:
    """Drop a comment after a quoted scalar stored as written: "a b" # note -> "a b"."""
    t = text.strip()
    if len(t) < 2 or t[0] not in ("'", '"'):
        return text
    q = t[0]
    i = 1
    end = None
    while i < len(t):
        if q == '"' and t[i] == chr(92):
            i += 2
            continue
        if t[i] == q:
            if q == "'" and t[i + 1:i + 2] == "'":
                i += 2
                continue
            end = i + 1
            break
        i += 1
    if end is None or end >= len(t):
        return text
    rest = t[end:]
    if rest.startswith("#") or (rest[0].isspace() and rest.lstrip().startswith("#")):
        return t[:end]
    return text


def _legacy_items(text: str) -> list[_Item]:
    """Read tags stored as raw text by an older version, or written as a
    filter value."""
    text = _strip_quoted_comment(text.strip()).strip()
    if not text or text == "[]":
        return []
    if _quoted_scalar(text):
        return _value_item(text, True)
    text = _strip_legacy_comment(text)
    if text.startswith("[") and text.endswith("]") and _legacy_flow_whole(text):
        scanned = _scan_comma_items(text[1:-1])
    elif text.startswith("[") and "," in text and "]" not in text:
        # An inline list stored without its closing bracket: a list that is
        # never closed, or a multi-line list, as older versions stored it
        # (only the first line, for example "[ops,").  Read the items written.
        scanned = _scan_comma_items(text[1:])
    elif "," in text:
        scanned = _scan_comma_items(text)
    else:
        out: list[_Item] = []
        for w in text.split():
            out.extend(_value_item(w, False))
        return out
    out = []
    for item, quoted in scanned:
        if not quoted and "#" in item:
            # ``a, b #c`` is a comma list whose second item still carries a hash tag.
            words = item.split()
            if len(words) > 1:
                for w in words:
                    out.extend(_value_item(w, False))
                continue
        out.extend(_value_item(item, quoted))
    return out


def _nested_single_item(part: Any) -> list[_Item]:
    """Inner tags of the only item of a stored list written as [[foo]].

    The outer list brackets are gone when the list is stored, so [[foo]] is
    stored as the one item "[foo]" ([[[foo]]] as "[[foo]]").  1.7.0 dropped
    every outer bracket, so it matched foo.  Only a list with one item is
    read this way: [[foo], ops] did not match foo on 1.7.0.
    """
    if not isinstance(part, str):
        return []
    t = part.strip()
    out: list[_Item] = []
    while len(t) >= 2 and t[0] == "[" and t[-1] == "]" and not _quoted_scalar(t):
        t = t[1:-1].strip()
        out.extend(_stored_list_item(t) if t.startswith("[") else _value_item(t, False))
    return out


def _tag_items(raw: Any) -> list[_Item]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, (list, tuple, set)):
        out: list[_Item] = []
        for part in raw:
            out.extend(_stored_list_item(part))
        if len(raw) == 1:
            out.extend(_nested_single_item(next(iter(raw))))
        return out
    return _legacy_items(str(raw))


def _dedupe(tags: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        key = tag.lower()
        if tag and key not in seen:
            seen.add(key)
            out.append(tag)
    return out


def split_tags(raw: Any) -> list[str]:
    """Frontmatter tags in written order, case kept, quotes and ``#`` removed.

    Accepts a list, a YAML flow list (``[a, b]``, quoted items allowed), a
    comma-separated string (``a, b``, including multi-word tags such as
    ``curtain wall``), or hash / space-separated tags (``#a #b``). Duplicate
    tags (case-insensitive) are dropped.
    """
    return _dedupe(tag for tag, _ in _tag_items(raw))


def display_tags(raw: Any) -> list[str]:
    """Tags as written, for explain and hit metadata.

    A stored list already holds one tag per item, so an item that contains a
    comma (from a quoted list item such as "a, b") is kept whole.  Strings go
    through split_tags.  Filtering is unchanged.
    """
    if isinstance(raw, (list, tuple)):
        out: list[str] = []
        for part in raw:
            if isinstance(part, (list, tuple, set)):
                out.extend(display_tags(part))
            else:
                t = str(part).strip()
                if _quoted_scalar(t):
                    t = _unquote_item(t)
                out.append(t.lstrip("#").strip() if t.startswith("#") else t)
        return _dedupe(out)
    return split_tags(raw)


def _expand(items: list[_Item], keep_comma_whole: bool) -> set[str]:
    out: set[str] = set()
    for tag, kind in items:
        low = tag.lower()
        if "," in tag:
            # A quoted list item such as "a, b" is one tag, but a comma in a
            # filter value means "all of these tags" (--tag "a,b"), and older
            # versions split such items on the comma.  Count the parts, so
            # --tag "a, b" still finds the note.
            parts = {x.strip().lower() for x in tag.split(",") if x.strip()}
            if keep_comma_whole and kind == "quoted":
                parts.add(low)
            out.update(parts)
        else:
            out.add(low)
        if " " in tag and (kind in ("plain", "hash") or (kind == "quoted" and "#" in tag)):
            # A quoted item that holds a '#' ("a # b", "ops # bar") is also matched
            # by its words, as 1.7.0 matched it.  A quoted item without '#' ("bar baz")
            # stays one tag.
            out.update(w.strip(",'\"#").lower() for w in tag.split() if w.strip(",'\"#"))
        bare = low.strip('"\'')
        if kind != "quoted" and bare and bare != low:
            # 1.7.0 dropped quotes at the ends of a tag, so '90s also matched
            # 90s, and rock' also matched rock.
            out.add(bare)
        if kind != "quoted" and low.endswith("#") and low.strip("#"):
            # 1.7.0 dropped '#' at the ends of a tag, so C# also matched c.
            out.add(low.rstrip("#"))
    out.discard("")
    return out


def _v170_tokens(text: str) -> set[str]:
    """Tags as 1.7.0 read them: split on commas and whitespace, quotes, '#'
    and outer brackets removed.  Used for matching only on values stored as
    text by an older version (match_tags), so such a store keeps most of the
    matches 1.7.0 gave.  It does not keep all of them: a filter value with
    spaces is one tag, a bracketed filter value is literal, comment words are
    dropped, and a quoted "bar baz" is one tag once the store is synced."""
    text = text.strip().strip("[]")
    items = [t.strip() for t in re.split(r"[,\s]+", text)]
    out = {t.strip("\"'#").lower() for t in items if t.strip("\"'#")}
    # 1.7.0 split on whitespace only, so a comma-separated item kept a quote
    # at its start or end: ['tis, ops] also matched --tag "'tis" before a sync.
    for t in re.split(r"\s+", text):
        t = t.strip(",#").lower()
        if t and t.strip("\"'#") and (t[0] in "\"'" or t[-1] in "\"'"):
            out.add(t)
    return out


def parse_tags(raw: Any) -> set[str]:
    """Frontmatter tags (``a, b`` / ``[a, b]`` / ``#a #b`` / list) -> lower-case set.

    """
    return _expand(_tag_items(raw), keep_comma_whole=True)


def match_tags(raw: Any) -> set[str]:
    """Tags a stored value matches in tag filters (parse_tags plus 1.7.0 compatibility)."""
    out = parse_tags(raw)
    if isinstance(raw, str):
        text = _strip_quoted_comment(raw.strip()).strip()
        if text and not _quoted_scalar(text):
            # Drop a trailing comment from list-like raw text first, so a
            # comment word is not a tag; then add what 1.7.0 read.
            out |= _v170_tokens(_strip_legacy_comment(text))
    return out


def _wrapped_in_quotes(text: str) -> bool:
    """True when *text* starts and ends with the same quote character.

    A filter value such as "'don't'" is read as the quoted tag don't, even
    though the apostrophe inside makes it invalid YAML.
    """
    return len(text) >= 2 and text[0] in ("'", '"') and text[-1] == text[0]


def _filter_items(value: Any) -> list[_Item]:
    """Items of a tag filter value.  Filter values arrive as a list of the
    values given on the command line; each is read as written, so a value
    with spaces ("bar baz") is one tag, and a comma separates tags."""
    if value is None or value == "":
        return []
    parts = list(value) if isinstance(value, (list, tuple, set)) else [value]
    out: list[_Item] = []
    for part in parts:
        if isinstance(part, (list, tuple, set)):
            out.extend(_filter_items(part))
            continue
        t = str(part).strip()
        if not t:
            continue
        if _wrapped_in_quotes(t) and "," not in t:
            out.extend(_value_item(t, True))
            continue
        if t.startswith("[") and t.endswith("]"):
            # "[draft]", "[a, b]": one tag, as a stored quoted item keeps it.
            out.append((t, "quoted"))
            continue
        if "," in t and not _quoted_scalar(t):
            for item, quoted in _scan_comma_items(t.strip("[]") if t.startswith("[") and t.endswith("]") else t):
                out.extend(_value_item(item, quoted))
            continue
        out.extend(_value_item(t, False))
    return out


def parse_filter_tags(value: Any) -> set[str]:
    """Tags a filter value asks for.

    A value with spaces is one tag, so --tag "bar baz" asks for the tag
    "bar baz" and does not match a note whose tags are the separate tags
    "bar" and "baz", such as [bar, baz].  A comma separates tags, so
    --tag "bar, baz" asks for both.
    """
    out: set[str] = set()
    for tag, kind in _filter_items(value):
        low = tag.lower()
        if "," in tag and not (tag.startswith("[") and tag.endswith("]")):
            out.update(x.strip().lower() for x in tag.split(",") if x.strip())
        else:
            out.add(low)
    out.discard("")
    return out


def _date(v: Any) -> Optional[str]:
    if v is None:
        return None
    m = _DATE.match(str(v).strip().strip("'\""))
    return m.group(0) if m else None


def _norm(v: Any) -> Any:
    """Numbers compare as numbers, everything else as lower-case strings."""
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().strip("'\"")
    try:
        return float(s)
    except ValueError:
        return s.lower()


def _cmp(a: Any, b: Any, op: str) -> bool:
    x, y = _norm(a), _norm(b)
    if type(x) is not type(y):  # mixed number/string: compare as strings
        x, y = str(a).strip().lower(), str(b).strip().lower()
    if op == "gt":
        return x > y
    if op == "gte":
        return x >= y
    if op == "lt":
        return x < y
    return x <= y  # lte


def _meta_match(value: Any, cond: Any) -> bool:
    present = value is not None and value != ""
    if not isinstance(cond, Mapping):
        cond = {"eq": cond}
    for op, arg in cond.items():
        if op not in META_OPS:
            raise ValueError(f"Unknown meta filter operator {op!r}; use one of {META_OPS}")
        if op == "exists":
            if bool(arg) != present:
                return False
            continue
        if not present:
            return False
        if op == "eq" and _norm(value) != _norm(arg):
            return False
        if op == "ne" and _norm(value) == _norm(arg):
            return False
        if op in ("in", "nin"):
            hit = _norm(value) in {_norm(a) for a in _tuple(arg)}
            if hit != (op == "in"):
                return False
        if op == "contains" and str(arg).lower() not in str(value).lower():
            return False
        if op in ("gt", "gte", "lt", "lte") and not _cmp(value, arg, op):
            return False
    return True


@dataclass(frozen=True)
class MetadataFilter:
    path: tuple[str, ...] = ()
    exclude_path: tuple[str, ...] = ()
    doc_type: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    tags_any: tuple[str, ...] = ()
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    as_of: Optional[str] = None
    meta: tuple[tuple[str, str], ...] = field(default=())  # (field, json-encoded condition)

    # -- construction ---------------------------------------------------
    @classmethod
    def from_value(cls, value: "MetadataFilter | Mapping | None") -> Optional["MetadataFilter"]:
        if value is None or isinstance(value, MetadataFilter):
            return value if (value is None or not value.is_empty()) else None
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, Mapping):
            raise TypeError("filters must be a dict or MetadataFilter")
        unknown = set(value) - _KEYS - {"doc_type"}
        if unknown:
            raise ValueError(f"Unknown filter key(s) {sorted(unknown)}; use {sorted(_KEYS)}")
        meta = value.get("meta") or {}
        if not isinstance(meta, Mapping):
            raise ValueError("filters.meta must be an object {field: value | {op: value}}")
        for cond in meta.values():  # validate operators early
            if isinstance(cond, Mapping):
                bad = set(cond) - set(META_OPS)
                if bad:
                    raise ValueError(f"Unknown meta filter operator(s) {sorted(bad)}; use {META_OPS}")
        dates = {}
        for k in ("date_from", "date_to", "as_of"):
            if value.get(k):
                d = _date(value[k])
                if d is None:
                    raise ValueError(f"filters.{k} must be an ISO date (YYYY-MM-DD), got {value[k]!r}")
                dates[k] = d
        f = cls(
            path=_tuple(value.get("path")),
            exclude_path=_tuple(value.get("exclude_path")),
            doc_type=tuple(t.lower() for t in _tuple(value.get("type", value.get("doc_type")))),
            tags=tuple(sorted(parse_filter_tags(value.get("tags")))),
            tags_any=tuple(sorted(parse_filter_tags(value.get("tags_any")))),
            meta=tuple(sorted((str(k), json.dumps(v, sort_keys=True)) for k, v in meta.items())),
            **dates,
        )
        return None if f.is_empty() else f

    def is_empty(self) -> bool:
        return not any((self.path, self.exclude_path, self.doc_type, self.tags, self.tags_any,
                        self.date_from, self.date_to, self.as_of, self.meta))

    def to_dict(self) -> dict:
        d: dict[str, Any] = {}
        for k, v in (("path", self.path), ("exclude_path", self.exclude_path), ("type", self.doc_type),
                     ("tags", self.tags), ("tags_any", self.tags_any)):
            if v:
                d[k] = list(v)
        for k in ("date_from", "date_to", "as_of"):
            if getattr(self, k):
                d[k] = getattr(self, k)
        if self.meta:
            d["meta"] = {k: json.loads(v) for k, v in self.meta}
        return d

    def key(self) -> str:
        """Stable string for cache keys."""
        return json.dumps(self.to_dict(), sort_keys=True)

    # -- matching -------------------------------------------------------
    def matches(
        self,
        doc_path: str,
        frontmatter: Mapping[str, Any],
        superseded_by: Callable[[str], Iterable[Mapping[str, Any]]] = lambda p: (),
    ) -> bool:
        """True if the document (*doc_path*, *frontmatter*) passes every condition.

        *superseded_by(doc_path)* yields the frontmatter of documents whose
        ``supersedes`` names *doc_path* (only needed for ``as_of``).
        """
        p = doc_path.replace("\\", "/")
        fm = frontmatter or {}
        if self.path and not any(fnmatchcase(p, g) for g in self.path):
            return False
        if self.exclude_path and any(fnmatchcase(p, g) for g in self.exclude_path):
            return False
        if self.doc_type and str(frontmatter_get(fm, "type", "")).strip().lower() not in self.doc_type:
            return False
        if self.tags or self.tags_any:
            have = match_tags(frontmatter_get(fm, "tags"))
            if self.tags and not set(self.tags) <= have:
                return False
            if self.tags_any and not (set(self.tags_any) & have):
                return False
        if self.date_from or self.date_to:
            d = _date(frontmatter_get(fm, "date"))
            if d is None:
                return False
            if self.date_from and d < self.date_from:
                return False
            if self.date_to and d[: len(self.date_to)] > self.date_to:
                return False
        if self.as_of:
            start = _date(frontmatter_get(fm, "effective")) or _date(frontmatter_get(fm, "date"))
            if start is not None and start > self.as_of:
                return False
            for other in superseded_by(p):
                o_start = _date(frontmatter_get(other, "effective")) or _date(frontmatter_get(other, "date"))
                if o_start is not None and o_start <= self.as_of:
                    return False
        for name, cond in self.meta:
            if not _meta_match(frontmatter_get(fm, name), json.loads(cond)):
                return False
        return True
