from __future__ import annotations

from pathlib import Path

import pytest
from conftest import add_bookmark

from tweetkb.db import Store


def test_opening_a_missing_database_hard_fails_without_creating_the_file(tmp_path: Path):
    path = tmp_path / "missing.sqlite3"

    with pytest.raises(FileNotFoundError, match="tweetkb init"):
        Store(path)

    assert not path.exists()


def test_init_creates_schema_version_4_or_newer(store):
    assert store.schema_version() >= 4


def test_store_uses_wal(store):
    mode = store.conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"


def test_upsert_replaces_same_status_id_and_keeps_one_row(store):
    first = store.upsert_bookmark(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "hello",
            "links": ["https://example.com/a"],
        }
    )
    second = store.upsert_bookmark(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "hello again",
            "links": ["https://example.com/a", "https://example.com/b"],
        }
    )
    rows = store.list_bookmarks()

    assert first == second
    assert len(rows) == 1
    assert rows[0]["tweet_text"] == "hello again"
    assert [link["url"] for link in store.get_bookmark_links(first)] == [
        "https://example.com/a",
        "https://example.com/b",
    ]


def test_upsert_replaces_links_removed_from_edited_tweet(store):
    bookmark_id = store.upsert_bookmark(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "old https://example.com/old",
            "links": ["https://example.com/old"],
        }
    )
    store.upsert_bookmark(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "new without a link",
            "links": [],
        }
    )
    assert store.get_bookmark_links(bookmark_id) == []


def test_identical_upsert_is_reported_unchanged(store):
    first = store.upsert_bookmark_with_status({"status_url": "https://x.com/a/status/1", "tweet_text": "hello"})
    second = store.upsert_bookmark_with_status({"status_url": "https://x.com/a/status/1", "tweet_text": "hello"})

    assert first is not None
    assert second == (first[0], False)


def test_volatile_raw_text_and_link_order_do_not_mark_a_semantic_change(store):
    first = store.upsert_bookmark_with_status(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "hello",
            "raw_text": "hello 2 replies 5 likes",
            "links": ["https://example.com/post"],
        }
    )
    second = store.upsert_bookmark_with_status(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "hello",
            "raw_text": "hello 9 replies 12 likes",
            "links": ["https://example.com/post#install"],
        }
    )

    assert first is not None
    assert second == (first[0], False)
    row = store.get_bookmark_by_status("1")
    assert row is not None
    assert row["raw_text"] == "hello 9 replies 12 likes"


def test_supplied_captured_at_is_stored(store):
    store.upsert_bookmark_with_status(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "first",
            "captured_at": "2026-05-08T10:00:00+00:00",
        }
    )

    row = store.get_bookmark_by_status("1")
    assert row["captured_at"] == "2026-05-08T10:00:00+00:00"


def test_supplied_collection_source_is_stored(store):
    bookmark_id = store.upsert_bookmark(
        {
            "status_url": "https://x.com/a/status/1",
            "tweet_text": "hello",
            "collection_source": "apple-events",
        }
    )

    row = store.get_bookmark(bookmark_id)
    assert row["collection_source"] == "apple-events"


def test_stats_count_the_inserted_author(store):
    add_bookmark(store, "1", "hello", handle="alice")
    stats = store.stats()

    assert stats["total"] == 1
    assert stats["needs_review"] == 1
    assert stats["top_authors"][0]["handle"] == "alice"
    assert stats["top_authors"][0]["count"] == 1


def test_content_enrichment_roundtrip(store):
    bookmark_id = add_bookmark(store, "1", "hello", handle="alice")
    store.set_content_enrichment(
        bookmark_id,
        source_url="https://x.com/alice/status/1",
        source_type="x-status",
        title="Full post",
        content_text="longer captured body",
    )
    rows = store.get_content_enrichments(bookmark_id)

    assert len(rows) == 1
    assert rows[0]["content_text"] == "longer captured body"
    assert rows[0]["source_type"] == "x-status"


def test_mark_seen_sets_active_and_last_seen(store):
    bookmark_id = add_bookmark(store, "1", "hello", handle="alice")
    store.conn.execute("UPDATE bookmarks SET is_active = 0 WHERE id = ?", (bookmark_id,))
    store._commit()

    assert store.mark_seen(["1"], "2026-11-22T12:00:00+00:00") == 1

    row = store.get_bookmark_by_status("1")
    assert row["is_active"] == 1
    assert row["last_seen_at"] == "2026-11-22T12:00:00+00:00"
    assert store.list_bookmarks()[0]["status_id"] == "1"


