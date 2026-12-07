"""ADHDinner web app.

    flask --app adhdinner.app run
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from flask import Flask, abort, redirect, render_template, request, url_for

from . import db
from .parse import FetchError, Recipe, fetch_recipe, recipe_from_text
from .table import Node, build, count_ops, grid

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024


def _lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _is_web_url(url: str) -> bool:
    return bool(re.match(r"https?://[^\s/]+", url, re.I))


def _table_view(table: dict) -> dict | None:
    if not table.get("tree"):
        return None
    tree = Node.from_dict(table["tree"])
    rows, width = grid(tree)
    return {
        "rows": rows,
        "width": width,
        "ingredients": len(rows),
        "ops": count_ops(tree),
        "notes": table.get("notes", []),
    }


@app.get("/")
def home():
    return render_template("home.html", count=db.count())


@app.get("/random")
def random_recipe():
    recipe_id = db.random_id(exclude=request.args.get("not", type=int))
    if recipe_id is None:
        return redirect(url_for("add"))
    return redirect(url_for("show", recipe_id=recipe_id))


@app.get("/r/<int:recipe_id>")
def show(recipe_id: int):
    recipe = db.get(recipe_id)
    if recipe is None:
        abort(404)
    label = recipe["source_name"] or urlparse(recipe["source_url"]).hostname or "the original"
    return render_template("recipe.html", recipe=recipe, view=_table_view(recipe["table"]),
                           source_label=label)


@app.get("/all")
def browse():
    return render_template("all.html", recipes=db.all_recipes())


@app.get("/add")
def add():
    return render_template("add.html")


@app.post("/preview")
def preview():
    """Parse a URL or a paste, then show the table with the parsed lists in
    editable boxes so the submitter can fix anything the rules got wrong."""
    form = request.form
    url = form.get("url", "").strip()
    pasted = form.get("pasted", "").strip()

    if "ingredients" in form:  # "Rebuild table" after editing
        recipe = Recipe(
            title=form.get("title", "").strip(),
            ingredients=_lines(form["ingredients"]),
            steps=_lines(form.get("steps", "")),
            source_url=url,
            source_name=form.get("source_name", "").strip(),
            servings=form.get("servings", "").strip(),
            prep_time=form.get("prep_time", "").strip(),
            cook_time=form.get("cook_time", "").strip(),
        )
    elif pasted:
        recipe = recipe_from_text(pasted)
        recipe.source_url = url
    elif url:
        existing = db.find_by_url(url)
        if existing:
            return redirect(url_for("show", recipe_id=existing["id"]))
        try:
            recipe = fetch_recipe(url)
        except FetchError as exc:
            return render_template("add.html", url=url, error=str(exc)), 422
    else:
        return render_template("add.html", error="Paste a link or the recipe text."), 422

    if not recipe.ingredients or not recipe.steps:
        return render_template(
            "add.html", url=url, pasted=pasted,
            error="Couldn't find both an ingredients list and the steps. "
                  "Make sure your paste includes the 'Ingredients' and "
                  "'Instructions' headings.",
        ), 422

    result = build(recipe.ingredients, recipe.steps)
    return render_template(
        "preview.html", recipe=recipe, view=_table_view(result.to_dict()),
        submitted_by=form.get("submitted_by", ""),
    )


@app.post("/save")
def save():
    form = request.form
    title = form.get("title", "").strip()
    url = form.get("url", "").strip()
    if not title:
        abort(400, "A recipe needs a title.")
    if not _is_web_url(url):
        abort(400, "A link to the original recipe is required.")
    existing = db.find_by_url(url)
    if existing:
        return redirect(url_for("show", recipe_id=existing["id"]))
    result = build(_lines(form.get("ingredients", "")), _lines(form.get("steps", "")))
    if result.tree is None:
        abort(400, "No ingredients found.")
    recipe_id = db.add(
        result.to_dict(),
        title=title[:200],
        source_url=url,
        source_name=form.get("source_name", "").strip()[:100],
        servings=form.get("servings", "").strip()[:40],
        prep_time=form.get("prep_time", "").strip()[:40],
        cook_time=form.get("cook_time", "").strip()[:40],
        submitted_by=form.get("submitted_by", "").strip()[:60],
    )
    return redirect(url_for("show", recipe_id=recipe_id))
