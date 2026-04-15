"""Read-only SQLite connector for the vista-docs frontmatter.db."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(os.environ.get(
    "VISTA_DOCS_DB", "/home/rafael/data/vista-docs/state/frontmatter.db"
))


def connect(path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    """Open the store read-only so the API can run against a live pipeline."""
    uri = f"file:{path}?mode=ro"
    con = sqlite3.connect(uri, uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=1")
    return con


def rows_to_dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]
