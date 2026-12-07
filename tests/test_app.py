from pathlib import Path

import pytest

from adhdinner import parse

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ADHDINNER_DB", str(tmp_path / "test.db"))
    from adhdinner.app import app
    from adhdinner import app as app_module
    app_module._hits.clear()
    return app.test_client()


def fake_fetch(url, timeout=15):
    return parse.recipe_from_html((FIXTURES / "garlic_soup.html").read_text(encoding="utf-8"), url)


def test_submit_by_url_then_random(client, monkeypatch):
    monkeypatch.setattr("adhdinner.app.fetch_recipe", fake_fetch)
    assert client.get("/random").headers["Location"].endswith("/add")

    page = client.post("/preview", data={"url": "https://example.com/soup"}).get_data(as_text=True)
    assert "simmer 15 min" in page and "Save to ADHDinner" in page

    form = {
        "url": "https://example.com/soup", "title": "50 Clove Garlic Soup",
        "source_name": "Example Eats", "ingredients": "\n".join(fake_fetch("x").ingredients),
        "steps": "\n".join(fake_fetch("x").steps), "submitted_by": "Sam",
        "image_url": fake_fetch("x").image_url, "prep_time": "20 min",
    }
    thanks = client.post("/save", data=form).headers["Location"]
    assert thanks.endswith("/thanks/1")
    thanks_page = client.get(thanks).get_data(as_text=True)
    assert "Thank you!" in thanks_page and "confetti.js" in thanks_page
    assert 'href="/r/1"' in thanks_page and 'href="/add"' in thanks_page and "Share another one" in thanks_page
    location = thanks.replace("/thanks/", "/r/")
    page = client.get(location).get_data(as_text=True)
    assert "serve hot" in page and 'href="https://example.com/soup"' in page
    assert "Full recipe at Example Eats" in page
    # The original method text is not republished.
    assert "stirring regularly" not in page

    # "Pick for me" lands on the card (photo + prep time), not the recipe itself.
    card_url = client.get("/random").headers["Location"]
    assert card_url == location.replace("/r/", "/c/")
    card = client.get(card_url).get_data(as_text=True)
    assert 'src="https://example.com/soup.jpg"' in card and "Prep 20 min" in card
    assert f'href="{location}"' in card and "serve hot" not in card
    assert "Full recipe at Example Eats &rarr;" in page and 'class="button" href="https://example.com/soup"' not in page
    # Submitting the same link again goes to the existing recipe.
    assert client.post("/preview", data={"url": "https://example.com/soup"}).headers["Location"] == location


def test_failed_fetch_asks_for_paste(client, monkeypatch):
    def fail(url, timeout=15):
        raise parse.FetchError("Couldn't fetch that page (HTTPError).")
    monkeypatch.setattr("adhdinner.app.fetch_recipe", fail)
    resp = client.post("/preview", data={"url": "https://example.com/blocked", "submitted_by": "Sam"})
    assert resp.status_code == 422
    body = resp.get_data(as_text=True)
    assert "Paste the recipe instead" in body
    assert 'value="https://example.com/blocked"' in body and 'value="Sam"' in body  # kept for the paste route

    paste = (FIXTURES / "pancakes_paste.txt").read_text(encoding="utf-8")
    page = client.post("/preview", data={"url": "https://example.com/blocked", "pasted": paste}).get_data(as_text=True)
    assert "stir until just combined" in page


def test_save_requires_a_web_link(client):
    form = {"title": "X", "url": "javascript:alert(1)", "ingredients": "1 egg", "steps": "Fry the egg."}
    assert client.post("/save", data=form).status_code == 400
    assert client.post("/save", data={**form, "url": ""}).status_code == 400


def test_private_addresses_are_refused():
    with pytest.raises(parse.FetchError):
        parse.fetch_html("http://127.0.0.1:8080/")
    with pytest.raises(parse.FetchError):
        parse.fetch_html("file:///etc/passwd")


