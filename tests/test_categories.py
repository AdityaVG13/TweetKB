"""The category taxonomy has exactly one home.

classifier.py owns the 21-category taxonomy, categories.py re-exports it
for the HTTP UI, and migrations.py seeds the same slugs into fresh
databases. These tests pin all three together so the maps cannot drift
apart again.
"""

from tweetkb import categories, classifier
from tweetkb.classifier import KEYWORDS
from tweetkb.db import Store
from tweetkb.migrations import CATEGORY_SEED


def test_taxonomy_is_single_sourced():
    assert categories.CATEGORIES == classifier.CATEGORIES
    assert categories.CATEGORY_LABELS == classifier.CATEGORY_LABELS


def test_seed_matches_taxonomy():
    assert {slug for slug, _label, _desc, _exp, _rev in CATEGORY_SEED} == set(classifier.CATEGORIES)


def test_fresh_database_seeds_full_taxonomy(tmp_path):
    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()

    seeded = {row["slug"]: row["label"] for row in store.conn.execute("SELECT slug, label FROM categories")}

    assert set(seeded) == set(classifier.CATEGORIES)
    assert all(seeded[slug] == classifier.CATEGORY_LABELS[slug] for slug in seeded)
    store.close()


def test_builtin_rows_carry_matching_rules(tmp_path):
    import json

    store = Store(tmp_path / "db.sqlite3", create=True)
    store.init()

    rows = {
        row["slug"]: row
        for row in store.conn.execute("SELECT slug, keywords_json, domains_json, is_custom FROM categories")
    }

    assert set(rows) == set(classifier.CATEGORIES)
    for slug, row in rows.items():
        assert json.loads(row["keywords_json"]) == list(KEYWORDS.get(slug, ()))
        assert row["is_custom"] == 0
    assert json.loads(rows["papers"]["domains_json"]).get("arxiv.org", 0) > 0
    store.close()
