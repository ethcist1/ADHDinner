"""ADHDinner web app.

    flask --app adhdinner.app run
"""

from __future__ import annotations

import os
import re
import time
from collections import defaultdict, deque
from urllib.parse import urlparse

from markupsafe import Markup, escape
from werkzeug.middleware.proxy_fix import ProxyFix
from flask import Flask, abort, redirect, render_template, request, url_for

from . import db
from .parse import FetchError, Recipe, fetch_recipe, recipe_from_text
from .table import _STOP, Node, _singular, build, count_ops, grid

app = Flask(__name__)
# Behind Fly's proxy: trust its forwarded scheme/host so absolute URLs (share links, og:url) are https.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.config["MAX_CONTENT_LENGTH"] = 512 * 1024

# Per-IP limits on the endpoints that fetch URLs or write to the database: (max requests, window seconds).
# In memory is fine: the Dockerfile runs a single worker process.
RATE_LIMITS = {"preview": (10, 60), "save": (10, 60)}
_hits: dict[tuple[str, str], deque] = defaultdict(deque)


def _client_ip() -> str:
    return request.headers.get("Fly-Client-IP") or request.remote_addr or "unknown"


@app.before_request
def _rate_limit():
    limit = RATE_LIMITS.get(request.endpoint) if request.method == "POST" else None
    if not limit:
        return None
    max_hits, window = limit
    now = time.monotonic()
    hits = _hits[(request.endpoint, _client_ip())]
    while hits and now - hits[0] > window:
        hits.popleft()
    if len(hits) >= max_hits:
        retry = int(window - (now - hits[0])) + 1
        return (render_template("add.html", error="That is a lot of requests at once. Please wait a minute and try again."),
                429, {"Retry-After": str(retry)})
    hits.append(now)
    if len(_hits) > 5000:  # drop idle IPs so the dict cannot grow without bound
        for key in [k for k, v in _hits.items() if not v or now - v[-1] > 3600]:
            del _hits[key]
    return None


_UNIT_RE = re.compile(r"(?<![A-Za-z])(cups?|tsp|tbsp|teaspoons?|tablespoons?)(?![A-Za-z])", re.I)


_PIECES_RE = re.compile(r"\([^)]*\)|[A-Za-z]+|[^A-Za-z(]+|\(")


@app.template_filter("ingredient_html")
def ingredient_html(text: str) -> Markup:
    """Bold the ingredient name ("onion"), italicise cup / teaspoon / tablespoon
    so they're hard to mix up, and leave amounts and prep notes plain."""
    out, in_name = [], True  # after the first comma it's prep notes, e.g. ", diced small"
    for piece in _PIECES_RE.findall(text):
        safe = escape(piece)
        if piece.isalpha() and _UNIT_RE.fullmatch(piece):
            out.append(f"<em>{safe}</em>")
        elif piece.isalpha() and in_name and _singular(piece.lower()) not in _STOP:
            out.append(f"<strong>{safe}</strong>")
        else:
            out.append(str(safe))
            if not piece.startswith("(") and "," in piece:
                in_name = False
    return Markup("".join(out))


FEEDBACK_URL = ("https://docs.google.com/forms/d/e/1FAIpQLSe0Vfloptp1KFf5ue1PLbJhNZ45oQTNqByRBxZn40HC-zcMqA"
                "/viewform?usp=header")


@app.context_processor
def _site_links():
    ga_id = os.environ.get("GA_MEASUREMENT_ID", "").strip()
    if not re.fullmatch(r"G-[A-Z0-9]{4,20}", ga_id):
        ga_id = ""  # unset or malformed: no analytics tag
    return {"FEEDBACK_URL": FEEDBACK_URL, "GA_ID": ga_id}


def _lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _clean_tags(values: list[str]) -> list[str]:
    tags = [t for t in db.TAGS if t in values]  # canonical order, unknown values dropped
    if "vegan" in tags and "vegetarian" not in tags:
        tags.insert(0, "vegetarian")
    return tags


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
    return render_template("home.html", count=db.count(), tags=db.TAGS)


@app.get("/about")
def about():
    return render_template("about.html")


@app.get("/random")
def random_recipe():
    diet = request.args.get("diet")
    diet = diet if diet in db.TAGS else None
    recipe_id = db.random_id(exclude=request.args.get("not", type=int), tag=diet)
    if recipe_id is None:
        return redirect(url_for("browse", diet=diet) if diet else url_for("add"))
    return redirect(url_for("card", recipe_id=recipe_id, diet=diet))  # card first, recipe is a separate step


@app.get("/c/<int:recipe_id>")
def card(recipe_id: int):
    recipe = db.get(recipe_id)
    if recipe is None:
        abort(404)
    diet = request.args.get("diet")
    return render_template("card.html", recipe=recipe, tag_labels=db.TAGS,
                           diet=diet if diet in db.TAGS else None)


@app.get("/r/<int:recipe_id>")
def show(recipe_id: int):
    recipe = db.get(recipe_id)
    if recipe is None:
        abort(404)
    label = recipe["source_name"] or urlparse(recipe["source_url"]).hostname or "the original"
    return render_template("recipe.html", recipe=recipe, view=_table_view(recipe["table"]),
                           source_label=label, tag_labels=db.TAGS)


@app.get("/all")
def browse():
    diet = request.args.get("diet")
    diet = diet if diet in db.TAGS else None
    return render_template("all.html", recipes=db.all_recipes(diet), diet=diet, tags=db.TAGS)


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
            image_url=form.get("image_url", "").strip(),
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
            return render_template("add.html", url=url, error=str(exc), pasted=pasted,
                                   submitted_by=form.get("submitted_by", ""), fetch_failed=True), 422
    else:
        return render_template("add.html", error="Paste a link or the recipe text.",
                               submitted_by=form.get("submitted_by", "")), 422

    if not recipe.ingredients or not recipe.steps:
        return render_template(
            "add.html", url=url, pasted=pasted, submitted_by=form.get("submitted_by", ""),
            error="Couldn't find both an ingredients list and the steps. "
                  "Make sure your paste includes the 'Ingredients' and "
                  "'Instructions' headings.",
        ), 422

    result = build(recipe.ingredients, recipe.steps)
    return render_template(
        "preview.html", recipe=recipe, view=_table_view(result.to_dict()),
        submitted_by=form.get("submitted_by", ""),
        tags=db.TAGS, selected=_clean_tags(form.getlist("tags")),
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
    image = form.get("image_url", "").strip()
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
        image_url=image if _is_web_url(image) else "",
        submitted_by=form.get("submitted_by", "").strip()[:60],
        tags=",".join(_clean_tags(form.getlist("tags"))),
    )
    return redirect(url_for("thanks", recipe_id=recipe_id))


@app.get("/thanks/<int:recipe_id>")
def thanks(recipe_id: int):
    recipe = db.get(recipe_id)
    if recipe is None:
        abort(404)
    return render_template("thanks.html", recipe=recipe)
