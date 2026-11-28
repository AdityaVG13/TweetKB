"""Category management: store rules, CLI wiring, auto re-analysis."""

import argparse
import json

import pytest
from conftest import add_bookmark

from tweetkb.cli import _dispatch
from tweetkb.db import Store


def _args(**kwargs):
    base = {"cmd": "category", "category_cmd": "list", "as_json": False}
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_add_rejects_builtin_slug(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()

    args = _args(category_cmd="add", slug="coding", label="", keywords="", domains="", no_reanalyze=True)
    store.close()

    with pytest.raises(ValueError, match="built in"):
        _dispatch(args, tmp_path / "db.sqlite3")


def test_add_rejects_bad_slug(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()

    args = _args(category_cmd="add", slug="!!!", label="", keywords="", domains="", no_reanalyze=True)
    store.close()

    with pytest.raises(ValueError, match="Invalid category slug"):
        _dispatch(args, tmp_path / "db.sqlite3")


def test_remove_protects_builtins(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()

    args = _args(category_cmd="remove", slug="coding")
    store.close()

    with pytest.raises(ValueError, match="built in"):
        _dispatch(args, tmp_path / "db.sqlite3")


def test_add_reanalyzes_existing_bookmarks(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite3"
    store = Store(db_path, create=True)
    store.init()
    add_bookmark(store, "9", "my soil mix for tomato plants", handle="alice")
    store.close()

    args = _args(
        category_cmd="add",
        slug="gardening",
        label="Gardening",
        keywords="garden,plants,soil",
        domains="",
        no_reanalyze=False,
    )
    code = _dispatch(args, db_path)

    assert code == 0
    store = Store(db_path)
    primaries = {row["category_slug"] for row in store.conn.execute("SELECT category_slug FROM classifications")}
    assert "gardening" in primaries
    capsys.readouterr()
    store.close()


def test_list_json_includes_custom(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite3"
    store = Store(db_path, create=True)
    store.init()
    store.add_custom_category("gardening", keywords=("garden",))
    store.close()

    code = _dispatch(_args(category_cmd="list", as_json=True), db_path)

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert {row["slug"] for row in payload if row["is_custom"]} == {"gardening"}


def test_remove_deletes_labels_and_reanalyzes(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite3"
    store = Store(db_path, create=True)
    store.init()
    store.add_custom_category("gardening", keywords=("soil",))
    add_bookmark(store, "9", "my soil mix for tomato plants", handle="alice")
    store.close()

    code = _dispatch(_args(category_cmd="remove", slug="gardening", no_reanalyze=False), db_path)

    assert code == 0
    store = Store(db_path)
    slugs = {row["category_slug"] for row in store.conn.execute("SELECT category_slug FROM classifications")}
    assert "gardening" not in slugs
    assert store.get_category("gardening") is None
    capsys.readouterr()
    store.close()


def test_remove_no_reanalyze_skips_refresh(tmp_path, capsys):
    db_path = tmp_path / "db.sqlite3"
    store = Store(db_path, create=True)
    store.init()
    store.add_custom_category("gardening", keywords=("soil",))
    add_bookmark(store, "9", "my soil mix for tomato plants", handle="alice")
    store.close()

    code = _dispatch(_args(category_cmd="remove", slug="gardening", no_reanalyze=True), db_path)

    assert code == 0
    out = capsys.readouterr().out
    assert "removed gardening" in out
    assert "selected=" not in out
    store = Store(db_path)
    assert store.get_category("gardening") is None
    slugs = {row["category_slug"] for row in store.conn.execute("SELECT category_slug FROM classifications")}
    assert "gardening" not in slugs
    store.close()