def test_dietary_tags_and_filtered_random(client):
    base = {"title": "Soup", "ingredients": "1 onion", "steps": "Fry the onion."}
    client.post("/save", data={**base, "url": "https://example.com/a", "tags": ["vegan", "gluten-free", "bogus"]})
    client.post("/save", data={**base, "title": "Meat", "url": "https://example.com/b"})

    page = client.get("/r/1").get_data(as_text=True)
    assert "Vegan" in page and "Vegetarian" in page and "Gluten free" in page and "bogus" not in page
    assert "Vegetarian" not in client.get("/r/2").get_data(as_text=True)

    for _ in range(5):  # filtered random only ever returns the tagged recipe
        assert client.get("/random?diet=vegetarian").headers["Location"].startswith("/c/1")
    listing = client.get("/all?diet=gluten-free").get_data(as_text=True)
    assert "Soup" in listing and "Meat" not in listing
    assert client.get("/random?diet=vegetarian&not=1").headers["Location"].startswith("/c/1")  # only match


def test_old_database_gets_tags_column(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE recipes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
                 "source_url TEXT NOT NULL DEFAULT '', source_name TEXT NOT NULL DEFAULT '', "
                 "servings TEXT NOT NULL DEFAULT '', prep_time TEXT NOT NULL DEFAULT '', "
                 "cook_time TEXT NOT NULL DEFAULT '', table_json TEXT NOT NULL, "
                 "submitted_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
    conn.commit(); conn.close()
    monkeypatch.setenv("ADHDINNER_DB", str(path))
    from adhdinner import db
    assert db.count() == 0
    assert db.add({"tree": None}, title="X", tags="vegan") == 1
    assert db.get(1)["tags"] == ["vegan"]


def test_preview_layout_and_bold_units(client, monkeypatch):
    monkeypatch.setattr("adhdinner.app.fetch_recipe", fake_fetch)
    page = client.post("/preview", data={"url": "https://example.com/soup"}).get_data(as_text=True)
    assert "Please review" in page and "Edit</summary>" in page
    assert "<em>cups</em>" in page and "<em>tbsp</em>" in page
    assert '<input type="hidden" name="url"' in page          # link shown, not editable
    assert "<details class=\"edit\" open" not in page         # edit is collapsed when nothing is missing
    # With no link (paste), the edit box opens and asks for one.
    paste = (FIXTURES / "pancakes_paste.txt").read_text(encoding="utf-8")
    page = client.post("/preview", data={"pasted": paste}).get_data(as_text=True)
    assert 'class="edit" open' in page and "Link to the original recipe (required)" in page


def test_pick_again_keeps_the_diet(client):
    client.post("/save", data={"title": "A", "url": "https://example.com/a", "ingredients": "1 egg",
                               "steps": "Fry the egg.", "tags": "vegan"})
    card = client.get("/c/1?diet=vegan").get_data(as_text=True)
    assert "diet=vegan" in card and "not=1" in card


def test_default_database_is_inside_the_project(monkeypatch):
    monkeypatch.delenv("ADHDINNER_DB", raising=False)
    from adhdinner import db
    path = Path(db.db_path())
    assert path.parts[-2:] == ("instance", "adhdinner.db") and (path.parent.parent / "adhdinner").is_dir()


def test_blocked_site_message(monkeypatch):
    class Resp:
        status_code, headers, encoding = 403, {}, "utf-8"
        def close(self): pass
    monkeypatch.setattr(parse, "_check_public", lambda url: None)
    monkeypatch.setattr(parse.requests, "get", lambda *a, **k: Resp())
    with pytest.raises(parse.FetchError, match="Paste the recipe text instead"):
        parse.fetch_html("https://example.com/x")


def test_only_the_ingredient_name_is_bold():
    from adhdinner.app import ingredient_html
    assert str(ingredient_html("1 small brown or yellow onion, diced small")) == \
        "1 small brown or yellow <strong>onion</strong>, diced small"
    assert str(ingredient_html("3 tbsp / 50g unsalted butter")) == \
        "3 <em>tbsp</em> / 50g unsalted <strong>butter</strong>"
    assert str(ingredient_html("1 2/3 cups / 250g peeled garlic cloves (50–60), roughly chopped")) == \
        "1 2/3 <em>cups</em> / 250g peeled <strong>garlic</strong> <strong>cloves</strong> (50–60), roughly chopped"
    assert "<script>" not in str(ingredient_html("1 <script>onion</script>"))


def test_preview_has_title_above_link_and_photo_instructions(client, monkeypatch):
    monkeypatch.setattr("adhdinner.app.fetch_recipe", fake_fetch)
    page = client.post("/preview", data={"url": "https://example.com/soup"}).get_data(as_text=True)
    assert 'name="title" value="50 Clove Garlic Soup"' in page
    assert page.index('name="title"') < page.index("Original recipe:")
    assert page.index('name="title"') < page.index("<summary>")  # title is not hidden in the edit box
    assert "Copy image address" in page


def test_home_page_copy(client):
    page = client.get("/").get_data(as_text=True)
    assert "What's for dinner?" in page and "Share a recipe" in page and "All recipes" in page
    assert "diminish distractions" in page


def test_about_page(client):
    page = client.get("/about").get_data(as_text=True)
    assert "decision fatigue" in page and "Resources" in page
    assert 'href="https://www.reddit.com/r/ADHD/"' in page and 'href="https://www.youtube.com/@HowtoADHD"' in page
    assert 'href="/about"' in client.get("/").get_data(as_text=True)


FORM_URL = "https://docs.google.com/forms/d/e/1FAIpQLSe0Vfloptp1KFf5ue1PLbJhNZ45oQTNqByRBxZn40HC-zcMqA/viewform?usp=header"


def test_all_recipes_shows_info(client):
    client.post("/save", data={"title": "Soup", "url": "https://example.com/a", "ingredients": "1 onion",
                               "steps": "Fry the onion.", "prep_time": "10 min", "cook_time": "20 min",
                               "servings": "4", "source_name": "Example Eats", "tags": "vegan"})
    client.post("/save", data={"title": "Plain", "url": "https://example.com/b", "ingredients": "1 egg",
                               "steps": "Fry the egg."})
    page = client.get("/all").get_data(as_text=True)
    assert "Prep 10 min · Cook 20 min · Serves 4 · Example Eats" in page
    assert "Vegan" in page and "Vegetarian" in page
    assert "Plain" in page


def test_feedback_credit_roadmap_and_resources(client):
    about = client.get("/about").get_data(as_text=True)
    assert f'href="{FORM_URL}"' in about
    assert 'href="https://shalomshore.com"' in about and "Shalom Shore" in about
    assert "Roadmap" in about and "save your favorite recipes" in about
    for text in ("ADHD</h3>", "General cooking</h3>", "Depression Cooking", "Good and Cheap",
                 "https://www.budgetbytes.com/", "https://leannebrown.com/"):
        assert text in about
    for path in ("/", "/all", "/add"):  # footer is on every page
        footer = client.get(path).get_data(as_text=True)
        assert f'href="{FORM_URL}"' in footer and "Site built by" in footer


def test_submission_asks_for_mains_only(client):
    assert "Main dishes only" in client.get("/add").get_data(as_text=True)


def test_preview_title_label_has_no_word_recipe(client, monkeypatch):
    monkeypatch.setattr("adhdinner.app.fetch_recipe", fake_fetch)
    page = client.post("/preview", data={"url": "https://example.com/soup"}).get_data(as_text=True)
    assert "Recipe title" not in page and 'class="title-field">Title' in page


def test_analytics_tag_only_with_valid_id(client, monkeypatch):
    monkeypatch.delenv("GA_MEASUREMENT_ID", raising=False)
    assert "googletagmanager" not in client.get("/").get_data(as_text=True)
    monkeypatch.setenv("GA_MEASUREMENT_ID", "G-89QG63J4RJ")
    assert "id=G-89QG63J4RJ" in client.get("/").get_data(as_text=True)
    monkeypatch.setenv("GA_MEASUREMENT_ID", "\"><script>")
    assert "googletagmanager" not in client.get("/").get_data(as_text=True)


def test_rate_limit_on_preview(client):
    codes = [client.post("/preview", data={}).status_code for _ in range(11)]
    assert codes[:10] == [422] * 10
    last = client.post("/preview", data={})
    assert last.status_code == 429 and int(last.headers["Retry-After"]) > 0
    # a different client IP is unaffected, and reads are never limited
    assert client.post("/preview", data={}, headers={"Fly-Client-IP": "203.0.113.9"}).status_code == 422
    assert client.get("/").status_code == 200
