"""Shared per-row gates for the six export adapters.

Every adapter pulls rows from ``Store.list_bookmarks`` (which never returns
deleted rows) and then applies the same include/exclude/review gates. The
per-format rendering stays in each adapter; only the selection logic lives here.
"""
from __future__ import annotations


def normalize_category_sets(
    include_categories: set[str] | None,
    exclude_categories: set[str] | None,
) -> tuple[set[str], set[str]]:
    """Strip blanks from the category allow/deny lists."""
    return (
        {c.strip() for c in (include_categories or set()) if c.strip()},
        {c.strip() for c in (exclude_categories or set()) if c.strip()},
    )


def export_row_rejected(
    row,
    primary_cat: str | None,
    *,
    include_categories: set[str],
    exclude_categories: set[str],
    exclude_review: bool,
) -> bool:
    """True when a row must be skipped from an export.

    Deleted rows never reach here: ``list_bookmarks`` always filters
    ``is_deleted``. Confidence filtering stays in the adapters: most read the
    bookmark-level ``confidence``, the spec reads classification confidence.
    """
    if not row["is_exportable"]:
        return True
    if include_categories and primary_cat not in include_categories:
        return True
    if exclude_categories and primary_cat in exclude_categories:
        return True
    if exclude_review and row["needs_review"]:
        return True
    return False
