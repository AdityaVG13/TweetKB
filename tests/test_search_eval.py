from __future__ import annotations

import json

from conftest import add_bookmark

from tweetkb.cli import main
from tweetkb.db import Store
from tweetkb.search_eval import capture_eval, check_eval, load_eval, write_eval


def test_capture_and_check_search_eval(store, tmp_path):
    add_bookmark(store, status_id="1", text="rust async runtime")
    add_bookmark(store, status_id="2", text="rust compiler notes")
    add_bookmark(store, status_id="3", text="unrelated")

    payload = capture_eval(store, ["rust"], limit=2)
    assert payload["cases"][0]["count"] == 2
    assert set(payload["cases"][0]["top"]) == {"1", "2"}

    path = write_eval(tmp_path / "search-eval.json", payload)
    assert load_eval(path) == payload
    assert check_eval(store, payload) == []

    add_bookmark(store, status_id="4", text="another rust note")
    failures = check_eval(store, payload)
    assert any("count 3 != 2" in item for item in failures)


def test_search_eval_cli_writes_and_refuses_drift(db_path, tmp_path, capsys):
    store = Store(db_path, create=True)
    store.init()
    add_bookmark(store, status_id="1", text="rust async runtime")
    store.close()

    eval_path = tmp_path / "search-eval.json"
    code = main(
        [
            "--db",
            str(db_path),
            "benchmark",
            "--stage",
            "search",
            "--eval-query",
            "rust",
            "--write-eval",
            str(eval_path),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "wrote search eval" in captured.out
    assert json.loads(eval_path.read_text())["cases"][0]["count"] == 1

    code = main(
        ["--db", str(db_path), "benchmark", "--stage", "search", "--eval", str(eval_path)]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "search eval: ok" in captured.out

    store = Store(db_path)
    add_bookmark(store, status_id="2", text="another rust note")
    store.close()
    code = main(
        ["--db", str(db_path), "benchmark", "--stage", "search", "--eval", str(eval_path)]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "search eval: rust: count 2 != 1" in captured.err


def test_search_eval_cli_rejects_nonpositive_capture_limit(db_path, tmp_path, capsys):
    store = Store(db_path, create=True)
    store.init()
    store.close()
    code = main(
        [
            "--db",
            str(db_path),
            "benchmark",
            "--stage",
            "search",
            "--eval-query",
            "rust",
            "--write-eval",
            str(tmp_path / "search-eval.json"),
            "--eval-limit",
            "0",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "positive integer" in captured.err
    assert not (tmp_path / "search-eval.json").exists()


def test_search_eval_rejects_bad_payload(store, tmp_path):
    path = tmp_path / "broken.json"
    path.write_text(json.dumps({"version": 2, "cases": []}))
    try:
        check_eval(store, load_eval(path))
    except ValueError as exc:
        assert "version 1" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_search_eval_rejects_empty_and_malformed_limits(store):
    for payload, expected in [
        ({"version": 1, "cases": []}, "at least one case"),
        ({"version": 1, "cases": [{"query": "rust", "count": 0, "top": []}], "limit": "x"}, "positive integer"),
        ({"version": 1, "cases": [{"query": "rust", "count": 0, "top": []}], "active_only": "no"}, "boolean"),
    ]:
        try:
            check_eval(store, payload)
        except ValueError as exc:
            assert expected in str(exc)
        else:
            raise AssertionError(f"expected ValueError for {payload!r}")
