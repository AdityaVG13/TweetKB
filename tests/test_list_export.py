from __future__ import annotations

import csv
from pathlib import Path

from conftest import add_bookmark

from tweetkb.cli import main
from tweetkb.db import Store
from tweetkb.list_export import (
    ListRow,
    build_rows,
    kind_for,
    link_refs,
    normalize_url,
    title_for,
    to_records,
    write_grouped,
    write_markdown,
)
from tweetkb.search import search_bookmarks

GITHUB = "https://github.com/foo/bar"
ARXIV = "https://arxiv.org/abs/2611.00001"


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _fields(path: Path) -> list[str]:
    with path.open(newline="", encoding="utf-8") as handle:
        return next(csv.reader(handle))


def test_row_lists_default_to_active_rows(store):
    seed(store)
    store.reconcile_active(["101"], "2026-11-22T12:00:00+00:00")

    active = build_rows(store, limit=None)
    historical = build_rows(store, limit=None, include_inactive=True)

    assert [row.status_id for row in active] == ["101"]
    assert {row.status_id for row in historical} == {"101", "202", "303"}
    assert [hit.status_id for hit in search_bookmarks(store, "", limit=10, allow_empty=True)] == ["101"]
    assert {hit.status_id for hit in search_bookmarks(store, "", limit=10, allow_empty=True, active_only=False)} == {
        "101",
        "202",
        "303",
    }


def test_link_refs_dedupes_fragment_variants_of_one_destination():
    refs = link_refs([GITHUB, f"{GITHUB}#what-you-can-make"])

    assert len(refs) == 1
    assert refs[0].url == GITHUB


def seed(store: Store) -> dict[str, int]:
    first = add_bookmark(
        store,
        "101",
        "Training a model with LoRA\nthis line is not the title",
        handle="alice",
        links=(GITHUB,),
        created_at="2026-11-01T00:00:00+00:00",
        captured_at="2026-11-20T00:00:00+00:00",
    )
    second = add_bookmark(
        store,
        "202",
        "Inference paper about speculative decoding",
        handle="bob",
        links=(ARXIV,),
        created_at="2026-11-02T00:00:00+00:00",
        captured_at="2026-11-19T00:00:00+00:00",
    )
    third = add_bookmark(
        store,
        "303",
        "No link here, just a note",
        handle="carol",
        created_at="2026-11-03T00:00:00+00:00",
        captured_at="2026-11-18T00:00:00+00:00",
    )
    store.set_classifications(
        first, [{"slug": "models", "confidence": 0.9, "method": "keyword"}], "models", 0.9
    )
    store.set_classifications(
        second, [{"slug": "papers", "confidence": 0.8, "method": "keyword"}], "papers", 0.8
    )
    store.set_classifications(
        third, [{"slug": "misc", "confidence": 0.4, "method": "keyword"}], "misc", 0.4
    )
    return {"first": first, "second": second, "third": third}


def test_list_csv_has_one_row_per_tweet_with_body_and_link(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out = db_path.parent / "all.csv"
    assert main(["--db", str(db_path), "list", "--all", "--format", "csv", "--out", str(out)]) == 0

    rows = _rows(out)
    fields = _fields(out)
    assert len(rows) == 3
    assert fields == [
        "status_id",
        "tweet_url",
        "author",
        "posted_at",
        "saved_at",
        "category",
        "tweet_body",
        "outbound_url",
        "outbound_domain",
        "link_kind",
    ]
    by_id = {row["status_id"]: row for row in rows}
    assert by_id["101"]["author"] == "alice"
    assert by_id["101"]["category"] == "models"
    assert by_id["101"]["outbound_url"] == GITHUB
    assert by_id["101"]["outbound_domain"] == "github.com"
    assert by_id["101"]["link_kind"] == "github"
    assert "LoRA" in by_id["101"]["tweet_body"]
    assert by_id["202"]["link_kind"] == "paper"
    assert by_id["303"]["outbound_url"] == ""


def test_list_no_tweet_body_omits_column_but_keeps_links(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out = db_path.parent / "links.csv"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--format",
            "csv",
            "--out",
            str(out),
            "--no-tweet-body",
        ]
    ) == 0

    assert "tweet_body" not in _fields(out)
    by_id = {row["status_id"]: row for row in _rows(out)}
    assert by_id["101"]["outbound_url"] == GITHUB


