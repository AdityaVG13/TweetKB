from __future__ import annotations

import http.client
import json
import socket
import threading
from http.server import ThreadingHTTPServer

import pytest
from conftest import add_bookmark

from tweetkb.server import (
    MAX_BODY_BYTES,
    ReviewServer,
    _bookmark_payload,
    host_header_allowed,
    origin_allowed,
)


def test_bookmark_payload_uses_normalized_tables(store):
    bookmark_id = store.upsert_bookmark(
        {
            "status_id": "1",
            "status_url": "https://x.com/alice/status/1",
            "author_handle": "alice",
            "tweet_text": "rust notes",
        }
    )
    assert bookmark_id is not None
    store.set_classifications(
        bookmark_id,
        [{"slug": "coding", "confidence": 0.8}],
        primary="coding",
        confidence=0.8,
    )

    payload = _bookmark_payload(store, store.get_bookmark(bookmark_id))

    assert payload["category"] == "coding"
    assert payload["confidence"] == 0.8
    assert payload["links"] == []
    assert payload["entities"] == []
    assert payload["use_cases"] == []


def test_host_header_allowed_accepts_only_local_names_and_ips():
    assert host_header_allowed("localhost:8765", "127.0.0.1", 8765)
    assert host_header_allowed("127.0.0.1:8765", "127.0.0.1", 8765)
    assert host_header_allowed("[::1]:8765", "127.0.0.1", 8765)
    assert host_header_allowed("192.168.1.5:8765", "127.0.0.1", 8765)
    assert host_header_allowed("127.0.0.1", "127.0.0.1", 8765)
    assert host_header_allowed(f"{socket.gethostname()}:8765", "0.0.0.0", 8765)
    assert not host_header_allowed("evil.example", "127.0.0.1", 8765)
    assert not host_header_allowed("127.0.0.1:9999", "127.0.0.1", 8765)
    assert not host_header_allowed("", "127.0.0.1", 8765)


def test_origin_allowed_requires_same_origin_for_browser_writes():
    assert origin_allowed(None, "127.0.0.1:8765", 8765)
    assert origin_allowed("http://127.0.0.1:8765", "127.0.0.1:8765", 8765)
    assert origin_allowed("http://localhost:8765", "localhost:8765", 8765)
    assert not origin_allowed("http://evil.example", "127.0.0.1:8765", 8765)
    assert not origin_allowed("http://127.0.0.1:9999", "127.0.0.1:8765", 8765)
    assert not origin_allowed("null", "127.0.0.1:8765", 8765)


@pytest.fixture
def review_port(db_path):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), ReviewServer(db_path).handler())
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield int(httpd.server_port)
    finally:
        httpd.shutdown()
        thread.join(timeout=5)
        httpd.server_close()


def _call(port, method, path, *, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def test_review_server_rejects_foreign_host_headers(store, review_port):
    bookmark_id = add_bookmark(store, "11", "rust notes")

    status, raw = _call(
        review_port,
        "GET",
        "/api/bookmarks",
        headers={"Host": "evil.example"},
    )

    assert status == 403
    assert json.loads(raw) == {"error": "invalid host"}

    status, raw = _call(
        review_port,
        "GET",
        "/api/bookmarks",
        headers={"Host": f"127.0.0.1:{review_port}"},
    )
    assert status == 200
    payload = json.loads(raw)
    assert [row["id"] for row in payload["bookmarks"]] == [bookmark_id]


def test_review_server_rejects_cross_origin_posts(store, review_port):
    bookmark_id = add_bookmark(store, "11", "rust notes")
    before = dict(store.get_bookmark(bookmark_id))
    path = f"/api/bookmarks/{bookmark_id}"
    body = json.dumps({"needs_review": False, "review_note": "checked"})

    status, raw = _call(
        review_port,
        "POST",
        path,
        body=body,
        headers={
            "Content-Type": "application/json",
            "Origin": "http://evil.example",
        },
    )
    assert status == 403
    assert json.loads(raw) == {"error": "cross-origin request refused"}
    after = store.get_bookmark(bookmark_id)
    assert after["needs_review"] == before["needs_review"]
    assert after["review_note"] == before["review_note"]

    status, raw = _call(
        review_port,
        "POST",
        path,
        body=json.dumps({"needs_review": False, "review_note": "checked"}),
        headers={
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{review_port}",
        },
    )
    assert status == 200
    assert json.loads(raw) == {"ok": True}
    row = store.get_bookmark(bookmark_id)
    assert not row["needs_review"]
    assert row["review_note"] == "checked"


def test_review_server_requires_json_content_type(store, review_port):
    bookmark_id = add_bookmark(store, "11", "rust notes")
    before = dict(store.get_bookmark(bookmark_id))

    status, raw = _call(
        review_port,
        "POST",
        f"/api/bookmarks/{bookmark_id}",
        body=json.dumps({"needs_review": False, "review_note": "checked"}),
        headers={"Content-Type": "text/plain"},
    )

    assert status == 415
    assert json.loads(raw) == {"error": "content-type must be application/json"}
    after = store.get_bookmark(bookmark_id)
    assert after["needs_review"] == before["needs_review"]
    assert after["review_note"] == before["review_note"]


def test_review_server_rejects_oversized_bodies(store, review_port):
    bookmark_id = add_bookmark(store, "11", "rust notes")

    status, raw = _call(
        review_port,
        "POST",
        f"/api/bookmarks/{bookmark_id}",
        body=b"",
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(MAX_BODY_BYTES + 1),
        },
    )

    assert status == 413
    assert json.loads(raw) == {"error": "request body too large"}
