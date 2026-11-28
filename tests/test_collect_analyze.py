"""collect chains analysis in one command."""

from __future__ import annotations

import argparse

from tweetkb.cli import _dispatch
from tweetkb.collector import CollectResult
from tweetkb.db import Store


def _args(**overrides):
    base = dict(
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
        reconcile=False,
        analyze=True,
    )
    base.update(overrides)
    return argparse.Namespace(**base)


def _run_collect(monkeypatch, tmp_path, saved, analyze):
    from tweetkb.commands import collect as collect_mod

    class FakeCollector:
        def collect(self, limit, batch_size, wait, **kwargs):
            return CollectResult(saved=saved, seen=saved, batches=1)

    db_path = tmp_path / "bookmarks.sqlite3"
    store = Store(db_path, create=True)
    store.init()
    store.close()
    monkeypatch.setattr(
        "tweetkb.commands.collect._make_collector", lambda store, args: FakeCollector()
    )
    calls = []
    fake_result = {
        "selected": 0,
        "total": 0,
        "classified": 0,
        "entities_added": 0,
        "embedded": 0,
    }
    monkeypatch.setattr(
        collect_mod, "_run_analysis", lambda args, store: calls.append(args) or fake_result
    )
    code = _dispatch(_args(analyze=analyze), db_path)
    return code, calls


def test_collect_runs_analysis_when_rows_saved(monkeypatch, tmp_path, capsys):
    code, calls = _run_collect(monkeypatch, tmp_path, saved=3, analyze=True)
    assert code == 0
    assert len(calls) == 1
    assert calls[0].stage == "all"
    assert calls[0].changed_only is True


def test_collect_no_analyze_skips_analysis(monkeypatch, tmp_path):
    code, calls = _run_collect(monkeypatch, tmp_path, saved=3, analyze=False)
    assert code == 0
    assert calls == []


def test_collect_without_new_rows_skips_analysis(monkeypatch, tmp_path):
    code, calls = _run_collect(monkeypatch, tmp_path, saved=0, analyze=True)
    assert code == 0
    assert calls == []