def test_list_outbound_mode_is_links_only_and_skips_no_link_rows(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out = db_path.parent / "outbound.csv"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--has-link",
            "--links",
            "outbound",
            "--no-tweet-body",
            "--format",
            "csv",
            "--out",
            str(out),
        ]
    ) == 0

    fields = _fields(out)
    rows = _rows(out)
    assert "status_id" not in fields
    assert "tweet_url" not in fields
    assert "tweet_body" not in fields
    assert len(rows) == 2
    assert {row["outbound_url"] for row in rows} == {GITHUB, ARXIV}


def test_list_has_link_excludes_tweets_without_destinations(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out = db_path.parent / "linked.csv"
    assert main(
        ["--db", str(db_path), "list", "--all", "--has-link", "--format", "csv", "--out", str(out)]
    ) == 0

    rows = _rows(out)
    assert len(rows) == 2
    assert {row["status_id"] for row in rows} == {"101", "202"}


def test_list_sort_posted_is_newest_first(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out = db_path.parent / "posted.csv"
    assert main(
        ["--db", str(db_path), "list", "--all", "--sort", "posted", "--format", "csv", "--out", str(out)]
    ) == 0

    assert [row["status_id"] for row in _rows(out)] == ["303", "202", "101"]


def test_list_unique_links_dedupes_across_tweets(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    duplicate = add_bookmark(
        store,
        "404",
        "The same repository again",
        handle="dave",
        links=(GITHUB,),
        created_at="2026-11-04T00:00:00+00:00",
    )
    store.set_classifications(
        duplicate, [{"slug": "coding", "confidence": 0.7, "method": "keyword"}], "coding", 0.7
    )
    store.close()

    out = db_path.parent / "unique.csv"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--has-link",
            "--links",
            "outbound",
            "--unique-links",
            "--format",
            "csv",
            "--out",
            str(out),
        ]
    ) == 0

    rows = _rows(out)
    assert len(rows) == 2
    assert [row["outbound_url"] for row in rows].count(GITHUB) == 1
    assert ARXIV in {row["outbound_url"] for row in rows}


def test_list_group_by_category_writes_one_file_per_group(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out_dir = db_path.parent / "groups"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--group-by",
            "category",
            "--format",
            "csv",
            "--out",
            str(out_dir),
        ]
    ) == 0

    assert {path.name for path in out_dir.glob("*.csv")} == {"models.csv", "papers.csv", "misc.csv"}
    assert len(_rows(out_dir / "models.csv")) == 1
    assert len(_rows(out_dir / "misc.csv")) == 1


def test_list_markdown_escapes_table_cells_and_can_hide_body(db_path):
    store = Store(db_path, create=True)
    store.init()
    add_bookmark(
        store,
        "505",
        "Rust | [notes] and a pipe",
        handle="erin",
        links=("https://github.com/rust-lang/rust",),
        created_at="2026-11-05T00:00:00+00:00",
    )
    store.close()

    out = db_path.parent / "list.md"
    assert main(
        ["--db", str(db_path), "list", "--all", "--format", "md", "--out", str(out)]
    ) == 0
    text = out.read_text(encoding="utf-8")
    assert "\\|" in text
    assert "\\[notes\\]" in text

    hidden = db_path.parent / "hidden.md"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--format",
            "md",
            "--out",
            str(hidden),
            "--no-tweet-body",
        ]
    ) == 0
    hidden_text = hidden.read_text(encoding="utf-8")
    assert "[open tweet](<https://x.com/erin/status/505>)" in hidden_text
    assert "Rust |" not in hidden_text


def test_list_link_kind_filter_keeps_only_paper_links(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out = db_path.parent / "papers.csv"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--link-kind",
            "paper",
            "--links",
            "outbound",
            "--title",
            "--format",
            "csv",
            "--out",
            str(out),
        ]
    ) == 0

    rows = _rows(out)
    assert len(rows) == 1
    assert rows[0]["outbound_url"] == ARXIV
    assert rows[0]["link_kind"] == "paper"
    assert "Inference paper" in rows[0]["title"]


def test_list_any_matches_either_term_and_all_is_still_default(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.close()

    out = db_path.parent / "any.csv"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "inference",
            "training",
            "--any",
            "--format",
            "csv",
            "--out",
            str(out),
            "--all",
        ]
    ) == 0
    assert {row["status_id"] for row in _rows(out)} == {"101", "202"}

    strict = db_path.parent / "strict.csv"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "inference",
            "training",
            "--format",
            "csv",
            "--out",
            str(strict),
            "--all",
        ]
    ) == 0
    assert _rows(strict) == []


