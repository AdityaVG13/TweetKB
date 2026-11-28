from tweetkb.db import Store


def _seed(store: Store) -> None:
    store.conn.execute(
        "INSERT INTO bookmarks (status_id, status_url, author_handle, tweet_text, content_hash)"
        " VALUES ('1', 'https://x.com/u/status/1', 'alice', 'hello', 'h1')"
    )
    store._commit()


def test_nested_transaction_is_atomic(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    _seed(store)
    try:
        with store.transaction():
            store.conn.execute("UPDATE bookmarks SET tweet_text = 'outer' WHERE status_id = '1'")
            with store.transaction():
                store.conn.execute("UPDATE bookmarks SET tweet_text = 'inner' WHERE status_id = '1'")
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    row = store.conn.execute("SELECT tweet_text FROM bookmarks WHERE status_id = '1'").fetchone()
    assert row["tweet_text"] == "hello"
    store.close()


def test_nested_transaction_commits_once(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()
    _seed(store)
    with store.transaction():
        store.conn.execute("UPDATE bookmarks SET tweet_text = 'outer' WHERE status_id = '1'")
        with store.transaction():
            store.conn.execute("UPDATE bookmarks SET tweet_text = 'inner' WHERE status_id = '1'")
    row = store.conn.execute("SELECT tweet_text FROM bookmarks WHERE status_id = '1'").fetchone()
    assert row["tweet_text"] == "inner"
    store.close()
