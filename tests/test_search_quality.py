from __future__ import annotations

import json

from conftest import add_bookmark

from tweetkb.cli import main
from tweetkb.db import Store
from tweetkb.search import _host_of, search_bookmarks_meta


def test_facet_host_parser_ignores_malformed_urls():
    assert _host_of("https://[not-a-host") == ""
    assert _host_of("https://github.com/a") == "github.com"


def test_total_is_complete_match_count_before_limit(store):
    for index in range(3):
        add_bookmark(store, str(100 + index), f"needle note {index}", handle="alice")

    result = search_bookmarks_meta(store, "needle", limit=1)

    assert result.total == 3
    assert len(result.hits) == 1


def test_snippet_provenance_points_at_raw_text(store):
    add_bookmark(
        store,
        "101",
        "short visible tweet",
        handle="alice",
        raw_text="Bookmarks about local-first databases and SQLite.",
    )

    result = search_bookmarks_meta(store, "local-first")

    assert result.total == 1
    hit = result.hits[0]
    assert "raw" in hit.matched_fields
    assert hit.snippet_field == "raw"
    assert "local-first" in hit.snippet.lower()


def test_snippet_provenance_points_at_links(store):
    add_bookmark(
        store,
        "101",
        "a short note",
        handle="alice",
        links=("https://github.com/example/fixturepath",),
    )

    result = search_bookmarks_meta(store, "fixturepath")

    assert result.total == 1
    hit = result.hits[0]
    assert "links" in hit.matched_fields
    assert hit.snippet_field == "links"
    assert "fixturepath" in hit.snippet.lower()


def test_cross_field_and_query_keeps_every_matched_field(store):
    add_bookmark(
        store,
        "101",
        "rust compiler notes",
        handle="alice",
        raw_text="saved from a sqlite database",
    )

    result = search_bookmarks_meta(store, "rust sqlite")

    assert result.total == 1
    assert set(result.hits[0].matched_fields) >= {"tweet", "raw"}


def test_facets_cover_the_full_match_set_not_just_the_page(store):
    first = add_bookmark(
        store,
        "101",
        "relaybench one",
        handle="alice",
        links=("https://github.com/foo/one", "https://github.com/foo/another"),
    )
    second = add_bookmark(
        store,
        "202",
        "relaybench two",
        handle="bob",
        links=("https://github.com/foo/two",),
    )
    third = add_bookmark(store, "303", "relaybench three", handle="alice")
    store.set_classifications(
        first, [{"slug": "coding", "confidence": 0.9, "method": "test"}], "coding", 0.9
    )
    store.set_classifications(
        second, [{"slug": "coding", "confidence": 0.8, "method": "test"}], "coding", 0.8
    )
    store.set_classifications(
        third, [{"slug": "papers", "confidence": 0.7, "method": "test"}], "papers", 0.7
    )

    result = search_bookmarks_meta(store, "relaybench", limit=1)

    assert result.total == 3
    assert len(result.hits) == 1
    assert dict(result.facets.categories) == {"coding": 2, "papers": 1}
    assert dict(result.facets.domains)["github.com"] == 2
    assert dict(result.facets.authors) == {"alice": 2, "bob": 1}


def test_search_json_reports_total_returned_and_facets(db_path, capsys):
    store = Store(db_path, create=True)
    store.init()
    add_bookmark(store, "101", "relaybench one", handle="alice")
    add_bookmark(store, "202", "relaybench two", handle="bob")
    store.close()

    code = main(
        [
            "--db",
            str(db_path),
            "search",
            "relaybench",
            "--limit",
            "1",
            "--facets",
            "--json",
        ]
    )

    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["count"] == 2
    assert payload["returned"] == 1
    assert len(payload["hits"]) == 1
    assert "tweet" in payload["hits"][0]["matched_fields"]
    assert payload["hits"][0]["is_active"] is True
    assert payload["hits"][0]["last_seen_at"]
    assert payload["facets"]["categories"][0] == {"name": "uncategorized", "count": 2}