def test_reconcile_active_retires_unseen_rows_but_keeps_history(store):
    add_bookmark(store, "1", "kept", handle="alice")
    add_bookmark(store, "2", "retired", handle="bob")

    inactive = store.reconcile_active(["1"], "2026-11-22T12:00:00+00:00")

    kept = store.get_bookmark_by_status("1")
    retired = store.get_bookmark_by_status("2")
    assert inactive == 1
    assert kept["is_active"] == 1
    assert kept["last_seen_at"] == "2026-11-22T12:00:00+00:00"
    assert retired["is_active"] == 0
    assert retired["last_seen_at"] != "2026-11-22T12:00:00+00:00"
    assert [row["status_id"] for row in store.list_bookmarks()] == ["1"]
    assert {row["status_id"] for row in store.list_bookmarks(include_inactive=True)} == {"1", "2"}
    assert store.stats()["active"] == 1
    assert store.stats()["inactive"] == 1


def test_clusters_and_projects_ignore_archived_membership(store):
    bookmark_id = add_bookmark(store, "1", "kept", handle="alice")
    now = "2026-11-22T12:00:00+00:00"
    store.conn.execute(
        "INSERT INTO clusters (slug, label, method, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        ("cluster-a", "Cluster A", "keyword", now, now),
    )
    cluster_id = store.conn.execute("SELECT id FROM clusters WHERE slug='cluster-a'").fetchone()["id"]
    store.conn.execute(
        "INSERT INTO cluster_members (cluster_id, bookmark_id, score) VALUES (?, ?, ?)",
        (cluster_id, bookmark_id, 0.9),
    )
    store.conn.execute(
        """INSERT INTO project_ideas
           (slug, title, one_liner, source_cluster_id, confidence, status, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, 'candidate', ?, ?)""",
        ("project-a", "Project A", "one", cluster_id, 0.8, now, now),
    )
    project_id = store.conn.execute("SELECT id FROM project_ideas WHERE slug='project-a'").fetchone()["id"]
    store.conn.execute(
        "INSERT INTO project_sources (project_id, bookmark_id, role) VALUES (?, ?, 'evidence')",
        (project_id, bookmark_id),
    )
    store._commit()

    assert store.stats()["clusters"] == 1
    assert store.stats()["project_candidates"] == 1
    assert [row["slug"] for row in store.get_clusters()] == ["cluster-a"]
    assert [row["slug"] for row in store.get_projects()] == ["project-a"]

    store.reconcile_active(["missing"], now)

    assert store.stats()["clusters"] == 0
    assert store.stats()["project_candidates"] == 0
    assert store.get_clusters() == []
    assert store.get_projects() == []
    assert store.get_cluster_members(cluster_id) == []
    assert store.get_project_sources(project_id) == []
    assert len(store.get_clusters(active_only=False)) == 1
    assert len(store.get_projects(active_only=False)) == 1


def test_list_bookmarks_combines_category_and_fts_filters(store):
    bookmark_id = add_bookmark(store, "1", "rust ownership notes")
    store.set_classifications(
        bookmark_id,
        [{"slug": "agent-tools", "confidence": 0.9}],
        primary="agent-tools",
        confidence=0.9,
    )

    rows = store.list_bookmarks(category="agent-tools", q="rust")

    assert [row["status_id"] for row in rows] == ["1"]
    assert rows[0]["category"] == "agent-tools"
    assert rows[0]["confidence"] == 0.9
    assert [row["status_id"] for row in store.list_bookmarks(q="rust!!!")] == ["1"]
    assert store.list_bookmarks(limit=0) == []


def test_upsert_link_populates_tracking_free_normalized_url(store):
    link_id = store.upsert_link("https://example.com/post?utm_source=x&ref_src=twsrc%5Etfw")
    row = store.conn.execute(
        "SELECT url, normalized_url FROM links WHERE id = ?", (link_id,)
    ).fetchone()

    assert row["url"] == "https://example.com/post?utm_source=x&ref_src=twsrc%5Etfw"
    assert row["normalized_url"] == "https://example.com/post"
