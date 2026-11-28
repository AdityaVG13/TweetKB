"""Category taxonomy: single-sourced from the classifier.

The classifier owns the 21-category taxonomy it emits. This module
re-exports it for consumers that only need the labels (the HTTP review
UI), so the two can never drift apart again.
"""

from .classifier import CATEGORIES, CATEGORY_LABELS

__all__ = ["CATEGORIES", "CATEGORY_LABELS"]
