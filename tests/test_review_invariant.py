"""Terminal review states must never sit in the review queue.

needs_review is the queue-membership bit; review_state is the lifecycle enum.
Invariant: needs_review=1 is only legal on open states (new, needs-review).
"""

from tweetkb.db import Store
from tweetkb.review import ReviewState


def _seed(store: Store) -> int:
    bookmark_id = store.upsert_bookmark(
        {
            "status_id": "7",
            "status_url": "https://x.com/alice/status/7",
            "author_handle": "alice",
            "tweet_text": "release notes with no hype words anywhere",
        }
    )
    assert bookmark_id is not None
    return bookmark_id


def test_reanalysis_cannot_resurrect_approved_row(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    bookmark_id = _seed(store)
    store.review_bookmark(bookmark_id, ReviewState.APPROVED)

    store.update_bookmark_analysis(bookmark_id, summary="s", needs_review=True)

    row = store.get_bookmark(bookmark_id)
    assert row is not None
    assert row["review_state"] == ReviewState.APPROVED.value
    assert row["needs_review"] == 0
    store.close()


def test_unmark_returns_row_to_queue(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    bookmark_id = _seed(store)
    store.review_bookmark(bookmark_id, ReviewState.APPROVED)

    store.set_review_state(bookmark_id, ReviewState.NEEDS_REVIEW)

    row = store.get_bookmark(bookmark_id)
    assert row is not None
    assert row["review_state"] == ReviewState.NEEDS_REVIEW.value
    assert row["needs_review"] == 1
    store.close()


def test_server_fields_cannot_queue_terminal_row(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    bookmark_id = _seed(store)
    store.review_bookmark(bookmark_id, ReviewState.EXCLUDED)

    store.set_review_fields(bookmark_id, True, "")

    row = store.get_bookmark(bookmark_id)
    assert row is not None
    assert row["needs_review"] == 0
    store.close()


def test_open_row_analysis_queue_flag_survives(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    bookmark_id = _seed(store)

    store.update_bookmark_analysis(bookmark_id, summary="s", needs_review=True)

    row = store.get_bookmark(bookmark_id)
    assert row is not None
    assert row["needs_review"] == 1
    store.close()
