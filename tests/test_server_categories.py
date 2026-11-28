"""Review UI category endpoints: dynamic labels plus add/remove."""

import json

from conftest import add_bookmark, api_call

HEADERS = {"Content-Type": "application/json"}


def _post(port, payload):
    status, raw = api_call(port, "POST", "/api/categories", body=json.dumps(payload), headers=HEADERS)
    return status, json.loads(raw or b"{}")


def test_categories_list_includes_custom(store, review_port):
    store.add_custom_category("gardening", keywords=("garden",))

    status, raw = api_call(review_port, "GET", "/api/bookmarks")
    assert status == 200
    payload = json.loads(raw)

    assert payload["categories"]["gardening"] == "Gardening"
    assert "gardening" in payload["custom_categories"]
    assert payload["categories"]["coding"] == "Coding"


def test_categories_add_and_remove_roundtrip(store, review_port):
    status, payload = _post(review_port, {"action": "add", "slug": "gardening", "keywords": "garden,plants"})
    assert status == 200
    assert payload == {"ok": True, "slug": "gardening"}
    assert store.get_category("gardening") is not None

    status, payload = _post(review_port, {"action": "add", "slug": "coding"})
    assert status == 400
    assert "built in" in payload["error"]

    status, payload = _post(review_port, {"action": "remove", "slug": "gardening"})
    assert status == 200
    assert payload == {"ok": True}
    assert store.get_category("gardening") is None

    status, payload = _post(review_port, {"action": "remove", "slug": "coding"})
    assert status == 400
    assert "built in" in payload["error"]


def test_categories_web_add_refreshes_and_remove_cleans_labels(store, review_port):
    add_bookmark(store, "9", "my soil mix for tomato plants", handle="alice")

    status, payload = _post(review_port, {"action": "add", "slug": "gardening", "keywords": "soil"})
    assert status == 200
    slugs = {row["category_slug"] for row in store.conn.execute("SELECT category_slug FROM classifications")}
    assert "gardening" in slugs

    status, payload = _post(review_port, {"action": "remove", "slug": "gardening"})
    assert status == 200
    slugs = {row["category_slug"] for row in store.conn.execute("SELECT category_slug FROM classifications")}
    assert "gardening" not in slugs
