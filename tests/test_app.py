from pathlib import Path

import pytest

from adhdinner import parse

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ADHDINNER_DB", str(tmp_path / "test.db"))
    from adhdinner.app import app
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
    }
    location = client.post("/save", data=form).headers["Location"]
    page = client.get(location).get_data(as_text=True)
    assert "serve hot" in page and 'href="https://example.com/soup"' in page
    assert "Full recipe at Example Eats" in page
    # The original method text is not republished.
    assert "stirring regularly" not in page

    assert client.get("/random").headers["Location"] == location
    # Submitting the same link again goes to the existing recipe.
    assert client.post("/preview", data={"url": "https://example.com/soup"}).headers["Location"] == location


def test_failed_fetch_asks_for_paste(client, monkeypatch):
    def fail(url, timeout=15):
        raise parse.FetchError("Couldn't fetch that page (HTTPError).")
    monkeypatch.setattr("adhdinner.app.fetch_recipe", fail)
    resp = client.post("/preview", data={"url": "https://example.com/blocked"})
    assert resp.status_code == 422
    assert "Paste the recipe instead" in resp.get_data(as_text=True)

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
