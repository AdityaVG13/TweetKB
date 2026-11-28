"""User-defined categories with fuzzy matching.

Rules are data (slug + keywords + optional domain boosts), not code.
The classifier accepts a rule set and matches with three signals:
exact phrase hits, token overlap, and bounded near-miss.
"""

from tweetkb.classifier import classify_text

GARDEN_RULES = [
    {"slug": "gardening", "label": "Gardening", "keywords": ("garden", "plants", "soil", "permaculture")},
    {"slug": "misc", "label": "Misc", "keywords": ()},
]


def test_custom_category_matches_by_keyword():
    result = classify_text("my soil mix for tomato plants this spring", (), rules=GARDEN_RULES)

    assert result["primary"] == "gardening"


def test_token_overlap_matches_without_literal():
    rules = [
        {
            "slug": "infra",
            "label": "Infra",
            "keywords": ("kubernetes cluster deployment", "container orchestration"),
        },
        {"slug": "misc", "label": "Misc", "keywords": ()},
    ]

    result = classify_text("our container platform runs the deployment", (), rules=rules)

    assert result["primary"] == "infra"


def test_near_miss_typo_still_matches():
    result = classify_text("kubernates RBAC is confusing", (), rules=None)

    slugs = [item["slug"] for item in result["categories"]]
    assert "infra" in slugs


def test_custom_domain_boost_applies():
    rules = [
        {
            "slug": "gardening",
            "label": "Gardening",
            "keywords": ("garden",),
            "domains": {"gardenweb.com": 4},
        },
        {"slug": "misc", "label": "Misc", "keywords": ()},
    ]

    result = classify_text(
        "a quiet afternoon note",
        ("https://gardenweb.com/thread/12",),
        rules=rules,
    )

    assert result["primary"] == "gardening"


def test_no_match_falls_back_to_misc():
    result = classify_text("zzzzqqqq unrelated static", (), rules=GARDEN_RULES)

    assert result["primary"] == "misc"
    assert result["needs_review"] is True


def test_default_rules_unchanged_without_rules_arg():
    result = classify_text("the arxiv paper on diffusion models")

    assert result["primary"] == "papers"
