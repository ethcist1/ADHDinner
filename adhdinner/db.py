"""SQLite storage for submitted recipes.

Only the ingredient list, the short operation labels and a link back to the
original are stored. The original instructions text is never kept or shown,
so readers go to the author's site for the full method.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS recipes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    title        TEXT NOT NULL,
    source_url   TEXT NOT NULL DEFAULT '',
    source_name  TEXT NOT NULL DEFAULT '',
    servings     TEXT NOT NULL DEFAULT '',
    prep_time    TEXT NOT NULL DEFAULT '',
    cook_time    TEXT NOT NULL DEFAULT '',
    table_json   TEXT NOT NULL,
    submitted_by TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS recipes_source_url ON recipes (source_url);
"""

FIELDS = ("title", "source_url", "source_name", "servings", "prep_time",
          "cook_time", "submitted_by")


def db_path() -> str:
    return os.environ.get("ADHDINNER_DB", os.path.join("instance", "adhdinner.db"))


def connect() -> sqlite3.Connection:
    path = db_path()
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    data["table"] = json.loads(data.pop("table_json"))
    return data


def add(table: dict, **fields) -> int:
    values = [fields.get(name, "") or "" for name in FIELDS]
    with closing(connect()) as conn, conn:
        cur = conn.execute(
            f"INSERT INTO recipes ({', '.join(FIELDS)}, table_json) "
            f"VALUES ({', '.join('?' * len(FIELDS))}, ?)",
            [*values, json.dumps(table)],
        )
        return cur.lastrowid


def get(recipe_id: int) -> dict | None:
    with closing(connect()) as conn:
        return _row(conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone())


def find_by_url(url: str) -> dict | None:
    if not url:
        return None
    with closing(connect()) as conn:
        return _row(conn.execute("SELECT * FROM recipes WHERE source_url = ?", (url,)).fetchone())


def random_id(exclude: int | None = None) -> int | None:
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT id FROM recipes WHERE id != ? ORDER BY RANDOM() LIMIT 1",
            (exclude or -1,),
        ).fetchone()
        if row is None and exclude:  # only one recipe so far
            row = conn.execute("SELECT id FROM recipes LIMIT 1").fetchone()
        return row["id"] if row else None


def all_recipes() -> list[dict]:
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT id, title, source_name, created_at FROM recipes ORDER BY title COLLATE NOCASE"
        ).fetchall()
        return [dict(r) for r in rows]


def count() -> int:
    with closing(connect()) as conn:
        return conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
