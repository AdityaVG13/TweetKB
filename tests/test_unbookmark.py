from __future__ import annotations

import pytest
from conftest import add_bookmark

from tweetkb.cli import main
from tweetkb.db import Store
from tweetkb.search import search_bookmarks
from tweetkb.unbookmark import (
    click_script,
    list_unbookmark_candidates,
    mark_unbookmarked,
    unbookmark_on_x,
)


def test_mark_unbookmarked_keeps_the_local_row_searchable(store):
    add_bookmark(store, "11", "nomic embed text for local RAG", handle="alice")

    mark_unbookmarked(store, "11")

    hits = search_bookmarks(store, "nomic")
    assert [hit.status_id for hit in hits] == ["11"]
    row = store.get_bookmark_by_status("11")
    assert row["review_state"] == "unbookmarked"


def test_unbookmark_search_lists_matching_status_ids(store):
    add_bookmark(store, "11", "nomic embed text", handle="alice")
    add_bookmark(store, "22", "unrelated cooking", handle="bob")

    candidates = list_unbookmark_candidates(store, "nomic")

    assert [item.status_id for item in candidates] == ["11"]


def test_click_script_targets_the_bookmarked_status_button():
    js = click_script("123456789")
    assert "123456789" in js
    assert "removeBookmark" in js
    assert ".click(" in js
    assert "time.closest('a[href]')" in js


def test_click_script_rejects_non_numeric_status_ids():
    with pytest.raises(ValueError, match="status id must be numeric"):
        click_script("123'456")


def test_unbookmark_on_x_rejects_bad_ids_before_touching_chrome(monkeypatch):
    def fail(_app):
        raise AssertionError("Chrome must not be touched for an invalid status id")

    monkeypatch.setattr("tweetkb.chrome_session.ensure_bookmarks_tab", fail)

    with pytest.raises(ValueError, match="status id must be numeric"):
        unbookmark_on_x("not-a-status")


def test_unbookmark_on_x_refuses_when_bookmarks_tab_is_not_selected(monkeypatch):
    import json

    import pytest

    from tweetkb.chrome_session import ChromeSessionError

    calls = []

    def fake_eval(_app, _tab, script):
        calls.append(script)
        return json.dumps(
            {
                "tabs": ["For you", "Bookmarks"],
                "bookmarks_tab": True,
                "bookmarks_selected": False,
                "selected_label": "For you",
            }
        )

    monkeypatch.setattr("tweetkb.chrome_session.ensure_bookmarks_tab", lambda _app: "tab")
    monkeypatch.setattr("tweetkb.chrome_session.eval_js", fake_eval)

    with pytest.raises(ChromeSessionError, match="select the Bookmarks tab"):
        unbookmark_on_x("123456789")

    assert len(calls) == 1


def test_unbookmark_on_x_clicks_once_the_bookmarks_tab_is_selected(monkeypatch):
    import json

    calls = []

    def fake_eval(_app, _tab, script):
        calls.append(script)
        if "bookmarks_selected" in script:
            return json.dumps(
                {
                    "tabs": ["For you", "Bookmarks"],
                    "bookmarks_tab": True,
                    "bookmarks_selected": True,
                    "selected_label": "Bookmarks",
                }
            )
        return json.dumps({"ok": True, "status_id": "123456789"})

    monkeypatch.setattr("tweetkb.chrome_session.ensure_bookmarks_tab", lambda _app: "tab")
    monkeypatch.setattr("tweetkb.chrome_session.eval_js", fake_eval)

    assert unbookmark_on_x("123456789") == {"ok": True, "status_id": "123456789"}
    assert len(calls) == 2
    assert "removeBookmark" in calls[1]


def test_unbookmark_cli_without_yes_does_not_apply(db_path, capsys, monkeypatch):
    store = Store(db_path, create=True)
    store.init()
    add_bookmark(store, "11", "nomic embed text", handle="alice")
    store.close()
    clicked = []
    monkeypatch.setattr("tweetkb.unbookmark.unbookmark_on_x", lambda *args, **kwargs: clicked.append(args))

    code = main(["--db", str(db_path), "unbookmark", "--ids", "11"])

    captured = capsys.readouterr()
    assert code == 2
    assert clicked == []
    assert "tweetkb unbookmark --ids 11 --yes" in captured.err


def test_unbookmark_cli_search_prints_copy_paste_ids(db_path, capsys):
    store = Store(db_path, create=True)
    store.init()
    add_bookmark(store, "11", "nomic embed text", handle="alice")
    store.close()

    code = main(["--db", str(db_path), "unbookmark", "--search", "nomic"])

    captured = capsys.readouterr()
    assert code == 0
    assert "11" in captured.out
    assert "alice" in captured.out
