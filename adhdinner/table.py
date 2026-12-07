"""Turn an ingredient list and instruction steps into a Cooking for Engineers
style tree, then lay that tree out as an HTML-ready grid.

Rules only, no AI:

* every instruction sentence becomes one operation, labelled with its main
  cooking verb plus any time / temperature (or a short "until ..." phrase);
* a sentence uses the ingredients it names, in ingredient-list order, one
  mention per ingredient (so two "salt" lines go to the first and second
  sentences that mention salt);
* "Meanwhile" / "in a separate bowl" starts a side branch that rejoins at the
  next ordinary step;
* "Preheat the oven" and similar equipment prep becomes a note above the table.

Format credit: Michael Chu's Cooking For Engineers (cookingforengineers.com).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

# --------------------------------------------------------------------------
# Tree
# --------------------------------------------------------------------------


@dataclass(eq=False)
class Node:
    """A leaf is an ingredient; an inner node is an operation on its children."""

    label: str
    children: list["Node"] = field(default_factory=list)

    @property
    def is_leaf(self) -> bool:
        return not self.children

    def leaves(self) -> list["Node"]:
        if self.is_leaf:
            return [self]
        return [leaf for child in self.children for leaf in child.leaves()]

    def to_dict(self) -> dict:
        data: dict = {"label": self.label}
        if self.children:
            data["children"] = [c.to_dict() for c in self.children]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Node":
        return cls(data["label"], [cls.from_dict(c) for c in data.get("children", [])])


@dataclass
class Result:
    tree: Node | None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"tree": self.tree.to_dict() if self.tree else None, "notes": self.notes}


# --------------------------------------------------------------------------
# Word lists
# --------------------------------------------------------------------------

# Words in an ingredient line that say nothing about *which* ingredient it is.
_STOP = set("""
cup tbsp tsp tablespoon teaspoon g kg mg lb oz ml l litre liter pound ounce
pinch dash can tin package pkg stick bunch handful
peeled chopped diced minced sliced grated crushed melted softened beaten
small medium large fresh finely roughly thinly coarsely freshly
unsalted salted extra virgin thickened brown yellow white red green
starchy cooking kosher ripe frozen dried plain whole boneless skinless lean
and or of to a the into for cut about such divided optional plus more taste
all purpose
""".split())

# Verbs that make a sentence a real operation. Later verbs in a sentence win
# ("stir in cream and simmer" -> simmer).
_STRONG = set("""
cook fry saute sauté simmer boil bake roast grill broil sear steam poach toast
melt mix whisk stir blend beat fold knead mash puree purée chop dice slice
mince grate shred cut toss rub marinate season coat rest chill freeze cool
refrigerate proof soak drain rinse peel crush combine heat warm deglaze
caramelize whip process pulse strain stuff roll shape spread layer assemble
blanch parboil scramble sweat knead
""".split())
_FIRST_WORD_ONLY = {"heat", "warm"}  # usually nouns elsewhere ("over medium heat")
_REST_NEXT = {"for", "until", "at", "covered", "uncovered", "overnight", "in"}
_EQUIPMENT = {"oven", "pan", "skillet", "griddle", "grill", "pot", "saucepan",
              "wok", "frying", "fryer", "dutch", "barbecue", "bbq", "tray"}
_SERVE_ADVERBS = {"hot", "warm", "cold", "chilled", "immediately"}

_BRANCH_RE = re.compile(
    r"^(?:meanwhile|separately|at the same time|while (?:that|this|it|the)\b"
    r"|in (?:a |the )?(?:separate|another|second|different|other)\b)",
    re.I,
)

_TIME_RE = re.compile(
    r"\b(?:for|about|around|approximately)\s+"
    r"(?:(?:about|around|approximately|another|an additional|additional)\s+)?"
    r"(\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(\d+(?:\.\d+)?))?\s*"
    r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b",
    re.I,
)
_TEMP_RE = re.compile(r"(\d{2,3})\s*(?:°|º|degrees?)\s*([CF])\b", re.I)
_UNTIL_RE = re.compile(
    r"\buntil\s+([a-z][a-z\- ]*?)(?=\s*(?:[,;:.]|$)|\s+(?:and|then|before|so|about|or)\b)"
)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_BAKEWARE_RE = re.compile(r"\bbaking (?:tray|sheet|dish|tin|pan|paper|parchment|mat)s?\b")


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith("oes"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def ingredient_keywords(text: str) -> set[str]:
    """The words that identify an ingredient line, e.g. "garlic", "clove"."""
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.split(",")[0]
    words = [_singular(w) for w in re.findall(r"[a-z]+", text.lower())]
    keys = {w for w in words if len(w) > 1 and w not in _STOP}
    return keys or {w for w in words if len(w) > 2}


# --------------------------------------------------------------------------
# Sentence analysis
# --------------------------------------------------------------------------


@dataclass
class _Sentence:
    text: str
    branch: bool
    tokens: Counter
    verb: str | None
    label: str
    always_note: bool
    prep_candidate: bool


def _format_time(match: re.Match) -> str:
    low, high, unit = match.group(1), match.group(2), match.group(3).lower()
    unit = "sec" if unit.startswith("s") else "min" if unit.startswith("m") else "hr"
    low = low[:-2] if low.endswith(".0") else low
    if high:
        high = high[:-2] if high.endswith(".0") else high
        return f"{low}-{high} {unit}"
    return f"{low} {unit}"


def _analyse(text: str, branch: bool) -> _Sentence:
    clean = text.strip().rstrip(".!")
    low = clean.lower()
    words = re.findall(r"[a-z]+", low)
    first = words[0] if words else ""

    candidates = []
    for i, word in enumerate(words):
        if word not in _STRONG:
            continue
        if word in _FIRST_WORD_ONLY and i != 0:
            continue
        if word == "rest" and i != 0 and (i + 1 >= len(words) or words[i + 1] not in _REST_NEXT):
            continue
        candidates.append(word)
    verb = candidates[-1] if candidates else ("serve" if "serve" in words else None)

    label = verb or ""
    if verb == "serve":
        i = words.index("serve")
        if i + 1 < len(words) and words[i + 1] in _SERVE_ADVERBS:
            label += " " + words[i + 1]
    elif verb:
        time = _TIME_RE.search(clean)
        until = _UNTIL_RE.search(low)
        if time:
            label += " " + _format_time(time)
        elif until and len(until.group(1).split()) <= 3:
            label += " until " + until.group(1).strip()
        temp = _TEMP_RE.search(clean)
        if temp:
            label += f" @ {temp.group(1)}°{temp.group(2).upper()}"

    match_words = re.findall(r"[a-z]+", _BAKEWARE_RE.sub(" ", low))
    return _Sentence(
        text=clean,
        branch=branch,
        tokens=Counter(_singular(w) for w in match_words),
        verb=verb,
        label=label,
        always_note=first in {"preheat", "grease", "line"},
        prep_candidate=first in {"heat", "warm"} and any(w in _EQUIPMENT for w in words),
    )


def _sentences(steps: list[str]) -> list[_Sentence]:
    out = []
    for step in steps:
        step = step.strip()
        if not step:
            continue
        branch = bool(_BRANCH_RE.match(step))
        for piece in _SENTENCE_RE.split(step):
            if piece.strip():
                out.append(_analyse(piece, branch))
    return out


# --------------------------------------------------------------------------
# Ingredient -> sentence assignment
# --------------------------------------------------------------------------


def _assign(ingredients: list[str], sentences: list[_Sentence]) -> list[int | None]:
    keywords = [ingredient_keywords(i) for i in ingredients]
    assigned: list[int | None] = [None] * len(ingredients)
    for si, sentence in enumerate(sentences):
        if sentence.always_note:
            continue
        tokens = Counter(sentence.tokens)
        for i, keys in enumerate(keywords):
            if assigned[i] is not None:
                continue
            hit = next((k for k in sorted(keys) if tokens[k] > 0), None)
            if hit:
                assigned[i] = si
                tokens[hit] -= 1
    return assigned


def _is_note(sentence: _Sentence, has_ingredients: bool) -> bool:
    return sentence.always_note or (sentence.prep_candidate and not has_ingredients)


def _join_unmentioned(assigned: list[int | None], sentences: list[_Sentence]) -> None:
    """Ingredients no step names join the step of their list neighbour."""
    matched = list(assigned)
    for i in range(len(assigned)):
        if assigned[i] is not None:
            continue
        if i > 0 and assigned[i - 1] is not None:
            assigned[i] = assigned[i - 1]
            continue
        later = next((matched[j] for j in range(i + 1, len(matched)) if matched[j] is not None), None)
        if later is not None:
            assigned[i] = later
            continue
        ops = [si for si, s in enumerate(sentences) if s.verb and not s.always_note]
        assigned[i] = ops[0] if ops else None


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------


def build(ingredients: list[str], steps: list[str]) -> Result:
    ingredients = [i.strip() for i in ingredients if i.strip()]
    sentences = _sentences(steps)
    assigned = _assign(ingredients, sentences)
    notes_idx = {
        si for si, s in enumerate(sentences)
        if _is_note(s, any(a == si for a in assigned))
    }
    _join_unmentioned(assigned, sentences)

    notes: list[str] = []
    main: Node | None = None
    side: Node | None = None
    pending: list[tuple[int, Node]] = []

    for si, sentence in enumerate(sentences):
        if si in notes_idx:
            notes.append(sentence.text)
            continue
        leaves = [(i, Node(ingredients[i])) for i, a in enumerate(assigned) if a == si]
        if not sentence.verb:
            pending += leaves  # "Add the salt." rides along with the next operation
            continue
        leaves = sorted(pending + leaves, key=lambda pair: pair[0])
        pending = []
        ingredient_nodes = [node for _, node in leaves]

        if sentence.branch and main is not None:
            inputs = ([side] if side else []) + ingredient_nodes
            if inputs:
                side = Node(sentence.label, inputs)
        else:
            inputs = [n for n in (main, side) if n] + ingredient_nodes
            side = None
            if inputs:
                main = Node(sentence.label, inputs)

    if pending:
        main = Node("combine", [n for n in (main, side) if n] + [n for _, n in pending])
        side = None
    if side is not None:
        main = Node("combine", [main, side]) if main else side
    if main is None and ingredients:
        main = Node("combine", [Node(i) for i in ingredients])
    return Result(main, notes)


# --------------------------------------------------------------------------
# Tree -> grid
# --------------------------------------------------------------------------

@dataclass
class Cell:
    text: str
    kind: str  # "ingredient", "op" or "empty"
    rowspan: int = 1
    colspan: int = 1


def grid(tree: Node) -> tuple[list[list[Cell]], int]:
    """Rows of cells ready for an HTML table with rowspan/colspan.

    An operation sits one column right of its rightmost input. Inputs that
    finish earlier get an empty cell bridging the gap, which is what gives
    the format its staircase look.
    """
    column: dict[int, int] = {}
    parent: dict[int, Node] = {}

    def assign(node: Node) -> int:
        if node.is_leaf:
            column[id(node)] = 0
        else:
            for child in node.children:
                parent[id(child)] = node
            column[id(node)] = 1 + max(assign(child) for child in node.children)
        return column[id(node)]

    width = assign(tree) + 1
    rows: list[list[Cell]] = []
    for leaf in tree.leaves():
        row = [Cell(leaf.label, "ingredient")]
        node = leaf
        while True:
            up = parent.get(id(node))
            target = column[id(up)] if up else width
            gap = target - column[id(node)] - 1
            if gap > 0:
                row.append(Cell("", "empty", len(node.leaves()), gap))
            if up is None or up.children[0] is not node:
                break
            row.append(Cell(up.label, "op", len(up.leaves())))
            node = up
        rows.append(row)
    return rows, width


def count_ops(tree: Node) -> int:
    return 0 if tree.is_leaf else 1 + sum(count_ops(c) for c in tree.children)
