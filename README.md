# ADHDinner

Simple recipes for brains that find cooking hard to start.

- Users submit a favourite simple recipe (a link, or pasted text).
- The recipe is boiled down to a **Cooking for Engineers**-style table: ingredients on the left, one short operation per step, so you can scan it at a glance.
- Every recipe links back to the original author. Only the ingredient list and the short operation labels are stored; the original method text is never saved or shown.
- **Pick for me** shows one random recipe, to cut down on choice overload.

The table format comes from Michael Chu's [Cooking For Engineers](https://www.cookingforengineers.com/). Credit and thanks.

No AI is involved. Parsing and table building are plain Python rules.

## Run it

```
pip install -r requirements.txt
flask --app adhdinner.app run
```

Recipes are stored in `instance/adhdinner.db` (override with `ADHDINNER_DB`).

## Test it

```
pip install pytest
pytest
```

## How it works

- `adhdinner/parse.py` – gets a recipe from a URL or pasted text. It reads the page's schema.org JSON-LD first (what Google uses for recipe cards). Otherwise it treats the page text like a paste: it finds the last "Ingredients" heading followed by an "Instructions" heading and ignores checkboxes, US/Metric toggles, sub-headings, Notes and Nutrition.
- `adhdinner/table.py` – builds the tree and grid.
  - Each instruction sentence is one operation, labelled with its main cooking verb plus any time or temperature.
  - A step uses the ingredients it names, in list order; ingredients no step mentions join their list neighbour.
  - "Meanwhile" or "in a separate bowl" starts a side branch that rejoins at the next step.
  - "Preheat the oven" and similar prep become a "Before you start" note.
- `adhdinner/app.py`, `db.py`, `templates/` – the Flask site and SQLite storage.

The rules will mislabel some recipes (for example a step that says "crumbs" for breadcrumbs). That's what the editable lists on the preview page are for.
