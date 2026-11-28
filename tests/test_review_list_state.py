import argparse

import pytest

from tweetkb.commands import curate


def _seed(store):
    for sid in ("11", "22"):
        store.upsert_bookmark(
            {
                "status_id": sid,
                "status_url": f"https://x.com/alice/status/{sid}",
                "author_handle": "alice",
                "tweet_text": f"bookmark {sid}",
            }
        )
    row = store.get_bookmark_by_status("11")
    store.review_bookmark(int(row["id"]), "approved", exportable=True)


def _args(**kwargs):
    base = {"cmd": "review", "review_cmd": "list", "category": None, "state": None, "limit": 50}
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_review_list_state_filters_queue(store, capsys):
    _seed(store)
    assert curate.run(_args(), store, None) == 0
    assert "22" in capsys.readouterr().out

    assert curate.run(_args(state="new"), store, None) == 0
    out = capsys.readouterr().out
    assert "22" in out and "11" not in out

    assert curate.run(_args(state="approved"), store, None) == 0
    out = capsys.readouterr().out
    assert "11" not in out and "22" not in out


def test_review_list_state_rejects_unknown(store):
    _seed(store)
    with pytest.raises(ValueError):
        curate.run(_args(state="bogus"), store, None)