def test_list_review_confidence_and_posted_filters(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.conn.execute("UPDATE bookmarks SET needs_review = 0")
    store.conn.execute("UPDATE bookmarks SET needs_review = 1 WHERE status_id = '303'")
    store.conn.commit()
    store.close()

    reviewed = db_path.parent / "reviewed.csv"
    assert main(
        ["--db", str(db_path), "list", "--all", "--exclude-review", "--format", "csv", "--out", str(reviewed)]
    ) == 0
    assert {row["status_id"] for row in _rows(reviewed)} == {"101", "202"}

    confident = db_path.parent / "confident.csv"
    assert main(
        ["--db", str(db_path), "list", "--all", "--min-confidence", "0.85", "--format", "csv", "--out", str(confident)]
    ) == 0
    assert [row["status_id"] for row in _rows(confident)] == ["101"]

    recent = db_path.parent / "recent.csv"
    assert main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--posted-after",
            "2026-11-02",
            "--format",
            "csv",
            "--out",
            str(recent),
        ]
    ) == 0
    assert [row["status_id"] for row in _rows(recent)] == ["303", "202"]


def test_title_skips_thread_labels_but_keeps_real_titles():
    def row(body: str) -> ListRow:
        return ListRow(
            status_id="1",
            tweet_url="https://x.com/a/status/1",
            author="a",
            author_name="A",
            posted_at="",
            saved_at="",
            category="papers",
            tweet_body=body,
            links=(),
        )

    assert title_for(row("9/ 📄 Paper:\nActual Paper Title\nmore")) == "Actual Paper Title"
    assert title_for(row("arXiv paper: Faster Inference")) == "Faster Inference"
    assert title_for(row("https://arxiv.org/abs/123\nReal title")) == "Real title"
    assert title_for(row("arxiv.org/abs/2610.28543With\nReal title")) == "Real title"
    assert title_for(row("aqueduct.verina.io\nReal title")) == "Real title"
    assert title_for(row("Joint work with collaborators\nReal title")) == "Real title"
    assert title_for(row("📄 Paper:")) == ""
    assert title_for(row("Paper: https://arxiv.org/abs/123\nReal title")) == "Real title"
    assert title_for(row("Paper: @alice\nReal title")) == "Real title"
    assert title_for(row("Paper: 📄 Real Title")) == "Real Title"
    assert title_for(row("With Great Power Comes Great Responsibility\nMore")) == "With Great Power Comes Great Responsibility"
    assert title_for(row("By Design\nMore")) == "By Design"


def test_unique_links_dedupes_fragment_variants_across_tweets():
    def row(status_id: str, url: str) -> ListRow:
        return ListRow(
            status_id=status_id,
            tweet_url=f"https://x.com/a/status/{status_id}",
            author="a",
            author_name="A",
            posted_at="",
            saved_at="",
            category="coding",
            tweet_body="body",
            links=link_refs([url]),
        )

    records = to_records(
        [row("1", GITHUB), row("2", f"{GITHUB}#install")],
        links_mode="outbound",
        include_body=False,
        include_title=False,
        explode=False,
        unique=True,
    )

    assert len(records) == 1
    assert records[0]["outbound_url"] == GITHUB


def test_huggingface_paper_pages_are_paper_kind_and_canonical():
    assert normalize_url("http://hf.co/papers/2605.06") == "https://huggingface.co/papers/2605.06"
    assert kind_for("huggingface.co", "https://huggingface.co/papers/2605.06") == "paper"
    assert kind_for("huggingface.co", "https://huggingface.co/z-lab/model") == "model"
    assert kind_for("arxiv.org", "https://arxiv.org/abs/2611.00001") == "paper"


def test_search_allow_empty_and_has_link_filters(store):
    seed(store)

    assert len(search_bookmarks(store, "does-not-exist")) == 0
    try:
        search_bookmarks(store, "")
    except ValueError:
        pass
    else:
        raise AssertionError("empty query must still fail unless allow_empty=True")

    assert len(search_bookmarks(store, "", allow_empty=True)) == 3
    linked = search_bookmarks(store, "", allow_empty=True, has_link=True)
    assert {hit.status_id for hit in linked} == {"101", "202"}

    bookmark_id = add_bookmark(store, "404", "malformed destination", handle="alice")
    link_id = store.upsert_link("not-a-url")
    assert link_id is not None
    store.add_bookmark_link(bookmark_id, link_id)
    malformed_linked = search_bookmarks(store, "", allow_empty=True, has_link=True)
    assert "404" not in {hit.status_id for hit in malformed_linked}

    add_bookmark(store, "505", "decoy https://evil.example/?q=github.com", handle="alice")
    domain_hits = search_bookmarks(store, "link:github.com")
    assert "505" not in {hit.status_id for hit in domain_hits}


