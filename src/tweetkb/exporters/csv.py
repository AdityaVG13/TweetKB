from __future__ import annotations

import csv
from pathlib import Path

from ._common import export_row_rejected, normalize_category_sets


def export_csv(
    store,
    out_path: Path,
    include_categories: set[str] | None = None,
    exclude_categories: set[str] | None = None,
    exclude_review: bool = False,
    min_confidence: float = 0.0,
    include_inactive: bool = False,
) -> tuple[int, int]:
    """Export bookmarks as a flat CSV file."""
    out_path = Path(out_path)
    include_categories, exclude_categories = normalize_category_sets(include_categories, exclude_categories)

    bookmarks = store.list_bookmarks(include_inactive=include_inactive)
    exported = 0
    skipped = 0

    fieldnames = [
        "status_id", "status_url", "author_handle", "author_name",
        "tweet_text", "summary", "primary_category", "confidence",
        "review_state", "categories", "entities", "links", "tags",
        "captured_at", "created_at",
    ]

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()

        for row in bookmarks:
            bookmark_id = int(row["id"])
            classifs = store.get_bookmark_classifications(bookmark_id)
            primary_cat = next((c["category_slug"] for c in classifs if c["is_primary"]), "misc")
            if export_row_rejected(
                row,
                primary_cat,
                include_categories=include_categories,
                exclude_categories=exclude_categories,
                exclude_review=exclude_review,
            ):
                skipped += 1
                continue
            if float(row.get("confidence", 0)) < min_confidence:
                skipped += 1
                continue

            links = store.get_bookmark_links(bookmark_id)
            entities = store.get_bookmark_entities(bookmark_id)
            tags = store.get_bookmark_tags(bookmark_id)

            writer.writerow({
                "status_id": str(row["status_id"]),
                "status_url": row["status_url"],
                "author_handle": row["author_handle"],
                "author_name": row["author_name"],
                "tweet_text": (row["tweet_text"] or "").replace("\n", " "),
                "summary": (row["summary"] or "").replace("\n", " "),
                "primary_category": primary_cat,
                "confidence": float(row.get("confidence", 0)) if "confidence" in row else "",
                "review_state": row["review_state"],
                "categories": "|".join(c["category_slug"] for c in classifs),
                "entities": "|".join(e["name"] for e in entities),
                "links": "|".join(link["url"] for link in links),
                "tags": "|".join(tags),
                "captured_at": row["captured_at"],
                "created_at": row["created_at"],
            })
            exported += 1

    return exported, skipped
