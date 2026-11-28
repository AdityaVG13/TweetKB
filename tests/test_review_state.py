import pytest

from tweetkb.db import Store
from tweetkb.review import ReviewState, parse_review_state


def test_parse_review_state_accepts_members_and_values():
    assert parse_review_state(ReviewState.APPROVED) is ReviewState.APPROVED
    assert parse_review_state("approved") is ReviewState.APPROVED
    assert parse_review_state("unbookmarked") is ReviewState.UNBOOKMARKED


def test_parse_review_state_rejects_unknown():
    with pytest.raises(ValueError):
        parse_review_state("bogus")


def test_review_bookmark_rejects_unknown_state(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    with pytest.raises(ValueError):
        store.review_bookmark(1, "bogus")
    with pytest.raises(ValueError):
        store.set_review_state(1, "bogus")
    store.close()


def test_list_bookmarks_rejects_unknown_state(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    with pytest.raises(ValueError):
        store.list_bookmarks(review_state="bogus")
    with pytest.raises(ValueError):
        store.list_bookmarks_for_analysis(review_state="bogus")
    store.close()


def test_run_analysis_rejects_unknown_review_state(tmp_path):
    from tweetkb.analyzer import run_analysis

    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    with pytest.raises(ValueError):
        run_analysis(store, review_state="bogus")
    store.close()
