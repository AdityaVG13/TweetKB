from __future__ import annotations

import argparse
import json
import shutil

import pytest
from conftest import add_bookmark

from tweetkb.checkpoint import Checkpoint
from tweetkb.cli import _dispatch, _interactive_command_for_choice, _make_collector
from tweetkb.collector import BrowserHarnessCollector, CollectResult
from tweetkb.db import Store


def test_apple_events_collect_does_not_require_browser_harness(monkeypatch, tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    collector = BrowserHarnessCollector(store=store, checkpoint=Checkpoint(tmp_path / "checkpoint.json"))
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(
        collector,
        "_collect_with_apple_events",
        lambda **_kwargs: {"tweets": [], "batches": 0, "scrollY": 0, "pageHeight": 0, "visibleArticles": 0},
    )

    result = collector.collect(limit=10, apple_events=True, wait_seconds=0.01)

    assert result.saved == 0
    assert result.seen == 0
    store.close()


def test_cli_apple_events_collect_does_not_call_ensure_available(monkeypatch, tmp_path, capsys):
    calls = {"ensure_available": 0}

    class FakeCollector:
        def ensure_available(self):
            calls["ensure_available"] += 1
            raise AssertionError("apple-events collection must not require browser-harness")

        def collect(self, limit, batch_size, wait, **kwargs):
            calls["kwargs"] = kwargs
            calls["limit"] = limit
            return CollectResult(saved=0, seen=0, batches=0)

    db_path = tmp_path / "bookmarks.sqlite3"
    store = Store(db_path, create=True)
    store.init()
    store.close()
    monkeypatch.setattr("tweetkb.cli._make_collector", lambda store, args: FakeCollector())
    args = argparse.Namespace(
        cmd="collect",
        limit=100,
        batch_size=20,
        wait=1.5,
        all=True,
        existing_tab=False,
        normal_chrome=False,
        apple_events=True,
        headless=False,
        stop_at_existing=True,
        stop_after_known=8,
    )

    code = _dispatch(args, db_path)

    assert code == 0
    assert calls["ensure_available"] == 0
    assert calls["limit"] is None
    assert calls["kwargs"]["apple_events"] is True
    assert "browser-harness" not in capsys.readouterr().out


def test_apple_events_collect_fails_closed_when_bookmarks_tab_not_selected(monkeypatch, tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    collector = BrowserHarnessCollector(store=store, checkpoint=Checkpoint(tmp_path / "checkpoint.json"))
    scripts = []

    def fake_eval(_app, _tab, script):
        scripts.append(script)
        if script == "location.href":
            return "https://x.com/i/history"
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

    payload = collector._collect_with_apple_events(limit=10, batch_size=20, wait_seconds=0)

    assert payload["needs_bookmarks_tab"] is True
    assert payload["wrong_tab"] is True
    assert "For you" in payload["message"]
    assert not any("__tweetkbSeen" in script for script in scripts)
    store.close()


def test_browser_harness_all_script_is_unbounded_and_stops_at_existing(tmp_path):
    collector = BrowserHarnessCollector(
        store=object(),
        checkpoint=Checkpoint(tmp_path / "checkpoint.json"),
    )
    script = collector._browser_script(
        limit=None,
        batch_size=20,
        wait_seconds=0.01,
        existing_tab=False,
        all_bookmarks=True,
        known_status_ids={"123"},
        stop_at_existing=True,
    )

    assert "target_limit = None" in script
    assert "window.__tweetkbOrder = []" in script
    assert "is_bookmarks_url" in script
    assert "hostname" in script
    assert "u.path.rstrip" not in script
    assert "pathname" not in script
    assert '"at_bottom": bool(at_bottom)' in script
    compile(script, "<browser-harness-script>", "exec")


def test_extractor_js_is_valid_javascript(tmp_path):
    collector = BrowserHarnessCollector(
        store=object(),
        checkpoint=Checkpoint(tmp_path / "checkpoint.json"),
    )
    script = collector._extractor_js()
    declaration = "const tweetTextNodes = Array.from(article.querySelectorAll('[data-testid=\"tweetText\"]'))"
    assert declaration in script
    assert script.index(declaration) < script.index("const tweetText = tweetTextNodes")
    assert "time.closest('a[href]')" in script
    assert "status" in script
    assert "document" in script or "querySelector" in script


def test_interactive_collect_defaults_to_apple_events():
    command = _interactive_command_for_choice(
        "1",
        input_fn=_answers(["", "y", "", ""]),
    )
    assert command[0] == "collect"
    assert "--apple-events" in command
    assert "--all" in command


def _answers(values):
    iterator = iter(values)
    return lambda _prompt: next(iterator)


def _collected_item(status_id: str) -> dict:
    return {
        "status_id": status_id,
        "status_url": f"https://x.com/alice/status/{status_id}",
        "author_handle": "alice",
        "author_name": "Alice",
        "tweet_text": f"tweet {status_id}",
        "raw_text": f"tweet {status_id}",
        "links": [],
    }


def test_collector_default_checkpoint_lives_beside_the_database(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    collector = BrowserHarnessCollector(store=store)

    assert collector.checkpoint.path == tmp_path / "checkpoint.json"

    store.close()


def test_public_collect_rejects_partial_reconcile_before_touching_browser(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    collector = BrowserHarnessCollector(store=store, checkpoint=Checkpoint(tmp_path / "checkpoint.json"))

    with pytest.raises(ValueError, match="reconcile requires"):
        collector.collect(reconcile=True, all_bookmarks=False, apple_events=True)

    store.close()


def test_incomplete_scan_does_not_retire_rows(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    add_bookmark(store, "1", "kept", handle="alice")
    add_bookmark(store, "2", "must stay active", handle="alice")
    collector = BrowserHarnessCollector(store=store, checkpoint=Checkpoint(tmp_path / "checkpoint.json"))

    result = collector._save_payload(
        {"items": [_collected_item("1")], "batches": 1, "scan_complete": False},
        reconcile=True,
    )
    still_active_row = store.get_bookmark_by_status("2")
    assert still_active_row is not None
    still_active = still_active_row["is_active"]
    store.close()

    assert result.reconciled is False
    assert result.inactive == 0
    assert still_active == 1


def test_completed_scan_retires_unseen_rows(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    add_bookmark(store, "1", "kept", handle="alice")
    add_bookmark(store, "2", "retired", handle="alice")
    collector = BrowserHarnessCollector(store=store, checkpoint=Checkpoint(tmp_path / "checkpoint.json"))

    result = collector._save_payload(
        {
            "items": [_collected_item("1")],
            "batches": 1,
            "scan_complete": True,
            "at_bottom": True,
            "stop_reason": "end_of_feed",
        },
        reconcile=True,
    )
    retired = store.get_bookmark_by_status("2")
    assert retired is not None
    retired_active = retired["is_active"]
    store.close()

    assert result.reconciled is True
    assert result.inactive == 1
    assert retired_active == 0


def test_completed_scan_requires_bottom_proof_before_reconcile(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    add_bookmark(store, "1", "kept", handle="alice")
    collector = BrowserHarnessCollector(store=store, checkpoint=Checkpoint(tmp_path / "checkpoint.json"))

    rejected = collector._save_payload(
        {
            "items": [_collected_item("1")],
            "batches": 1,
            "scan_complete": True,
            "at_bottom": False,
            "stop_reason": "end_of_feed",
        },
        reconcile=True,
    )
    row = store.get_bookmark_by_status("1")
    assert row is not None
    active_after_rejection = row["is_active"]

    accepted = collector._save_payload(
        {
            "items": [_collected_item("1")],
            "batches": 2,
            "scan_complete": True,
            "at_bottom": True,
            "stop_reason": "end_of_feed",
        },
        reconcile=True,
    )
    store.close()

    assert rejected.reconciled is False
    assert rejected.at_bottom is False
    assert active_after_rejection == 1
    assert accepted.reconciled is True
    assert accepted.at_bottom is True
    assert accepted.stop_reason == "end_of_feed"


def test_non_end_stop_reason_never_reconciles_even_with_bottom(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    add_bookmark(store, "1", "kept", handle="alice")
    add_bookmark(store, "2", "retired", handle="alice")
    collector = BrowserHarnessCollector(store=store, checkpoint=Checkpoint(tmp_path / "checkpoint.json"))

    result = collector._save_payload(
        {
            "items": [_collected_item("1")],
            "batches": 1,
            "scan_complete": True,
            "at_bottom": True,
            "stop_reason": "rate_limited",
        },
        reconcile=True,
    )
    retired = store.get_bookmark_by_status("2")
    assert retired is not None
    still_active = retired["is_active"]
    store.close()

    assert result.reconciled is False
    assert result.scan_complete is False
    assert still_active == 1


def test_apple_events_runner_drains_cursor_after_stop(store, monkeypatch):
    import json

    import tweetkb.chrome_session as chrome_session
    import tweetkb.collect_runner as collect_runner
    from tweetkb.collector import BrowserHarnessCollector

    def snapshot(item_id: str, total: int) -> str:
        return json.dumps(
            {
                "ok": True,
                "items": []
                if not item_id
                else [
                    {
                        "status_id": item_id,
                        "status_url": f"https://x.com/alice/status/{item_id}",
                        "author_handle": "alice",
                        "author_name": "Alice",
                        "tweet_text": f"tweet {item_id}",
                        "raw_text": f"tweet {item_id}",
                        "links": [],
                    }
                ],
                "total": total,
                "metrics": {"at_bottom": False},
            }
        )

    responses = iter(
        [
            "started",
            snapshot("1", 2),
            "stopped",
            snapshot("2", 2),
            snapshot("", 2),
        ]
    )
    monkeypatch.setattr(chrome_session, "eval_js", lambda *_args: next(responses))
    monkeypatch.setattr(collect_runner, "poll_seconds", lambda **_kwargs: 0)
    monkeypatch.setattr("tweetkb.collector.time.sleep", lambda _seconds: None)

    collector = BrowserHarnessCollector(store=store)
    result = collector._collect_apple_events_runner(
        object(),
        known={"1"},
        known_streak=0,
        stop_at_existing=True,
        target=None,
    )

    assert [item["status_id"] for item in result["items"]] == ["1", "2"]
    assert {row["status_id"] for row in store.list_bookmarks()} == {"1", "2"}


@pytest.mark.parametrize("allow_restart", [False, True])
def test_normal_chrome_restart_is_opt_in(monkeypatch, tmp_path, allow_restart):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    collector = BrowserHarnessCollector(
        store=store,
        checkpoint=Checkpoint(tmp_path / "checkpoint.json"),
        allow_chrome_restart=allow_restart,
    )
    captured = {}

    def fake_find(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("cdp unavailable")

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/browser-harness")
    monkeypatch.setattr("tweetkb.collector.find_normal_chrome_cdp_ws", fake_find)
    monkeypatch.setattr("tweetkb.collector._apple_events_javascript_available", lambda _app: False)
    monkeypatch.delenv("BU_CDP_WS", raising=False)

    if allow_restart:
        with pytest.raises(RuntimeError, match="cdp unavailable"):
            collector.collect(limit=1, normal_chrome=True, wait_seconds=0.01)
    else:
        with pytest.raises(RuntimeError, match="Normal Chrome was not restarted"):
            collector.collect(limit=1, normal_chrome=True, wait_seconds=0.01)

    assert captured["auto_start_debug"] is allow_restart
    store.close()


@pytest.mark.parametrize(
    ("payload", "attr"),
    [
        ({"login_required": True}, "login_required"),
        (
            {"needs_bookmarks_tab": True, "wrong_tab": True, "message": "Open the Bookmarks tab"},
            "needs_bookmarks_tab",
        ),
    ],
)
def test_normal_chrome_apple_events_fallback_preserves_status_and_known_streak(
    monkeypatch, tmp_path, payload, attr
):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    collector = BrowserHarnessCollector(
        store=store,
        checkpoint=Checkpoint(tmp_path / "checkpoint.json"),
    )
    captured = {}

    def fake_find(**_kwargs):
        raise RuntimeError("cdp unavailable")

    def fake_apple_events(**kwargs):
        captured.update(kwargs)
        return {
            "tweets": [],
            "batches": 0,
            "scrollY": 0,
            "pageHeight": 0,
            "visibleArticles": 0,
            **payload,
        }

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/browser-harness")
    monkeypatch.setattr("tweetkb.collector.find_normal_chrome_cdp_ws", fake_find)
    monkeypatch.setattr("tweetkb.collector._apple_events_javascript_available", lambda _app: True)
    monkeypatch.setattr(collector, "_collect_with_apple_events", fake_apple_events)
    monkeypatch.delenv("BU_CDP_WS", raising=False)

    result = collector.collect(limit=5, normal_chrome=True, known_streak=3, wait_seconds=0.01)

    assert getattr(result, attr) is True
    assert captured["known_streak"] == 3
    store.close()


def test_make_collector_passes_allow_chrome_restart(monkeypatch, tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    monkeypatch.setattr("tweetkb.cli.load_config", lambda: {})
    args = argparse.Namespace(
        browser_app=None,
        browser_profile=None,
        debug_port=None,
        allow_chrome_restart=True,
    )

    collector = _make_collector(store, args)

    assert collector.allow_chrome_restart is True
    store.close()


def test_cli_rejects_allow_chrome_restart_without_normal_chrome(monkeypatch, tmp_path, capsys):
    db_path = tmp_path / "bookmarks.sqlite3"
    store = Store(db_path, create=True)
    store.init()
    store.close()
    monkeypatch.setattr(
        "tweetkb.cli._make_collector",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("collector must not be built")),
    )
    args = argparse.Namespace(
        cmd="collect",
        all=False,
        stop_at_existing=True,
        normal_chrome=False,
        allow_chrome_restart=True,
    )

    code = _dispatch(args, db_path)

    assert code == 2
    assert "--allow-chrome-restart only applies with --normal-chrome" in capsys.readouterr().err
