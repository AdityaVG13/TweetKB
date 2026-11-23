from __future__ import annotations

from conftest import add_bookmark

from tweetkb.db import Store
from tweetkb.projects import generate_projects


def test_projects_skip_cluster_without_primary_classifications(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    ids = [
        add_bookmark(store, "1", "one", handle="alice"),
        add_bookmark(store, "2", "two", handle="alice"),
        add_bookmark(store, "3", "three", handle="alice"),
    ]
    store.conn.execute(
        """
        INSERT INTO clusters(slug, label, summary, method, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        ("unclassified", "Unclassified", "", "test", "2026-01-01", "2026-01-01"),
    )
    cluster_id = int(store.conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    for bookmark_id in ids:
        store.conn.execute(
            "INSERT INTO cluster_members(cluster_id, bookmark_id, score) VALUES (?, ?, 0.5)",
            (cluster_id, bookmark_id),
        )
    store.conn.commit()

    result = generate_projects(store)
    store.close()

    assert result == {"projects_created": 0, "evidence_added": 0}


def test_projects_drop_evidence_that_left_the_source_cluster(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    ids = [
        add_bookmark(store, "1", "one", handle="alice"),
        add_bookmark(store, "2", "two", handle="alice"),
        add_bookmark(store, "3", "three", handle="alice"),
    ]
    for bookmark_id in ids:
        store.conn.execute(
            """INSERT INTO classifications
               (bookmark_id, category_slug, confidence, method, rationale, is_primary, created_at)
               VALUES (?, 'ai-agents', 0.9, 'test', '', 1, '2026-01-01')""",
            (bookmark_id,),
        )
    store.conn.execute(
        """INSERT INTO clusters(slug, label, summary, method, created_at, updated_at)
           VALUES ('cluster', 'Cluster', '', 'heuristic', '2026-01-01', '2026-01-01')"""
    )
    cluster_id = int(store.conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    for bookmark_id in ids:
        store.conn.execute(
            "INSERT INTO cluster_members(cluster_id, bookmark_id, score) VALUES (?, ?, 0.5)",
            (cluster_id, bookmark_id),
        )
    store.conn.commit()

    generate_projects(store)
    assert store.conn.execute("SELECT count(*) FROM project_sources").fetchone()[0] == 3

    store.conn.execute(
        "DELETE FROM cluster_members WHERE cluster_id = ? AND bookmark_id = ?",
        (cluster_id, ids[0]),
    )
    store.conn.commit()
    generate_projects(store)
    remaining = store.conn.execute("SELECT bookmark_id FROM project_sources ORDER BY bookmark_id").fetchall()
    store.close()

    assert [row[0] for row in remaining] == ids[1:]


def test_projects_update_by_source_cluster_when_title_changes(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    ids = [
        add_bookmark(store, "1", "one", handle="alice"),
        add_bookmark(store, "2", "two", handle="alice"),
        add_bookmark(store, "3", "three", handle="alice"),
    ]
    entity_id = store.upsert_entity("Old", "product", "test")
    assert entity_id is not None
    for bookmark_id in ids:
        store.add_bookmark_entity(bookmark_id, entity_id)
        store.conn.execute(
            """INSERT INTO classifications
               (bookmark_id, category_slug, confidence, method, rationale, is_primary, created_at)
               VALUES (?, 'ai-agents', 0.9, 'test', '', 1, '2026-01-01')""",
            (bookmark_id,),
        )
    store.conn.execute(
        """INSERT INTO clusters(slug, label, summary, method, created_at, updated_at)
           VALUES ('same-cluster', 'Same', '', 'test', '2026-01-01', '2026-01-01')"""
    )
    cluster_id = int(store.conn.execute("SELECT last_insert_rowid()").fetchone()[0])
    for bookmark_id in ids:
        store.conn.execute(
            "INSERT INTO cluster_members(cluster_id, bookmark_id, score) VALUES (?, ?, 0.5)",
            (cluster_id, bookmark_id),
        )
    store.conn.commit()

    generate_projects(store)
    first = store.conn.execute("SELECT id, slug, title FROM project_ideas").fetchall()
    assert len(first) == 1
    store.conn.execute(
        "UPDATE entities SET name = 'New', normalized_name = 'new' WHERE id = ?",
        (entity_id,),
    )
    store.conn.commit()
    generate_projects(store)
    second = store.conn.execute("SELECT id, slug, title FROM project_ideas").fetchall()
    store.close()

    assert len(second) == 1
    assert second[0]["id"] == first[0]["id"]
    assert second[0]["slug"] == first[0]["slug"]
    assert second[0]["title"] != first[0]["title"]

