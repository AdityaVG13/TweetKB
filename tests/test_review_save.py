"""POST /api/bookmarks/<id> returns the updated payload for in-place UI saves."""

from __future__ import annotations

import json

from conftest import add_bookmark, api_call


def _post(port, bookmark_id, body):
    status, raw = api_call(
        port,
        "POST",
        f"/api/bookmarks/{bookmark_id}",
        body=json.dumps(body),
        headers={"content-type": "application/json"},
    )
    assert status == 200, raw[:200]
    return json.loads(raw)


def test_review_post_returns_updated_bookmark(store, review_port):
    bookmark_id = add_bookmark(store, status_id="7", text="review me", handle="alice")
    before = _post(review_port, bookmark_id, {"needs_review": True, "review_note": ""})
    assert before["ok"] is True
    assert before["bookmark"]["needs_review"]
    assert before["stats"]["needs_review"] == 1

    after = _post(
        review_port, bookmark_id, {"needs_review": False, "review_note": "done"}
    )
    assert not after["bookmark"]["needs_review"]
    assert after["bookmark"]["review_note"] == "done"
    assert after["bookmark"]["id"] == bookmark_id
    assert after["stats"]["needs_review"] == 0


def test_review_post_keeps_category_payload(store, review_port):
    bookmark_id = add_bookmark(store, status_id="8", text="coding notes", handle="bob")
    store.set_classifications(
        bookmark_id, [{"slug": "coding", "confidence": 0.9}], primary="coding", confidence=0.9
    )
    resp = _post(review_port, bookmark_id, {"needs_review": False, "review_note": ""})
    assert resp["bookmark"]["category"] == "coding"
    assert resp["bookmark"]["confidence"] == 0.9
