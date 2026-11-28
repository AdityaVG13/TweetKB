"""Single-commit saves and harness liveness probes."""

import stat

from tweetkb.collector import BrowserHarnessCollector
from tweetkb.db import Store


def _items(n):
    return [
        {
            "status_id": str(5000 + i),
            "status_url": f"https://x.com/u/status/{5000 + i}",
            "tweet_text": f"probe tweet {i} about agents",
            "author_handle": "probe",
            "author_name": "Probe",
            "captured_at": "2026-11-28T00:00:00+00:00",
        }
        for i in range(n)
    ]


def test_save_payload_commits_once(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    commits = []
    store.conn.set_trace_callback(lambda sql: commits.append(sql) if sql == "COMMIT" else None)
    collector = BrowserHarnessCollector(store=store)
    result = collector._save_payload({"items": _items(20), "batches": 1})
    assert result.saved == 20
    assert commits == ["COMMIT"]
    store.close()


def _fake_harness(path, body):
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


def test_probe_harness_version_parses(tmp_path):
    from tweetkb.collector import probe_harness_version

    exe = _fake_harness(tmp_path / "browser-harness", 'echo "browser-harness 0.1.13"')
    assert probe_harness_version(exe) == (0, 1, 13)


def test_probe_harness_version_unknown_on_failure(tmp_path):
    from tweetkb.collector import probe_harness_version

    exe = _fake_harness(tmp_path / "browser-harness", "exit 3")
    assert probe_harness_version(exe) is None
    assert probe_harness_version("/nonexistent/binary") is None


def test_harness_stale_flags_old_releases():
    from tweetkb.collector import MIN_HARNESS_VERSION, harness_stale

    assert harness_stale((0, 0, 9)) is True
    assert harness_stale(MIN_HARNESS_VERSION) is False
    assert harness_stale((0, 1, 13)) is False
    assert harness_stale(None) is False


def test_resolve_harness_profile_env_override(tmp_path, monkeypatch):
    from tweetkb.chrome_debug import resolve_harness_profile

    custom = tmp_path / "hp"
    custom.mkdir()
    monkeypatch.setenv("BROWSER_HARNESS_PROFILE", str(custom))
    assert resolve_harness_profile() == custom


def test_resolve_harness_profile_missing_raises(tmp_path, monkeypatch):
    import pytest

    from tweetkb.chrome_debug import resolve_harness_profile

    missing = tmp_path / "nope"
    monkeypatch.setenv("BROWSER_HARNESS_PROFILE", str(missing))
    with pytest.raises(RuntimeError, match="browser-harness profile not found"):
        resolve_harness_profile()
    monkeypatch.delenv("BROWSER_HARNESS_PROFILE", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(RuntimeError, match="browser-harness profile not found"):
        resolve_harness_profile()
