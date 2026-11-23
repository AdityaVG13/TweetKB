from __future__ import annotations

from tweetkb.chrome_session import bookmarks_tab_ready, find_bookmarks_tab


def test_find_bookmarks_tab_prefers_history_over_old_bookmarks_alias(monkeypatch):
    listing = "\n".join(
        [
            "1\t1\thttps://github.com/AdityaVG13/TweetKB",
            "1\t2\thttps://x.com/i/bookmarks",
            "2\t1\thttps://x.com/i/history",
        ]
    )
    monkeypatch.setattr("tweetkb.chrome_session.run_osascript", lambda source, timeout=60: listing)
    tab = find_bookmarks_tab("Google Chrome")
    assert tab is not None
    assert tab.window == 2
    assert tab.tab == 1
    assert "/i/history" in tab.url


def test_find_bookmarks_tab_accepts_old_bookmarks_alias(monkeypatch):
    monkeypatch.setattr(
        "tweetkb.chrome_session.run_osascript",
        lambda source, timeout=60: "1\t1\thttps://x.com/i/bookmarks\n",
    )
    tab = find_bookmarks_tab("Google Chrome")
    assert tab is not None
    assert "/i/bookmarks" in tab.url


def test_find_bookmarks_tab_returns_none_when_missing(monkeypatch):
    monkeypatch.setattr(
        "tweetkb.chrome_session.run_osascript",
        lambda source, timeout=60: "1\t1\thttps://github.com/AdityaVG13/TweetKB\n",
    )
    assert find_bookmarks_tab("Google Chrome") is None


def test_find_bookmarks_tab_rejects_history_likes_subroute(monkeypatch):
    monkeypatch.setattr(
        "tweetkb.chrome_session.run_osascript",
        lambda source, timeout=60: "1\t1\thttps://x.com/i/history/likes\n",
    )
    assert find_bookmarks_tab("Google Chrome") is None


def test_find_bookmarks_tab_does_not_accept_history_on_another_site(monkeypatch):
    listing = "\n".join(
        [
            "1\t1\thttps://example.com/i/history",
            "1\t2\thttps://x.com/i/bookmarks",
        ]
    )
    monkeypatch.setattr("tweetkb.chrome_session.run_osascript", lambda source, timeout=60: listing)
    tab = find_bookmarks_tab("Google Chrome")
    assert tab is not None
    assert tab.url == "https://x.com/i/bookmarks"


def test_is_collection_url_requires_x_host_and_exact_path():
    from tweetkb.chrome_session import is_collection_url

    assert is_collection_url("https://x.com/i/history")
    assert is_collection_url("https://x.com/i/bookmarks/")
    assert not is_collection_url("https://x.com/i/history/likes")
    assert not is_collection_url("https://example.com/i/history")


def test_bookmarks_tab_ready_fails_closed_before_tabs_load():
    assert not bookmarks_tab_ready({})
    assert not bookmarks_tab_ready({"tabs": [], "bookmarks_tab": False, "bookmarks_selected": True})
    assert not bookmarks_tab_ready(
        {"tabs": ["Bookmarks"], "bookmarks_tab": True, "bookmarks_selected": False}
    )
    assert bookmarks_tab_ready(
        {"tabs": ["Bookmarks"], "bookmarks_tab": True, "bookmarks_selected": True}
    )


def test_bookmarks_tab_ready_accepts_only_the_exact_legacy_bookmarks_page():
    assert bookmarks_tab_ready({"url": "https://x.com/i/bookmarks", "tabs": []})
    assert not bookmarks_tab_ready({"url": "https://x.com/i/history", "tabs": []})
    assert not bookmarks_tab_ready({"url": "https://example.com/i/bookmarks", "tabs": []})