def test_list_provenance_marks_active_and_archived_rows(db_path):
    store = Store(db_path, create=True)
    store.init()
    seed(store)
    store.reconcile_active(["101"], "2026-11-22T12:00:00+00:00")
    store.close()

    out = db_path.parent / "provenance.csv"
    code = main(
        [
            "--db",
            str(db_path),
            "list",
            "--all",
            "--include-inactive",
            "--provenance",
            "--format",
            "csv",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    fields = _fields(out)
    assert "membership" in fields
    assert "last_seen_at" in fields
    rows = {row["status_id"]: row for row in _rows(out)}
    assert rows["101"]["membership"] == "active"
    assert rows["202"]["membership"] == "archive"
    assert rows["303"]["membership"] == "archive"

    md = db_path.parent / "provenance.md"
    assert (
        main(
            [
                "--db",
                str(db_path),
                "list",
                "--all",
                "--include-inactive",
                "--provenance",
                "--format",
                "md",
                "--out",
                str(md),
            ]
        )
        == 0
    )
    text = md.read_text()
    assert "State" in text
    assert "archive" in text


def test_markdown_keeps_every_outbound_link_and_provenance(tmp_path):
    out = tmp_path / "multi.md"
    write_markdown(
        [
            {
                "posted_at": "2026-01-02T03:04:05Z",
                "author": "alice",
                "tweet_body": "body",
                "tweet_url": "https://x.com/alice/status/1",
                "category": "papers",
                "title": "Paper Title",
                "outbound_url": "https://github.com/a/b | https://arxiv.org/abs/1",
                "outbound_domain": "github.com | arxiv.org",
                "membership": "active",
                "last_seen_at": "2026-11-22T12:00:00+00:00",
            }
        ],
        out,
        include_body=True,
        links_mode="both",
    )
    text = out.read_text(encoding="utf-8")
    assert "Title" in text
    assert "Last seen" in text
    assert "https://github.com/a/b" in text
    assert "https://arxiv.org/abs/1" in text
    assert text.count("https://github.com/a/b") == 1


def test_link_kind_filter_applies_before_row_limit(store):
    add_bookmark(store, "1", "newer but no link", created_at="2026-01-02T00:00:00Z")
    add_bookmark(
        store,
        "2",
        "older github link",
        links=(GITHUB,),
        created_at="2026-01-01T00:00:00Z",
    )

    rows = build_rows(store, limit=1, link_kinds={"github"})

    assert [row.status_id for row in rows] == ["2"]


def test_group_by_domain_keeps_each_destination_in_its_own_bucket(store, tmp_path):
    add_bookmark(store, "1", "two destinations", links=(GITHUB, ARXIV))
    rows = build_rows(store)

    counts = write_grouped(
        rows,
        tmp_path / "by-domain",
        group_by="domain",
        fmt="csv",
        links_mode="outbound",
        include_body=False,
        include_title=False,
        explode=False,
        unique=False,
        bom=False,
    )

    assert counts["github.com"] == 1
    assert counts["arxiv.org"] == 1
    github_text = (tmp_path / "by-domain" / "github-com.csv").read_text(encoding="utf-8")
    arxiv_text = (tmp_path / "by-domain" / "arxiv-org.csv").read_text(encoding="utf-8")
    assert GITHUB in github_text and ARXIV not in github_text
    assert ARXIV in arxiv_text and GITHUB not in arxiv_text


def test_grouped_files_do_not_overwrite_when_slugs_collide(tmp_path):
    def row(status_id: str, category: str) -> ListRow:
        return ListRow(
            status_id=status_id,
            tweet_url=f"https://x.com/a/status/{status_id}",
            author="a",
            author_name="A",
            posted_at="",
            saved_at="",
            category=category,
            tweet_body="body",
            links=(),
        )

    counts = write_grouped(
        [row("1", "c++"), row("2", "c#")],
        tmp_path / "by-category",
        group_by="category",
        fmt="csv",
        links_mode="both",
        include_body=True,
        include_title=False,
        explode=False,
        unique=False,
        bom=False,
    )

    assert len(counts) == 2
    assert len(list((tmp_path / "by-category").glob("*.csv"))) == 2
