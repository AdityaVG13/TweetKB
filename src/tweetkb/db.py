from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .migrations import migrate
from .normalize import normalize_collected_item
from .review import ReviewState, parse_review_state, state_is_queued
from .util import (
    NOISE_LINK_HOSTS,
    ensure_dir,
    extract_status_id,
    normalize_link_url,
    normalize_status_url,
    stable_hash,
)

DEFAULT_DB = Path("data/bookmarks.sqlite3")


def _chunks(values: list[int], size: int):
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _fts_match_query(value: str) -> str:
    terms = re.findall(r"[A-Za-z0-9_]+", value or "")
    return " ".join(f'"{term}"' for term in terms)


@dataclass(frozen=True)
class BookmarkInput:
    status_url: str | None
    author_name: str = ""
    author_handle: str = ""
    tweet_text: str = ""
    raw_text: str = ""
    created_at: str = ""
    links: tuple[str, ...] = ()


BOOKMARK_SORT_ORDERS = {
    "posted": "b.captured_at DESC, b.id DESC",
    "confidence_desc": "confidence DESC, b.captured_at DESC, b.id DESC",
    "confidence_asc": "confidence ASC, b.captured_at DESC, b.id DESC",
}


def _bookmark_filter_clauses(
    category: str | None,
    needs_review: bool | None,
    q: str | None,
    review_state,
    include_inactive: bool,
) -> tuple[list[str], list[str], list[Any]]:
    params: list[Any] = []
    where = ["b.is_deleted = 0"]
    joins: list[str] = []
    if not include_inactive:
        where.append("b.is_active = 1")
    if category:
        where.append("c.category_slug = ?")
        params.append(category)
        joins.append("JOIN classifications c ON c.bookmark_id = b.id AND c.is_primary = 1")
    if needs_review is not None:
        where.append("b.needs_review = ?")
        params.append(1 if needs_review else 0)
    if review_state:
        where.append("b.review_state = ?")
        params.append(parse_review_state(review_state).value)
    if q:
        joins.append("JOIN bookmarks_fts ON bookmarks_fts.rowid = b.id")
        match_query = _fts_match_query(q)
        if match_query:
            where.append("bookmarks_fts MATCH ?")
            params.append(match_query)
        else:
            where.append("0")
    return joins, where, params

