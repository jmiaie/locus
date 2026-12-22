"""
Opening the store's SQLite files, writable or read-only.

A read-only engine (``LocusEngine(read_only=True)``, the MCP server's
``--read-only``) opens every database with SQLite's ``mode=ro``, so a write
fails in SQLite itself even if some code path above it was missed.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


class ReadOnlyStoreError(RuntimeError):
    """A read-only engine was asked to change a store, or cannot open it as it is."""


def connect(db_path: str | Path, read_only: bool = False, schema: str = "") -> sqlite3.Connection:
    """Connect to *db_path*.

    With *read_only*, a missing file is not created: the caller gets an empty
    in-memory database holding *schema*, so a store written before that file
    existed (annotations, feedback) reads as "nothing recorded".
    """
    if not read_only:
        return sqlite3.connect(str(db_path))
    path = Path(db_path)
    if not path.exists():
        conn = sqlite3.connect(":memory:")
        conn.executescript(schema)
        conn.execute("PRAGMA query_only = ON")
        return conn
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
