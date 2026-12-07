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
    tags         TEXT NOT NULL DEFAULT '',
    image_url    TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS recipes_source_url ON recipes (source_url);
"""

FIELDS = ("title", "source_url", "source_name", "servings", "prep_time",
          "cook_time", "submitted_by", "tags", "image_url")

# slug -> label. Vegan recipes are also stored as vegetarian.
TAGS = {"vegetarian": "Vegetarian", "vegan": "Vegan", "gluten-free": "Gluten free"}


def db_path() -> str:
    default = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "instance", "adhdinner.db")  # <project folder>/instance/adhdinner.db
    return os.environ.get("ADHDINNER_DB", default)


def connect() -> sqlite3.Connection:
    path = db_path()
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    columns = [r["name"] for r in conn.execute("PRAGMA table_info(recipes)")]
    for column in ("tags", "image_url"):  # databases made before these existed
        if column not in columns:
            conn.execute(f"ALTER TABLE recipes ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
    return conn


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    data = dict(row)
    data["table"] = json.loads(data.pop("table_json"))
    data["tags"] = [t for t in data.get("tags", "").split(",") if t in TAGS]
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


_HAS_TAG = "(',' || tags || ',') LIKE ?"


def random_id(exclude: int | None = None, tag: str | None = None) -> int | None:
    tag_sql, tag_params = (f" AND {_HAS_TAG}", [f"%,{tag},%"]) if tag in TAGS else ("", [])
    with closing(connect()) as conn:
        row = conn.execute(
            f"SELECT id FROM recipes WHERE id != ?{tag_sql} ORDER BY RANDOM() LIMIT 1",
            [exclude or -1, *tag_params],
        ).fetchone()
        if row is None and exclude:  # the only match is the one just shown
            row = conn.execute(
                f"SELECT id FROM recipes WHERE 1=1{tag_sql} LIMIT 1", tag_params
            ).fetchone()
        return row["id"] if row else None


def all_recipes(tag: str | None = None) -> list[dict]:
    tag_sql, tag_params = (f" WHERE {_HAS_TAG}", [f"%,{tag},%"]) if tag in TAGS else ("", [])
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT id, title, source_name, servings, prep_time, cook_time, tags, image_url, created_at "
            f"FROM recipes{tag_sql} ORDER BY title COLLATE NOCASE",
            tag_params,
        ).fetchall()
        recipes = [dict(r) for r in rows]
        for recipe in recipes:
            recipe["tags"] = [t for t in recipe["tags"].split(",") if t in TAGS]
        return recipes


def count() -> int:
    with closing(connect()) as conn:
        return conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
