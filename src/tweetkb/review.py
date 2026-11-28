from __future__ import annotations

from enum import Enum


class ReviewState(str, Enum):
    NEW = "new"
    NEEDS_REVIEW = "needs-review"
    APPROVED = "approved"
    EXCLUDED = "excluded"
    ARCHIVED = "archived"
    PROJECT_CANDIDATE = "project-candidate"
    UNBOOKMARKED = "unbookmarked"


# States whose rows belong in the review queue. Terminal states
# (approved, excluded, ...) must never carry needs_review=1.
QUEUED_STATES = frozenset({ReviewState.NEW, ReviewState.NEEDS_REVIEW})


def state_is_queued(state: ReviewState | str) -> bool:
    """Whether a row in this review state may sit in the review queue."""
    return parse_review_state(state) in QUEUED_STATES


def parse_review_state(value: ReviewState | str) -> ReviewState:
    """Coerce a stored or user-supplied review state, rejecting unknown values."""
    try:
        return ReviewState(value)
    except ValueError:
        allowed = ", ".join(sorted(item.value for item in ReviewState))
        raise ValueError(f"Unknown review state: {value!r} (expected one of: {allowed})") from None
