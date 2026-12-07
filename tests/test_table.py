from pathlib import Path

from adhdinner.parse import recipe_from_html, recipe_from_text
from adhdinner.table import Node, build, count_ops, grid, ingredient_keywords

FIXTURES = Path(__file__).parent / "fixtures"


def shape(node: Node):
    """Tree as nested tuples of op labels, with ingredients as their first word."""
    if node.is_leaf:
        return node.label.split()[0]
    return (node.label, *[shape(c) for c in node.children])


def soup():
    return recipe_from_html((FIXTURES / "garlic_soup.html").read_text(encoding="utf-8"),
                            "https://example.com/garlic-soup")


def test_jsonld_parsing():
    r = soup()
    assert r.title == "50 Clove Garlic Soup"
    assert r.source_name == "Example Eats"
    assert (r.servings, r.prep_time, r.cook_time) == ("5", "20 min", "25 min")
    assert r.image_url == "https://example.com/soup.jpg"
    assert len(r.ingredients) == 13
    assert r.ingredients[1].startswith("1 2/3 cups / 250g peeled garlic cloves (50–60)")
    assert r.steps[-1] == "Ladle soup into bowls, sprinkle with crumbs and serve hot."


def test_garlic_soup_matches_cooking_for_engineers_table():
    r = soup()
    result = build(r.ingredients, r.steps)
    assert shape(result.tree) == (
        "serve hot",
        ("blend until smooth",
         ("simmer 1 min",
          ("simmer 15 min",
           ("cook 1 min",
            ("cook 2 min",
             ("cook 5 min", ("melt", "3"), "1"),
             "1"),
            "1.5"),
           "3", "3", "2", "1/8"),
          "1/2")),
        ("toss", ("fry 3 min", ("mix", "2/3", "3", "1/8")), "2"),
    )
    rows, width = grid(result.tree)
    assert width == 9
    assert count_ops(result.tree) == 11
    assert len(rows) == 13
    # Every row fills the full width once rowspans are accounted for.
    occupied = [[False] * width for _ in rows]
    for r_i, row in enumerate(rows):
        c = 0
        for cell in row:
            while occupied[r_i][c]:
                c += 1
            for dr in range(cell.rowspan):
                for dc in range(cell.colspan):
                    assert not occupied[r_i + dr][c + dc]
                    occupied[r_i + dr][c + dc] = True
            c += cell.colspan
    assert all(all(row) for row in occupied)


def test_paste_with_page_junk():
    r = recipe_from_text((FIXTURES / "pancakes_paste.txt").read_text(encoding="utf-8"))
    assert r.title == "Fluffy Pancakes"
    assert (r.servings, r.prep_time, r.cook_time) == ("4", "5 min", "15 min")
    assert r.ingredients[0] == "1 1/2 cups all-purpose flour"
    assert "Maple syrup, to serve" in r.ingredients
    assert "Metric" not in r.ingredients and "Toppings:" not in r.ingredients
    assert len(r.steps) == 5 and r.steps[0].startswith("In a large bowl")
    result = build(r.ingredients, r.steps)
    assert shape(result.tree) == (
        "serve",
        ("cook 2 min",
         ("rest 5 min",
          ("stir until just combined",
           ("whisk", "1", "3", "1", "1/4"),
           ("whisk", "1", "1", "3")))),
        "Maple",
    )
    assert result.notes == ["Heat a lightly oiled frying pan over medium-high heat"]


def test_oven_becomes_a_note_and_branches_merge():
    result = build(
        ["2 chicken breasts", "1 tbsp olive oil", "1 tsp paprika", "1 cup rice", "2 cups water"],
        ["Preheat the oven to 200°C.",
         "Rub the chicken with oil and paprika. Roast for 25 minutes.",
         "Meanwhile, bring the water to the boil in a saucepan, add rice and simmer for 15 minutes.",
         "Slice the chicken and serve over the rice."],
    )
    assert result.notes == ["Preheat the oven to 200°C"]
    assert shape(result.tree) == (
        "slice",
        ("roast 25 min", ("rub", "2", "1", "1")),
        ("simmer 15 min", "1", "2"),
    )


def test_unmentioned_ingredient_joins_its_neighbour():
    result = build(["1 cup oats", "1 pinch cinnamon", "1 cup milk"],
                   ["Combine oats and milk in a pot and simmer for 5 minutes."])
    assert shape(result.tree) == ("simmer 5 min", "1", "1", "1")


def test_no_recognisable_steps_still_gives_a_table():
    result = build(["1 apple", "1 pear"], ["Enjoy."])
    assert shape(result.tree) == ("combine", "1", "1")


def test_ingredient_keywords():
    assert ingredient_keywords("1 2/3 cups / 250g peeled garlic cloves (50-60), roughly chopped") == {"garlic", "clove"}
    assert ingredient_keywords("1.5 kg / 3.3 lb starchy potatoes, peeled") == {"potato"}
