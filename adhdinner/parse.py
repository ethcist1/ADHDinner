"""Get a recipe out of a web page or a "select all" paste. No AI.

1. Most recipe sites embed schema.org JSON-LD (what Google uses for recipe
   cards). We read that first.
2. Otherwise the page text is treated like a paste: find the last
   "Ingredients" heading that is followed by an "Instructions" heading.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

MAX_BYTES = 3_000_000


class FetchError(Exception):
    """The page couldn't be fetched or had no recipe on it."""


@dataclass
class Recipe:
    title: str = ""
    ingredients: list[str] = None  # type: ignore[assignment]
    steps: list[str] = None  # type: ignore[assignment]
    source_url: str = ""
    source_name: str = ""
    servings: str = ""
    prep_time: str = ""
    cook_time: str = ""
    image_url: str = ""

    def __post_init__(self):
        self.ingredients = self.ingredients or []
        self.steps = self.steps or []


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------


def _check_public(url: str) -> None:
    """Refuse non-web links and addresses on our own network."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("That doesn't look like a web link.")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise FetchError("Couldn't find that website.") from exc
    for info in infos:
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise FetchError("That address isn't allowed.")


def fetch_html(url: str, timeout: int = 15) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; ADHDinner/1.0; recipe-simplifier)",
        "Accept": "text/html,application/xhtml+xml",
    }
    for _ in range(5):  # follow redirects ourselves so every hop is checked
        _check_public(url)
        try:
            resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=False, stream=True)
        except requests.RequestException as exc:
            raise FetchError(f"Couldn't fetch that page ({type(exc).__name__}).") from exc
        try:
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                url = urljoin(url, resp.headers["Location"])
                continue
            if resp.status_code in (401, 403, 429):
                raise FetchError(f"That site won't let us read it automatically (HTTP {resp.status_code}). "
                                 "Paste the recipe text instead.")
            if resp.status_code >= 400:
                raise FetchError(f"Couldn't fetch that page (HTTP {resp.status_code}).")
            body = b""
            for chunk in resp.iter_content(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise FetchError("That page is too big.")
            return body.decode(resp.encoding or "utf-8", errors="replace")
        except requests.RequestException as exc:
            raise FetchError(f"Couldn't fetch that page ({type(exc).__name__}).") from exc
        finally:
            resp.close()
    raise FetchError("Too many redirects.")


def fetch_recipe(url: str, timeout: int = 15) -> Recipe:
    recipe = recipe_from_html(fetch_html(url, timeout), url)
    if not recipe.ingredients or not recipe.steps:
        raise FetchError("Couldn't find a recipe on that page.")
    return recipe


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------


def _text(value) -> str:
    """Plain text from a string that may hold tags or HTML entities."""
    s = str(value)
    if "<" in s or "&" in s:
        s = BeautifulSoup(s, "html.parser").get_text()
    return re.sub(r"\s+", " ", s).strip()


def _short_duration(text: str) -> str:
    text = re.sub(r"\b(?:minutes?|mins?)\b", "min", text, flags=re.I)
    text = re.sub(r"\b(?:hours?|hrs?)\b", "hr", text, flags=re.I)
    return text.strip()


def _iso_duration(value) -> str:
    if not value:
        return ""
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?", str(value).strip(), re.I)
    if m and (m.group(1) or m.group(2)):
        parts = []
        if m.group(1):
            parts.append(f"{int(m.group(1))} hr")
        if m.group(2):
            parts.append(f"{int(m.group(2))} min")
        return " ".join(parts)
    return _short_duration(_text(value))


def _find_recipe(data) -> dict | None:
    if isinstance(data, list):
        for item in data:
            found = _find_recipe(item)
            if found:
                return found
    elif isinstance(data, dict):
        types = data.get("@type")
        types = types if isinstance(types, list) else [types]
        if "Recipe" in types:
            return data
        for value in data.values():
            if isinstance(value, (list, dict)):
                found = _find_recipe(value)
                if found:
                    return found
    return None


def _steps(node) -> list[str]:
    out: list[str] = []
    if isinstance(node, str):
        out += [_text(line) for line in node.splitlines() if _text(line)]
    elif isinstance(node, list):
        for item in node:
            out += _steps(item)
    elif isinstance(node, dict):
        if "itemListElement" in node:
            out += _steps(node["itemListElement"])
        elif node.get("text"):
            out += _steps(node["text"])
        elif node.get("name"):
            out.append(_text(node["name"]))
    return out


def _first_image(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return next((u for u in map(_first_image, value) if u), "")
    if isinstance(value, dict):
        return _first_image(value.get("url") or value.get("contentUrl") or "")
    return ""


def _image_url(soup: BeautifulSoup, ld_image, page_url: str) -> str:
    """Photo link: the recipe's own image, else the page's social-preview image."""
    candidates = [_first_image(ld_image)]
    for attrs in ({"property": "og:image"}, {"name": "twitter:image"}):
        meta = soup.find("meta", attrs=attrs)
        candidates.append(meta.get("content", "").strip() if meta else "")
    for candidate in candidates:
        if candidate:
            full = urljoin(page_url, candidate)
            if urlparse(full).scheme in ("http", "https"):
                return full
    return ""


def _site_name(soup: BeautifulSoup, recipe: dict, url: str) -> str:
    meta = soup.find("meta", attrs={"property": "og:site_name"})
    if meta and meta.get("content"):
        return _text(meta["content"])
    publisher = recipe.get("publisher")
    if isinstance(publisher, dict) and publisher.get("name"):
        return _text(publisher["name"])
    host = urlparse(url).hostname or ""
    return host[4:] if host.startswith("www.") else host


# --------------------------------------------------------------------------
# From HTML
# --------------------------------------------------------------------------


def recipe_from_html(html: str, url: str = "") -> Recipe:
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except ValueError:
            continue
        found = _find_recipe(data)
        if not found:
            continue
        servings = found.get("recipeYield") or ""
        if isinstance(servings, list):
            servings = servings[0] if servings else ""
        recipe = Recipe(
            title=_text(found.get("name", "")),
            ingredients=[_text(i) for i in found.get("recipeIngredient", []) if _text(i)],
            steps=_steps(found.get("recipeInstructions", [])),
            source_url=url,
            source_name=_site_name(soup, found, url),
            servings=_text(servings),
            prep_time=_iso_duration(found.get("prepTime")),
            cook_time=_iso_duration(found.get("cookTime")),
            image_url=_image_url(soup, found.get("image"), url),
        )
        if recipe.ingredients and recipe.steps:
            return recipe

    # No usable structured data: treat the page text like a paste.
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    image = _image_url(soup, None, url)
    recipe = recipe_from_text(soup.get_text("\n"))
    recipe.image_url = image
    recipe.source_url = url
    recipe.source_name = _site_name(soup, {}, url)
    if not recipe.title:
        title = soup.find("title")
        recipe.title = _text(title.get_text()) if title else ""
    return recipe


# --------------------------------------------------------------------------
# From pasted text
# --------------------------------------------------------------------------

_ING_HEAD = re.compile(r"^ingredients?\s*:?$", re.I)
_STEP_HEAD = re.compile(r"^(?:instructions?|directions?|method|preparation|steps)\s*:?$", re.I)
_END_HEAD = re.compile(
    r"^(?:notes?|recipe notes?|nutrition(?: facts| information)?|video|tips?|equipment|storage"
    r"|leave a comment|comments?|reviews?|related(?: recipes)?|you (?:might|may) also like"
    r"|did you make this.*|more recipes?|share this.*)\s*:?$",
    re.I,
)
_MARKS = re.compile(r"^[\s▢☐□◻⬜☑✅✓✔▪•●○◦■*·\-–—]+")
_TOGGLES = {"us customary", "metric", "imperial", "us", "scale", "1x", "2x", "3x", "½x", "units"}
_META = re.compile(r"^(?:prep(?:aration)?|cook|total)\s*time\b|^(?:servings?|serves|yields?|makes)\b", re.I)
_JUNK = re.compile(r"^(?:jump to recipe|print(?: recipe)?|pin(?: recipe)?|save|rate|share|skip to content|by .*)$", re.I)


def _meta(lines: list[str], pattern: str) -> str:
    rx = re.compile(pattern, re.I)
    for i, line in enumerate(lines):
        m = rx.match(line)
        if m:
            value = m.group(1).strip() if m.groups() else ""
            if not value and i + 1 < len(lines):
                value = lines[i + 1].strip()
            return value
    return ""


def recipe_from_text(text: str) -> Recipe:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    start = stop = None
    for i in range(len(lines) - 1, -1, -1):
        if _ING_HEAD.match(lines[i]):
            j = next((k for k in range(i + 1, len(lines)) if _STEP_HEAD.match(lines[k])), None)
            if j is not None:
                start, stop = i, j
                break
    if start is None:
        return Recipe()

    ingredients = []
    for line in lines[start + 1:stop]:
        line = _MARKS.sub("", line).strip()
        if not line or line.endswith(":") or line.lower() in _TOGGLES:
            continue
        ingredients.append(line)

    steps = []
    for line in lines[stop + 1:]:
        if _END_HEAD.match(line) or _ING_HEAD.match(line):
            break
        line = _MARKS.sub("", line)
        line = re.sub(r"^(?:step\s*)?\d+\s*[.):\-]\s*", "", line, flags=re.I).strip()
        if not line or re.fullmatch(r"(?:step\s*)?\d+", line, re.I):
            continue
        steps.append(line)

    head = lines[:start]
    first_meta = next((i for i, ln in enumerate(head) if _META.match(ln)), None)
    title = ""
    scan = range(first_meta - 1, -1, -1) if first_meta is not None else range(len(head))
    for i in scan:
        if 3 <= len(head[i]) <= 120 and not _JUNK.match(head[i]):
            title = head[i]
            break

    return Recipe(
        title=title,
        ingredients=ingredients,
        steps=steps,
        servings=_meta(head, r"^(?:servings?|serves|yields?|makes)\s*:?\s*(.*)$"),
        prep_time=_short_duration(_meta(head, r"^prep(?:aration)?\s*time\s*:?\s*(.*)$")),
        cook_time=_short_duration(_meta(head, r"^cook\s*time\s*:?\s*(.*)$")),
    )