class Store:
    def __init__(self, path: Path = DEFAULT_DB, *, create: bool = False):
        self.path = Path(path)
        exists = self.path.exists()
        if not exists and not create:
            raise FileNotFoundError(f"database not found: {self.path}\nRun `tweetkb init` first.")
        if not exists:
            ensure_dir(self.path.parent)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self._defer_commit = 0

    def _commit(self) -> None:
        if self._defer_commit:
            return
        self.conn.commit()

    @contextmanager
    def transaction(self):
        # Only the outermost block commits: an inner exit must never make
        # partial work durable, or an outer rollback cannot undo it.
        outermost = self._defer_commit == 0
        self._defer_commit += 1
        try:
            yield
            if outermost:
                self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            self._defer_commit -= 1

    def close(self) -> None:
        self.conn.close()

    def select(self, sql: str, params: Sequence[object] = ()) -> list[sqlite3.Row]:
        """Run a read query. All non-Store reads go through here; nobody reaches past Store."""
        return list(self.conn.execute(sql, params))

    def scalar(self, sql: str, params: Sequence[object] = ()):
        """First column of the first row, or None."""
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row else None

    def embedding_current(self, bookmark_id: int, provider: str, analysis_hash: str) -> bool:
        row = self.conn.execute(
            "SELECT content_hash FROM embeddings WHERE bookmark_id = ? AND provider = ? ORDER BY updated_at DESC LIMIT 1",
            (bookmark_id, provider),
        ).fetchone()
        return bool(row and row["content_hash"] == analysis_hash)

    def known_status_ids(self) -> set[str]:
        try:
            rows = self.conn.execute(
                "SELECT status_id FROM bookmarks WHERE is_deleted = 0 AND is_active = 1"
            ).fetchall()
        except Exception:
            return set()
        return {str(row["status_id"]) for row in rows if row["status_id"]}

    def clear_heuristic_cluster_memberships(self) -> None:
        self.conn.execute(
            "DELETE FROM cluster_members WHERE cluster_id IN (SELECT id FROM clusters WHERE method = 'heuristic')"
        )

    def upsert_cluster(self, slug: str, label: str, summary: str, method: str, now: str) -> int:
        existing = self.conn.execute("SELECT id FROM clusters WHERE slug = ?", (slug,)).fetchone()
        if existing:
            self.conn.execute(
                "UPDATE clusters SET label=?, summary=?, updated_at=? WHERE id=?",
                (label, summary, now, int(existing["id"])),
            )
            self._commit()
            return int(existing["id"])
        self.conn.execute(
            "INSERT INTO clusters(slug, label, summary, method, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (slug, label, summary, method, now, now),
        )
        self._commit()
        return int(self.conn.execute("SELECT last_insert_rowid()").fetchone()[0])

    def add_cluster_member(self, cluster_id: int, bookmark_id: int, score: float) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO cluster_members(cluster_id, bookmark_id, score) VALUES (?, ?, ?)",
            (cluster_id, bookmark_id, score),
        )
        self._commit()

    def find_project_id_by_cluster(self, cluster_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT id FROM project_ideas WHERE source_cluster_id = ? ORDER BY id LIMIT 1",
            (cluster_id,),
        ).fetchone()
        return int(row["id"]) if row else None

    def update_project_idea(
        self,
        project_id: int,
        title: str,
        one_liner: str,
        problem: str,
        audience: str,
        why_now: str,
        impl_notes: str,
        confidence: float,
        now: str,
    ) -> None:
        self.conn.execute(
            """UPDATE project_ideas SET title=?, one_liner=?, problem=?, audience=?,
               why_now=?, implementation_notes=?, confidence=?, updated_at=? WHERE id=?""",
            (title, one_liner, problem, audience, why_now, impl_notes, confidence, now, project_id),
        )

    def insert_project_idea(
        self,
        slug: str,
        title: str,
        one_liner: str,
        problem: str,
        audience: str,
        why_now: str,
        impl_notes: str,
        cluster_id: int,
        confidence: float,
        now: str,
    ) -> int:
        self.conn.execute(
            """INSERT INTO project_ideas
               (slug, title, one_liner, problem, audience, why_now,
                implementation_notes, source_cluster_id, confidence,
                status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (slug, title, one_liner, problem, audience, why_now,
             impl_notes, cluster_id, confidence, "candidate", now, now),
        )
        self._commit()
        return int(self.conn.execute("SELECT last_insert_rowid()").fetchone()[0])

    def project_slug_exists(self, slug: str) -> bool:
        return (
            self.conn.execute("SELECT 1 FROM project_ideas WHERE slug = ?", (slug,)).fetchone()
            is not None
        )

    def add_project_source(self, project_id: int, bookmark_id: int, role: str = "evidence") -> bool:
        existing = self.conn.execute(
            "SELECT 1 FROM project_sources WHERE project_id = ? AND bookmark_id = ?",
            (project_id, bookmark_id),
        ).fetchone()
        if existing:
            return False
        self.conn.execute(
            "INSERT INTO project_sources(project_id, bookmark_id, role) VALUES (?, ?, ?)",
            (project_id, bookmark_id, role),
        )
        return True

    def prune_orphan_project_evidence(self) -> None:
        self.conn.execute(
            """
            DELETE FROM project_sources
            WHERE project_sources.role = 'evidence'
            AND EXISTS (
              SELECT 1 FROM project_ideas p
              WHERE p.id = project_sources.project_id AND p.source_cluster_id IS NOT NULL
            )
            AND NOT EXISTS (
              SELECT 1
              FROM project_ideas p
              JOIN cluster_members cm ON cm.cluster_id = p.source_cluster_id
              WHERE p.id = project_sources.project_id
                AND cm.bookmark_id = project_sources.bookmark_id
            )
            """
        )
        self._commit()

    def set_review_fields(self, bookmark_id: int, needs_review: bool, review_note: str) -> None:
        if needs_review:
            current = self.conn.execute("SELECT review_state FROM bookmarks WHERE id = ?", (bookmark_id,)).fetchone()
            if current is not None and not state_is_queued(current["review_state"] or "new"):
                needs_review = False
        self.conn.execute(
            "UPDATE bookmarks SET needs_review=?, review_note=?, updated_at=datetime('now') WHERE id=?",
            (1 if needs_review else 0, review_note, bookmark_id),
        )
        self._commit()

    def init(self) -> None:
        migrate(self.conn)

    def schema_version(self) -> int:
        try:
            row = self.conn.execute("SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1").fetchone()
            return int(row["version"]) if row else 0
        except sqlite3.OperationalError:
            return 0

    def upsert_bookmark(self, item: BookmarkInput | dict[str, Any]) -> int | None:
        result = self.upsert_bookmark_with_status(item)
        return result[0] if result else None

    def upsert_bookmark_with_status(self, item: BookmarkInput | dict[str, Any]) -> tuple[int, bool] | None:
        data = item if isinstance(item, dict) else item.__dict__
        normalized = normalize_collected_item(data)
        collection_source = data.get("collection_source") or "browser"
        if normalized:
            captured_at = data.get("captured_at") or ""
            data = dict(normalized)
            if captured_at:
                data["captured_at"] = captured_at
            data["collection_source"] = collection_source
        status_url = data.get("status_url") or data.get("url")
        status_id = data.get("status_id") or extract_status_id(status_url)
        if not status_id:
            return None
        author_handle = (data.get("author_handle") or data.get("handle") or "").lstrip("@")
        status_url = normalize_status_url(status_url, author_handle, status_id)
        tweet_text = (data.get("tweet_text") or data.get("text") or "").strip()
        raw_text = (data.get("raw_text") or tweet_text).strip()
        links = tuple(dict.fromkeys(data.get("links") or ()))
        # Hash the inputs that analysis actually consumes. raw_text carries
        # volatile X chrome and link order can change between captures; neither
        # should rewrite a row or invalidate changed-only analysis.
        semantic_links = sorted({normalize_link_url(url) for url in links if url})
        content_hash = stable_hash(
            "\n".join([status_id, tweet_text, json.dumps(semantic_links, ensure_ascii=True)])
        )
        now = datetime.now(timezone.utc).isoformat()
        captured_at = data.get("captured_at") or now

        row = self.conn.execute("SELECT id, content_hash FROM bookmarks WHERE status_id = ?", (status_id,)).fetchone()
        if row and row["content_hash"] == content_hash:
            self.conn.execute(
                "UPDATE bookmarks SET raw_text = CASE WHEN ? != '' THEN ? ELSE raw_text END, "
                "last_seen_at = ?, is_active = 1 WHERE status_id = ?",
                (raw_text, raw_text, now, status_id),
            )
            # Replace associations so links removed from an edited post do not
            # linger and keep matching/outbound filters. Keep the latest raw
            # capture without treating volatile chrome as a content change.
            self.replace_bookmark_links(int(row["id"]), links)
            self._commit()
            return int(row["id"]), False

        # Upsert author
        author_id: int | None = None
        if author_handle:
            self.conn.execute(
                """INSERT INTO authors(handle, display_name, first_seen_at, last_seen_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(handle) DO UPDATE SET
                     display_name=COALESCE(excluded.display_name, authors.display_name),
                     last_seen_at=excluded.last_seen_at""",
                (author_handle, data.get("author_name") or "", now, now),
            )
            author_row = self.conn.execute("SELECT id FROM authors WHERE handle = ?", (author_handle,)).fetchone()
            if author_row:
                author_id = int(author_row["id"])

        self.conn.execute(
            """
            INSERT INTO bookmarks (
              status_id, status_url, author_id, author_name, author_handle, tweet_text, raw_text,
              created_at, content_hash, captured_at, updated_at, collection_source,
              is_active, last_seen_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(status_id) DO UPDATE SET
              status_url=excluded.status_url,
              author_id=excluded.author_id,
              author_name=excluded.author_name,
              author_handle=excluded.author_handle,
              tweet_text=excluded.tweet_text,
              raw_text=excluded.raw_text,
              created_at=excluded.created_at,
              content_hash=excluded.content_hash,
              updated_at=datetime('now'),
              collection_source=excluded.collection_source,
              is_active=1,
              last_seen_at=excluded.last_seen_at
            """,
            (
                status_id,
                status_url,
                author_id,
                data.get("author_name") or "",
                author_handle,
                tweet_text,
                raw_text,
                data.get("created_at") or "",
                content_hash,
                captured_at,
                now,
                collection_source,
                1,
                now,
            ),
        )
        self._commit()
        saved = self.conn.execute("SELECT id FROM bookmarks WHERE status_id = ?", (status_id,)).fetchone()
        if not saved:
            return None
        bookmark_id = int(saved["id"])
        self.replace_bookmark_links(bookmark_id, links)
        return bookmark_id, True

    def _store_bookmark_links(self, bookmark_id: int, links: tuple[str, ...]) -> None:
        for url in links:
            link_id = self.upsert_link(url)
            if link_id:
                self.add_bookmark_link(bookmark_id, link_id)

    def mark_seen(self, status_ids: list[str] | set[str] | tuple[str, ...], seen_at: str | None = None) -> int:
        """Record that rows were observed in a collection pass without retiring anything."""
        ids = list(dict.fromkeys(str(status_id) for status_id in status_ids if status_id))
        if not ids:
            return 0
        timestamp = seen_at or datetime.now(timezone.utc).isoformat()
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            self.conn.execute(
                f"UPDATE bookmarks SET last_seen_at = ?, is_active = 1 "
                f"WHERE status_id IN ({placeholders})",
                (timestamp, *chunk),
            )
        self._commit()
        return len(ids)

    def reconcile_active(
        self,
        status_ids: list[str] | set[str] | tuple[str, ...],
        seen_at: str | None = None,
    ) -> int:
        """Mark live rows absent from a completed full scan as inactive.

        Returns the number of live rows currently inactive. The caller must only
        invoke this after a scan that reached the end of the bookmark feed.
        """
        ids = list(dict.fromkeys(str(status_id) for status_id in status_ids if status_id))
        if not ids:
            return self.conn.execute(
                "SELECT COUNT(*) AS n FROM bookmarks WHERE is_deleted = 0 AND is_active = 0"
            ).fetchone()["n"]
        timestamp = seen_at or datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "CREATE TEMP TABLE IF NOT EXISTS tweetkb_seen_ids (status_id TEXT PRIMARY KEY)"
        )
        self.conn.execute("DELETE FROM tweetkb_seen_ids")
        self.conn.executemany(
            "INSERT OR IGNORE INTO tweetkb_seen_ids(status_id) VALUES (?)",
            [(status_id,) for status_id in ids],
        )
        self.conn.execute(
            """
            UPDATE bookmarks
            SET is_active = CASE
                    WHEN status_id IN (SELECT status_id FROM tweetkb_seen_ids) THEN 1
                    ELSE 0
                END,
                last_seen_at = CASE
                    WHEN status_id IN (SELECT status_id FROM tweetkb_seen_ids) THEN ?
                    ELSE last_seen_at
                END
            WHERE is_deleted = 0
            """,
            (timestamp,),
        )
        self.conn.execute("DROP TABLE tweetkb_seen_ids")
        self._commit()
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM bookmarks WHERE is_deleted = 0 AND is_active = 0"
        ).fetchone()
        return int(row["n"])

    def replace_bookmark_links(self, bookmark_id: int, links: tuple[str, ...]) -> None:
        self.conn.execute("DELETE FROM bookmark_links WHERE bookmark_id = ?", (bookmark_id,))
        self._store_bookmark_links(bookmark_id, links)
        self._commit()

    def upsert_link(self, url: str) -> int | None:
        if not url:
            return None
        from urllib.parse import urlparse

        domain = ""
        try:
            domain = (urlparse(url).hostname or "").lower().removeprefix("www.")
        except Exception:
            pass
        now = datetime.now(timezone.utc).isoformat()
        normalized = normalize_link_url(url)
        self.conn.execute(
            """INSERT INTO links(url, normalized_url, domain, first_seen_at, last_seen_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(url) DO UPDATE SET
                 normalized_url=excluded.normalized_url,
                 domain=COALESCE(excluded.domain, links.domain),
                 last_seen_at=excluded.last_seen_at""",
            (url, normalized, domain, now, now),
        )
        self._commit()
        row = self.conn.execute("SELECT id FROM links WHERE url = ?", (url,)).fetchone()
        return int(row["id"]) if row else None

    def upsert_entity(self, name: str, entity_type: str = "other", source: str = "text-regex") -> int | None:
        if not name:
            return None
        normalized = name.lower().strip()
        self.conn.execute(
            """INSERT INTO entities(name, normalized_name, type, source)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(normalized_name, type) DO NOTHING""",
            (name, normalized, entity_type, source),
        )
        self._commit()
        row = self.conn.execute("SELECT id FROM entities WHERE normalized_name = ? AND type = ?", (normalized, entity_type)).fetchone()
        return int(row["id"]) if row else None

    def add_bookmark_link(self, bookmark_id: int, link_id: int, role: str = "mentioned") -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO bookmark_links(bookmark_id, link_id, role) VALUES (?, ?, ?)",
            (bookmark_id, link_id, role),
        )
        self._commit()

    def add_bookmark_entity(
        self, bookmark_id: int, entity_id: int, salience: float = 0.5, evidence: str = ""
    ) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO bookmark_entities(bookmark_id, entity_id, salience, evidence) VALUES (?, ?, ?, ?)",
            (bookmark_id, entity_id, salience, evidence),
        )
        self._commit()

    def add_tags(self, bookmark_id: int, tags: Iterable[str]) -> None:
        names = sorted({t.strip().lower() for t in tags if t and t.strip()})
        if not names:
            return
        self.conn.executemany("INSERT OR IGNORE INTO tags(name) VALUES (?)", [(name,) for name in names])
        placeholders = ",".join("?" * len(names))
        rows = self.conn.execute(f"SELECT id, name FROM tags WHERE name IN ({placeholders})", names).fetchall()
        self.conn.executemany(
            "INSERT OR IGNORE INTO bookmark_tags(bookmark_id, tag_id) VALUES (?, ?)",
            [(bookmark_id, int(row["id"])) for row in rows],
        )
        self._commit()

    def set_tags(self, bookmark_id: int, tags: Iterable[str]) -> None:
        self.conn.execute("DELETE FROM bookmark_tags WHERE bookmark_id = ?", (bookmark_id,))
        self.add_tags(bookmark_id, tags)

    def set_embedding(
        self,
        bookmark_id: int,
        vector: list[float],
        provider: str = "local-hash",
        model: str = "hash-v1",
        content_hash: str = "",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT INTO embeddings(bookmark_id, provider, model, dims, vector_json, content_hash, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(bookmark_id, provider, model) DO UPDATE SET
                 dims=excluded.dims,
                 vector_json=excluded.vector_json,
                 content_hash=excluded.content_hash,
                 updated_at=excluded.updated_at""",
            (bookmark_id, provider, model, len(vector), json.dumps(vector), content_hash, now),
        )
        self._commit()

    def analysis_state_current(self, bookmark_id: int, stage: str, provider: str, content_hash: str) -> bool:
        row = self.conn.execute(
            """SELECT content_hash FROM analysis_state
               WHERE bookmark_id = ? AND stage = ? AND provider = ?""",
            (bookmark_id, stage, provider),
        ).fetchone()
        return bool(row and row["content_hash"] == content_hash)

    def set_analysis_state(self, bookmark_id: int, stage: str, provider: str, content_hash: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT INTO analysis_state(bookmark_id, stage, provider, content_hash, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(bookmark_id, stage, provider) DO UPDATE SET
                 content_hash=excluded.content_hash,
                 updated_at=excluded.updated_at""",
            (bookmark_id, stage, provider, content_hash, now),
        )
        self._commit()

    def set_content_enrichment(
        self,
        bookmark_id: int,
        source_url: str,
        content_text: str,
        source_type: str = "x-status",
        title: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        content_text = (content_text or "").strip()
        if not content_text:
            return False
        content_hash = stable_hash("\n".join([source_url, source_type, title, content_text]))
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT INTO content_enrichments
               (bookmark_id, source_url, source_type, title, content_text, content_hash, captured_at, metadata_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(bookmark_id, source_url) DO UPDATE SET
                 source_type=excluded.source_type,
                 title=excluded.title,
                 content_text=excluded.content_text,
                 content_hash=excluded.content_hash,
                 captured_at=excluded.captured_at,
                 metadata_json=excluded.metadata_json""",
            (
                bookmark_id,
                source_url,
                source_type,
                title,
                content_text,
                content_hash,
                now,
                json.dumps(metadata or {}, ensure_ascii=True, sort_keys=True),
            ),
        )
        self._commit()
        return True

    def get_content_enrichment(self, bookmark_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            """SELECT * FROM content_enrichments
               WHERE bookmark_id = ?
               ORDER BY
                 CASE source_type
                   WHEN 'x-article' THEN 0
                   WHEN 'x-status' THEN 1
                   WHEN 'x-conversation' THEN 2
                   WHEN 'linked-page' THEN 3
                   ELSE 4
                 END,
                 captured_at DESC
               LIMIT 1""",
            (bookmark_id,),
        ).fetchone()

    def get_content_enrichments(self, bookmark_id: int) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """SELECT * FROM content_enrichments
                   WHERE bookmark_id = ?
                   ORDER BY
                     CASE source_type
                       WHEN 'x-article' THEN 0
                       WHEN 'x-status' THEN 1
                       WHEN 'x-conversation' THEN 2
                       WHEN 'linked-page' THEN 3
                       ELSE 4
                     END,
                     captured_at DESC""",
                (bookmark_id,),
            )
        )

    def list_bookmarks_for_enrichment(
        self,
        category: str | None = None,
        since: str | None = None,
        limit: int | None = None,
        missing_only: bool = True,
        missing_source_type: str | None = None,
    ) -> list[sqlite3.Row]:
        join_params: list[Any] = []
        where_params: list[Any] = []
        joins = []
        where = ["b.is_deleted = 0"]
        if category:
            joins.append("JOIN classifications cl ON cl.bookmark_id = b.id AND cl.is_primary = 1")
            where.append("cl.category_slug = ?")
            where_params.append(category)
        if since:
            where.append("date(b.captured_at) >= date(?)")
            where_params.append(since)
        if missing_only:
            if missing_source_type:
                joins.append("LEFT JOIN content_enrichments ce ON ce.bookmark_id = b.id AND ce.source_type = ?")
                join_params.append(missing_source_type)
            else:
                joins.append("LEFT JOIN content_enrichments ce ON ce.bookmark_id = b.id")
            where.append("ce.id IS NULL")

        params = [*join_params, *where_params]
        sql = "SELECT DISTINCT b.* FROM bookmarks b " + " ".join(joins)
        sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY b.captured_at DESC, b.id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(max(0, int(limit)))
        return list(self.conn.execute(sql, params))

    def set_classifications(
        self,
        bookmark_id: int,
        classifications: list[dict[str, Any]],
        primary: str,
        confidence: float,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        # Delete existing
        self.conn.execute("DELETE FROM classifications WHERE bookmark_id = ?", (bookmark_id,))
        # Insert new
        for cls in classifications:
            self.conn.execute(
                """INSERT INTO classifications
                   (bookmark_id, category_slug, confidence, method, rationale, is_primary, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    bookmark_id,
                    cls["slug"],
                    float(cls["confidence"]),
                    cls.get("method", "keyword"),
                    cls.get("rationale", ""),
                    1 if cls["slug"] == primary else 0,
                    now,
                ),
            )
        self._commit()

    def update_bookmark_analysis(
        self,
        bookmark_id: int,
        summary: str = "",
        why_it_matters: str = "",
        needs_review: bool = True,
        review_note: str = "",
    ) -> None:
        if needs_review:
            current = self.conn.execute("SELECT review_state FROM bookmarks WHERE id = ?", (bookmark_id,)).fetchone()
            if current is not None and not state_is_queued(current["review_state"] or "new"):
                needs_review = False
        self.conn.execute(
            """UPDATE bookmarks SET
               summary=?,
               why_it_matters=?,
               needs_review=?,
               review_note=?,
               updated_at=datetime('now')
               WHERE id=?""",
            (
                summary,
                why_it_matters,
                1 if needs_review else 0,
                review_note,
                bookmark_id,
            ),
        )
        self._commit()


    def list_bookmarks(
        self,
        category: str | None = None,
        needs_review: bool | None = None,
        q: str | None = None,
        review_state: ReviewState | str | None = None,
        limit: int | None = None,
        offset: int = 0,
        include_inactive: bool = False,
        sort: str = "posted",
    ) -> list[dict[str, Any]]:
        joins, where, params = _bookmark_filter_clauses(
            category, needs_review, q, review_state, include_inactive
        )
        try:
            order = BOOKMARK_SORT_ORDERS[sort]
        except KeyError:
            raise ValueError(f"Unknown bookmark sort: {sort!r}") from None

        sql = f"""SELECT DISTINCT b.*,
          IFNULL((
            SELECT c.category_slug FROM classifications c
            WHERE c.bookmark_id = b.id AND c.is_primary = 1
            LIMIT 1
          ), '') AS category,
          IFNULL((
            SELECT c.confidence FROM classifications c
            WHERE c.bookmark_id = b.id AND c.is_primary = 1
            LIMIT 1
          ), 0.0) AS confidence
          FROM bookmarks b {' '.join(joins)}"""
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += f" ORDER BY {order}"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([max(0, int(limit)), max(0, int(offset))])
        return [dict(row) for row in self.conn.execute(sql, params)]

    def count_bookmarks(
        self,
        category: str | None = None,
        needs_review: bool | None = None,
        q: str | None = None,
        review_state: ReviewState | str | None = None,
        include_inactive: bool = False,
    ) -> int:
        """Filtered count using the same clauses as list_bookmarks."""
        joins, where, params = _bookmark_filter_clauses(
            category, needs_review, q, review_state, include_inactive
        )
        sql = f"""SELECT COUNT(DISTINCT b.id) FROM bookmarks b {' '.join(joins)}"""
        if where:
            sql += " WHERE " + " AND ".join(where)
        row = self.conn.execute(sql, params).fetchone()
        return int(row[0]) if row else 0

    def list_bookmarks_for_analysis(
        self,
        changed_only: bool = False,
        include_categories: set[str] | None = None,
        exclude_categories: set[str] | None = None,
        needs_review: bool | None = None,
        review_state: str | None = None,
        limit: int | None = None,
    ) -> list[sqlite3.Row]:
        params: list[Any] = []
        joins: list[str] = []
        where = ["b.is_deleted = 0"]

        if changed_only:
            joins.append("LEFT JOIN embeddings e ON e.bookmark_id = b.id")
            where.append("e.id IS NULL")
        if include_categories:
            placeholders = ",".join("?" for _ in include_categories)
            where.append(
                "EXISTS ("
                "SELECT 1 FROM classifications ac "
                "WHERE ac.bookmark_id = b.id AND ac.category_slug IN "
                f"({placeholders})"
                ")"
            )
            params.extend(sorted(include_categories))
        if exclude_categories:
            placeholders = ",".join("?" for _ in exclude_categories)
            where.append(
                "NOT EXISTS ("
                "SELECT 1 FROM classifications xc "
                "WHERE xc.bookmark_id = b.id AND xc.category_slug IN "
                f"({placeholders})"
                ")"
            )
            params.extend(sorted(exclude_categories))
        if needs_review is not None:
            where.append("b.needs_review = ?")
            params.append(1 if needs_review else 0)
        if review_state:
            where.append("b.review_state = ?")
            params.append(parse_review_state(review_state).value)

        sql = f"SELECT DISTINCT b.* FROM bookmarks b {' '.join(joins)}"
        sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY b.id"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        return list(self.conn.execute(sql, params))

    def get_bookmark(self, bookmark_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM bookmarks WHERE id = ?", (bookmark_id,)).fetchone()

    def get_bookmark_by_status(self, status_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM bookmarks WHERE status_id = ?", (status_id,)).fetchone()

    def get_bookmark_entities(self, bookmark_id: int) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """SELECT e.*, be.salience, be.evidence FROM entities e
                   JOIN bookmark_entities be ON be.entity_id = e.id
                   WHERE be.bookmark_id = ?
                   ORDER BY be.salience DESC""",
                (bookmark_id,),
            )
        )

    def get_bookmark_links(self, bookmark_id: int) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """SELECT l.* FROM links l
                   JOIN bookmark_links bl ON bl.link_id = l.id
                   WHERE bl.bookmark_id = ?
                   ORDER BY l.id""",
                (bookmark_id,),
            )
        )

    def link_urls_for_ids(self, bookmark_ids: list[int]) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {int(i): [] for i in bookmark_ids}
        for chunk in _chunks(bookmark_ids, 800):
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"""SELECT bl.bookmark_id, l.url FROM bookmark_links bl
                    JOIN links l ON l.id = bl.link_id
                    WHERE bl.bookmark_id IN ({placeholders})
                    ORDER BY l.id""",
                chunk,
            )
            for row in rows:
                out[int(row["bookmark_id"])].append(row["url"])
        return out

    def enrichment_texts_for_ids(self, bookmark_ids: list[int]) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {int(i): [] for i in bookmark_ids}
        for chunk in _chunks(bookmark_ids, 800):
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"""SELECT bookmark_id, content_text FROM content_enrichments
                    WHERE bookmark_id IN ({placeholders}) AND content_text != ''
                    ORDER BY bookmark_id,
                      CASE source_type
                        WHEN 'x-article' THEN 0
                        WHEN 'x-status' THEN 1
                        WHEN 'x-conversation' THEN 2
                        WHEN 'linked-page' THEN 3
                        ELSE 4
                      END,
                      captured_at DESC""",
                chunk,
            )
            for row in rows:
                text = row["content_text"]
                if text:
                    out[int(row["bookmark_id"])].append(text)
        return out

    def classifications_for_ids(self, bookmark_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        """All classifications keyed by bookmark, preserving primary-first order."""
        out: dict[int, list[dict[str, Any]]] = {int(i): [] for i in bookmark_ids}
        for chunk in _chunks(bookmark_ids, 800):
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"""SELECT c.* FROM classifications c
                    WHERE c.bookmark_id IN ({placeholders})
                    ORDER BY c.is_primary DESC, c.confidence DESC""",
                chunk,
            )
            for row in rows:
                out[int(row["bookmark_id"])].append(dict(row))
        return out

    def entity_names_for_ids(self, bookmark_ids: list[int]) -> dict[int, list[str]]:
        out: dict[int, list[str]] = {int(i): [] for i in bookmark_ids}
        for chunk in _chunks(bookmark_ids, 800):
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"""SELECT be.bookmark_id, e.name FROM entities e
                    JOIN bookmark_entities be ON be.entity_id = e.id
                    WHERE be.bookmark_id IN ({placeholders})
                    ORDER BY be.salience DESC""",
                chunk,
            )
            for row in rows:
                out[int(row["bookmark_id"])].append(row["name"])
        return out

    def links_for_ids(self, bookmark_ids: list[int]) -> dict[int, list[dict[str, str]]]:
        out: dict[int, list[dict[str, str]]] = {int(i): [] for i in bookmark_ids}
        for chunk in _chunks(bookmark_ids, 800):
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"""SELECT bl.bookmark_id, l.url, l.domain FROM links l
                    JOIN bookmark_links bl ON bl.link_id = l.id
                    WHERE bl.bookmark_id IN ({placeholders})
                    ORDER BY l.id""",
                chunk,
            )
            for row in rows:
                out[int(row["bookmark_id"])].append(
                    {"url": row["url"], "domain": row["domain"] or ""}
                )
        return out

    def get_bookmark_classifications(self, bookmark_id: int) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """SELECT c.* FROM classifications c
                   WHERE c.bookmark_id = ?
                   ORDER BY c.is_primary DESC, c.confidence DESC""",
                (bookmark_id,),
            )
        )

    def get_bookmark_tags(self, bookmark_id: int) -> list[str]:
        rows = list(
            self.conn.execute(
                """SELECT t.name FROM tags t
                   JOIN bookmark_tags bt ON bt.tag_id = t.id
                   WHERE bt.bookmark_id = ?""",
                (bookmark_id,),
            )
        )
        return [r["name"] for r in rows]

    def get_categories(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM categories ORDER BY label"))

    def get_category(self, slug: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM categories WHERE slug = ?", (slug,)).fetchone()

    @staticmethod
    def validate_category_slug(slug: str) -> str:
        """Normalize a user-supplied slug; rejects anything not URL/table safe."""
        normalized = slug.strip().lower().replace(" ", "-").replace("_", "-")
        if not normalized or not re.fullmatch(r"[a-z0-9][a-z0-9-]*[a-z0-9]", normalized):
            raise ValueError(
                f"Invalid category slug: {slug!r} (use lowercase letters, numbers, hyphens)"
            )
        return normalized

    def get_category_rules(self) -> list[dict[str, Any]]:
        """Matching rules for every category, custom rows included.

        Falls back to the built-in taxonomy when the table predates rules.
        """
        from .classifier import default_rules

        rows = list(self.conn.execute("SELECT * FROM categories ORDER BY label"))
        if not rows or "keywords_json" not in rows[0].keys():
            return default_rules()
        rules = []
        for row in rows:
            try:
                keywords = tuple(json.loads(row["keywords_json"] or "[]"))
            except (json.JSONDecodeError, TypeError):
                keywords = ()
            try:
                domains = dict(json.loads(row["domains_json"] or "{}"))
            except (json.JSONDecodeError, TypeError, ValueError):
                domains = {}
            rules.append(
                {
                    "slug": row["slug"],
                    "label": row["label"],
                    "keywords": keywords,
                    "domains": domains,
                }
            )
        return rules or default_rules()

    def add_custom_category(
        self,
        slug: str,
        label: str = "",
        keywords: Sequence[str] = (),
        domains: dict[str, float] | None = None,
    ) -> str:
        """Add a user-defined category. Built-in slugs are reserved."""
        from .classifier import CATEGORIES

        normalized = self.validate_category_slug(slug)
        if normalized in CATEGORIES:
            raise ValueError(f"Category {normalized!r} is built in and cannot be redefined")
        if self.get_category(normalized) is not None:
            raise ValueError(f"Category {normalized!r} already exists")
        clean_keywords = tuple(dict.fromkeys(k.strip().lower() for k in keywords if k and k.strip()))
        clean_domains = {d.strip().lower(): float(w) for d, w in (domains or {}).items() if d.strip()}
        self.conn.execute(
            """INSERT INTO categories(slug, label, description, export_default, review_default,
                                      keywords_json, domains_json, is_custom)
               VALUES (?, ?, ?, 1, 0, ?, ?, 1)""",
            (
                normalized,
                label.strip() or normalized.replace("-", " ").title(),
                "User-defined category",
                json.dumps(list(clean_keywords)),
                json.dumps(clean_domains),
            ),
        )
        self._commit()
        return normalized

    def remove_custom_category(self, slug: str) -> None:
        """Remove a user-defined category. Built-ins are protected."""
        row = self.get_category(slug.strip().lower())
        if row is None:
            raise ValueError(f"Unknown category: {slug!r}")
        if not row["is_custom"]:
            raise ValueError(f"Category {slug!r} is built in and cannot be removed")
        with self.transaction():
            self.conn.execute("DELETE FROM classifications WHERE category_slug = ?", (row["slug"],))
            self.conn.execute("DELETE FROM categories WHERE slug = ?", (row["slug"],))

    def get_clusters(self, *, active_only: bool = True) -> list[sqlite3.Row]:
        if active_only:
            return list(
                self.conn.execute(
                    """SELECT c.* FROM clusters c
                       WHERE EXISTS (
                         SELECT 1 FROM cluster_members cm
                         JOIN bookmarks b ON b.id = cm.bookmark_id
                         WHERE cm.cluster_id = c.id AND b.is_deleted = 0 AND b.is_active = 1
                       )
                       ORDER BY c.created_at DESC"""
                )
            )
        return list(self.conn.execute("SELECT * FROM clusters ORDER BY created_at DESC"))

    def get_cluster_members(
        self, cluster_id: int, *, active_only: bool = True
    ) -> list[sqlite3.Row]:
        where = "cm.cluster_id = ? AND b.is_deleted = 0"
        if active_only:
            where += " AND b.is_active = 1"
        return list(
            self.conn.execute(
                f"""SELECT b.*, cm.score FROM bookmarks b
                   JOIN cluster_members cm ON cm.bookmark_id = b.id
                   WHERE {where}
                   ORDER BY cm.score DESC""",
                (cluster_id,),
            )
        )

    def get_projects(
        self, status: str | None = None, *, active_only: bool = True
    ) -> list[sqlite3.Row]:
        where = ["1 = 1"]
        params: list[object] = []
        if status:
            where.append("p.status = ?")
            params.append(status)
        if active_only:
            where.append(
                """EXISTS (
                  SELECT 1 FROM project_sources ps
                  JOIN bookmarks b ON b.id = ps.bookmark_id
                  WHERE ps.project_id = p.id AND b.is_deleted = 0 AND b.is_active = 1
                )"""
            )
        return list(
            self.conn.execute(
                f"SELECT p.* FROM project_ideas p WHERE {' AND '.join(where)} ORDER BY p.confidence DESC",
                params,
            )
        )

    def get_project_sources(
        self, project_id: int, *, active_only: bool = True
    ) -> list[sqlite3.Row]:
        where = "ps.project_id = ? AND b.is_deleted = 0"
        if active_only:
            where += " AND b.is_active = 1"
        return list(
            self.conn.execute(
                f"""SELECT b.*, ps.role FROM bookmarks b
                   JOIN project_sources ps ON ps.bookmark_id = b.id
                   WHERE {where}""",
                (project_id,),
            )
        )

    def get_entities(self, entity_type: str | None = None, min_mentions: int = 1) -> list[sqlite3.Row]:
        if entity_type:
            return list(
                self.conn.execute(
                    """SELECT e.*, COUNT(be.bookmark_id) as mention_count
                       FROM entities e
                       JOIN bookmark_entities be ON be.entity_id = e.id
                       WHERE e.type = ?
                       GROUP BY e.id
                       HAVING mention_count >= ?
                       ORDER BY mention_count DESC""",
                    (entity_type, min_mentions),
                )
            )
        return list(
            self.conn.execute(
                """SELECT e.*, COUNT(be.bookmark_id) as mention_count
                   FROM entities e
                   JOIN bookmark_entities be ON be.entity_id = e.id
                   GROUP BY e.id
                   HAVING mention_count >= ?
                   ORDER BY mention_count DESC""",
                (min_mentions,),
            )
        )

    def get_top_entities(self, limit: int = 20, *, active_only: bool = True) -> list[sqlite3.Row]:
        active = " AND b.is_active = 1" if active_only else ""
        return list(
            self.conn.execute(
                f"""SELECT e.*, COUNT(be.bookmark_id) as mention_count
                   FROM entities e
                   JOIN bookmark_entities be ON be.entity_id = e.id
                   JOIN bookmarks b ON b.id = be.bookmark_id
                   WHERE b.is_deleted = 0{active}
                   GROUP BY e.id
                   ORDER BY mention_count DESC
                   LIMIT ?""",
                (limit,),
            )
        )

    def get_top_authors(self, limit: int = 20, *, active_only: bool = True) -> list[sqlite3.Row]:
        active = " AND b.is_active = 1" if active_only else ""
        return list(
            self.conn.execute(
                f"""SELECT a.*, COUNT(b.id) as actual_bookmark_count
                   FROM authors a
                   JOIN bookmarks b ON b.author_id = a.id
                   WHERE b.is_deleted = 0{active}
                   GROUP BY a.id
                   ORDER BY actual_bookmark_count DESC
                   LIMIT ?""",
                (limit,),
            )
        )

    def get_top_domains(self, limit: int = 20, *, active_only: bool = True) -> list[sqlite3.Row]:
        noise = sorted(NOISE_LINK_HOSTS)
        active = " AND b.is_active = 1" if active_only else ""
        return list(
            self.conn.execute(
                f"""SELECT l.domain, COUNT(DISTINCT bl.bookmark_id) as link_count
                   FROM links l
                   JOIN bookmark_links bl ON bl.link_id = l.id
                   JOIN bookmarks b ON b.id = bl.bookmark_id
                   WHERE b.is_deleted = 0{active} AND IFNULL(l.domain, '') != ''
                     AND lower(l.domain) NOT IN ({",".join("?" * len(noise))})
                   GROUP BY l.domain
                   ORDER BY link_count DESC
                   LIMIT ?""",
                [*noise, int(limit)],
            )
        )

    def stats(self) -> dict[str, Any]:
        total = self.conn.execute("SELECT count(*) c FROM bookmarks WHERE is_deleted = 0").fetchone()["c"]
        active = self.conn.execute(
            "SELECT count(*) c FROM bookmarks WHERE is_deleted = 0 AND is_active = 1"
        ).fetchone()["c"]
        inactive = self.conn.execute(
            "SELECT count(*) c FROM bookmarks WHERE is_deleted = 0 AND is_active = 0"
        ).fetchone()["c"]
        needs_review = self.conn.execute(
            "SELECT count(*) c FROM bookmarks WHERE needs_review = 1 AND is_deleted = 0 AND is_active = 1"
        ).fetchone()["c"]
        approved = self.conn.execute(
            "SELECT count(*) c FROM bookmarks WHERE review_state = 'approved' AND is_deleted = 0 AND is_active = 1"
        ).fetchone()["c"]
        excluded = self.conn.execute(
            "SELECT count(*) c FROM bookmarks WHERE review_state = 'excluded' AND is_deleted = 0 AND is_active = 1"
        ).fetchone()["c"]
        archived = self.conn.execute(
            "SELECT count(*) c FROM bookmarks WHERE is_archived = 1 AND is_deleted = 0 AND is_active = 1"
        ).fetchone()["c"]

        cats = self.conn.execute(
            """SELECT c.slug, c.label, COUNT(b.id) as count
               FROM categories c
               LEFT JOIN classifications cl ON cl.category_slug = c.slug AND cl.is_primary = 1
               LEFT JOIN bookmarks b ON b.id = cl.bookmark_id AND b.is_deleted = 0 AND b.is_active = 1
               GROUP BY c.id
               ORDER BY count DESC"""
        ).fetchall()

        entities = self.get_top_entities(limit=10)
        authors = self.get_top_authors(limit=10)
        domains = self.get_top_domains(limit=10)
        projects = self.conn.execute(
            """SELECT count(*) c FROM project_ideas p
               WHERE p.status = 'candidate'
                 AND EXISTS (
                   SELECT 1 FROM project_sources ps
                   JOIN bookmarks b ON b.id = ps.bookmark_id
                   WHERE ps.project_id = p.id AND b.is_deleted = 0 AND b.is_active = 1
                 )"""
        ).fetchone()["c"]
        clusters = self.conn.execute(
            """SELECT count(*) c FROM clusters c
               WHERE EXISTS (
                 SELECT 1 FROM cluster_members cm
                 JOIN bookmarks b ON b.id = cm.bookmark_id
                 WHERE cm.cluster_id = c.id AND b.is_deleted = 0 AND b.is_active = 1
               )"""
        ).fetchone()["c"]

        return {
            "total": total,
            "active": active,
            "inactive": inactive,
            "needs_review": needs_review,
            "approved": approved,
            "excluded": excluded,
            "archived": archived,
            "project_candidates": projects,
            "clusters": clusters,
            "categories": {r["slug"]: {"label": r["label"], "count": r["count"]} for r in cats},
            "top_entities": [{"name": r["name"], "type": r["type"], "mentions": r["mention_count"]} for r in entities],
            "top_authors": [{"handle": r["handle"], "display_name": r["display_name"], "count": r["actual_bookmark_count"]} for r in authors],
            "top_domains": [{"domain": r["domain"], "count": r["link_count"]} for r in domains],
        }

    def review_bookmark(
        self, bookmark_id: int, state: ReviewState | str, note: str = "", exportable: bool | None = None
    ) -> None:
        target = parse_review_state(state)
        self.conn.execute(
            "UPDATE bookmarks SET review_state = ?, review_note = ?, needs_review = ?, "
            "is_exportable = COALESCE(?, is_exportable), updated_at = datetime('now') WHERE id = ?",
            (
                target.value,
                note,
                1 if state_is_queued(target) else 0,
                None if exportable is None else (1 if exportable else 0),
                bookmark_id,
            ),
        )
        self._commit()

    def set_review_state(self, bookmark_id: int, state: ReviewState | str) -> None:
        target = parse_review_state(state)
        self.conn.execute(
            "UPDATE bookmarks SET review_state = ?, needs_review = ?, updated_at = datetime('now') WHERE id = ?",
            (target.value, 1 if state_is_queued(target) else 0, bookmark_id),
        )
        self._commit()

    def log_event(
        self,
        event_type: str,
        message: str = "",
        payload: dict[str, Any] | None = None,
        bookmark_id: int | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO processing_events(bookmark_id, event_type, message, payload_json) VALUES (?, ?, ?, ?)",
            (bookmark_id, event_type, message, json.dumps(payload or {}, ensure_ascii=True)),
        )
        self._commit()

    def log_collection_run(
        self,
        run_id: str,
        source: str,
        seen: int,
        changed: int,
        unchanged: int,
        status: str = "completed",
        error: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT INTO collection_runs(id, source, started_at, finished_at, status, seen_count, changed_count, unchanged_count, error, metadata_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, source, now, now, status, seen, changed, unchanged, error, json.dumps(metadata or {}, ensure_ascii=True)),
        )
        self._commit()

    def log_export_run(
        self,
        adapter: str,
        output_path: str,
        exported: int,
        skipped: int,
        profile_id: int | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT INTO export_runs(profile_id, adapter, output_path, exported_count, skipped_count, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (profile_id, adapter, output_path, exported, skipped, now),
        )
        self._commit()

    def vacuum(self) -> None:
        self.conn.execute("VACUUM")
        self._commit()

    def page_stats(self) -> dict[str, Any]:
        try:
            page_size = self.conn.execute("PRAGMA page_size").fetchone()[0]
            page_count = self.conn.execute("PRAGMA page_count").fetchone()[0]
            freelist_count = self.conn.execute("PRAGMA freelist_count").fetchone()[0]
            file_size = self.path.stat().st_size if self.path.exists() else 0
            bookmark_count = self.conn.execute("SELECT count(*) FROM bookmarks WHERE is_deleted = 0").fetchone()[0]
            link_count = self.conn.execute("SELECT count(*) FROM links").fetchone()[0]
            entity_count = self.conn.execute("SELECT count(*) FROM entities").fetchone()[0]
            embedding_count = self.conn.execute("SELECT count(*) FROM embeddings").fetchone()[0]
            return {
                "database_path": str(self.path),
                "file_size_bytes": file_size,
                "page_size": page_size,
                "page_count": page_count,
                "freelist_count": freelist_count,
                "bookmark_count": bookmark_count,
                "link_count": link_count,
                "entity_count": entity_count,
                "embedding_count": embedding_count,
                "estimated_reclaimable_bytes": freelist_count * page_size,
            }
        except Exception as e:
            return {"error": str(e)}
