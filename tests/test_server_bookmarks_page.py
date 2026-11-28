"""Paged, sortable /api/bookmarks and batched payload hydration."""

from __future__ import annotations

import json

from conftest import add_bookmark, api_call

from tweetkb.server import _bookmark_payload, _bookmark_payloads


def _seed(store, n=8):
    ids = []
    for i in range(n):
        bid = add_bookmark(
            store,
            status_id=str(1000 + i),
            text=f"benchmark note number {i} about coding and models",
            handle="bench",
            links=(f"https://example.com/{i}",),
            captured_at=f"2026-11-{10 + (i % 15):02d}T00:00:00+00:00",
        )
        store.set_classifications(
            bid,
            [{"slug": "coding", "confidence": 0.2 + 0.08 * i}],
            primary="coding",
            confidence=0.2 + 0.08 * i,
        )
        ids.append(bid)
    return ids


def _get(port, path):
    status, body = api_call(port, "GET", path)
    assert status == 200, body[:200]
    return json.loads(body)


def test_batched_payloads_match_per_row(store):
    _seed(store)
    rows = store.list_bookmarks()
    batched = _bookmark_payloads(store, rows)
    single = [_bookmark_payload(store, row) for row in rows]
    assert batched == single


def test_batched_payloads_empty(store):
    assert _bookmark_payloads(store, []) == []


def test_bookmarks_default_page_is_capped(store, review_port):
    _seed(store, 30)
    data = _get(review_port, "/api/bookmarks?limit=5")
    assert [r["id"] for r in data["bookmarks"]] != []
    assert len(data["bookmarks"]) == 5
    assert data["total"] == 30
    assert data["has_more"] is True


def test_bookmarks_pages_do_not_overlap(store, review_port):
    _seed(store, 10)
    first = _get(review_port, "/api/bookmarks?limit=4&offset=0")
    second = _get(review_port, "/api/bookmarks?limit=4&offset=4")
    assert first["has_more"] is True
    assert second["has_more"] is True
    ids_first = {r["id"] for r in first["bookmarks"]}
    ids_second = {r["id"] for r in second["bookmarks"]}
    assert ids_first & ids_second == set()
    last = _get(review_port, "/api/bookmarks?limit=4&offset=8")
    assert len(last["bookmarks"]) == 2
    assert last["has_more"] is False


def test_bookmarks_sort_confidence_asc(store, review_port):
    _seed(store, 6)
    data = _get(review_port, "/api/bookmarks?sort=confidence_asc&limit=50")
    confs = [r["confidence"] for r in data["bookmarks"]]
    assert confs == sorted(confs)


def test_bookmarks_sort_confidence_desc(store, review_port):
    _seed(store, 6)
    data = _get(review_port, "/api/bookmarks?sort=confidence_desc&limit=50")
    confs = [r["confidence"] for r in data["bookmarks"]]
    assert confs == sorted(confs, reverse=True)


def test_bookmarks_bad_sort_is_400(review_port):
    status, _ = api_call(review_port, "GET", "/api/bookmarks?sort=bogus")
    assert status == 400
