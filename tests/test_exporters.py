from __future__ import annotations

import csv
import json

from tweetkb.exporters.csv import export_csv
from tweetkb.exporters.jsonl import export_jsonl
from tweetkb.exporters.logseq import export_logseq
from tweetkb.exporters.markdown import export_markdown
from tweetkb.exporters.obsidian import export_obsidian


def _classified(store, status_id: str, text: str, category: str, confidence: float):
    bookmark_id = store.upsert_bookmark(
        {
            "status_id": status_id,
            "status_url": f"https://x.com/alice/status/{status_id}",
            "author_handle": "alice",
            "tweet_text": text,
        }
    )
    store.set_classifications(
        bookmark_id,
        [{"slug": category, "confidence": confidence}],
        primary=category,
        confidence=confidence,
    )
    return bookmark_id


def test_export_can_opt_into_archived_rows(store, tmp_path):
    _classified(store, "1", "kept", "coding", 0.9)
    _classified(store, "2", "retired", "coding", 0.9)
    store.reconcile_active(["1"], "2026-11-22T12:00:00+00:00")

    active_path = tmp_path / "active.csv"
    assert export_csv(store, active_path) == (1, 0)

    archive_path = tmp_path / "archive.csv"
    assert export_csv(store, archive_path, include_inactive=True) == (2, 0)
    with archive_path.open(newline="", encoding="utf-8") as handle:
        assert {row["status_id"] for row in csv.DictReader(handle)} == {"1", "2"}


def test_review_exclude_and_approve_toggle_exportability(store, tmp_path):
    bookmark_id = _classified(store, "1", "review me", "coding", 0.9)
    store.review_bookmark(bookmark_id, "excluded", exportable=False)
    assert export_csv(store, tmp_path / "excluded.csv") == (0, 1)

    store.review_bookmark(bookmark_id, "approved", exportable=True)
    assert export_csv(store, tmp_path / "approved.csv") == (1, 0)
    _classified(store, "1", "high confidence", "coding", 0.9)
    _classified(store, "2", "low confidence", "misc", 0.2)

    csv_path = tmp_path / "bookmarks.csv"
    assert export_csv(store, csv_path, min_confidence=0.5) == (1, 1)
    with csv_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [row["status_id"] for row in rows] == ["1"]
    assert rows[0]["confidence"] == "0.9"

    jsonl_path = tmp_path / "bookmarks.jsonl"
    assert export_jsonl(store, jsonl_path, min_confidence=0.5) == (1, 1)
    record = json.loads(jsonl_path.read_text().strip())
    assert record["status_id"] == "1"
    assert record["confidence"] == 0.9


def test_directory_exporters_skip_low_confidence(store, tmp_path):
    _classified(store, "1", "high confidence", "coding", 0.9)
    _classified(store, "2", "low confidence", "misc", 0.2)

    markdown_dir = tmp_path / "markdown"
    assert export_markdown(store, markdown_dir, min_confidence=0.5) == (1, 1)
    assert len(list((markdown_dir / "bookmarks").glob("*.md"))) == 1

    logseq_dir = tmp_path / "logseq"
    assert export_logseq(store, logseq_dir, min_confidence=0.5) == (1, 1)
    assert len(list((logseq_dir / "pages").glob("*.md"))) == 1


def test_obsidian_exporter_filters_low_confidence(store, tmp_path):
    _classified(store, "1", "high confidence", "coding", 0.9)
    _classified(store, "2", "low confidence", "misc", 0.2)

    vault = tmp_path / "vault"
    assert export_obsidian(store, vault, min_confidence=0.5) == (1, 1)
    assert len(list((vault / "Bookmarks").glob("*.md"))) == 1


def test_directory_exporters_do_not_promote_raw_chrome_to_tweet_body(store, tmp_path):
    store.upsert_bookmark(
        {
            "status_id": "3",
            "status_url": "https://x.com/alice/status/3",
            "author_handle": "alice",
            "author_name": "Alice",
            "tweet_text": "",
            "raw_text": "Alice\n@alice\n·\nJan 1\nReply\nShow more",
        }
    )

    markdown_dir = tmp_path / "markdown"
    export_markdown(store, markdown_dir)
    markdown = next((markdown_dir / "bookmarks").glob("3-*.md")).read_text()
    assert "## Tweet" in markdown
    assert "Show more" not in markdown
    assert "@alice" not in markdown

    logseq_dir = tmp_path / "logseq"
    export_logseq(store, logseq_dir)
    logseq = next((logseq_dir / "pages").glob("3-*.md")).read_text()
    assert "Show more" not in logseq
    assert "@alice" not in logseq