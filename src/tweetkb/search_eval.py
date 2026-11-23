"""Private, deterministic search regression corpus.

The public test suite uses synthetic fixtures. A real archive gets a small
golden corpus captured from its own database: expected match counts and the
stable top status IDs for each query. Capture it once, review the change when
it drifts, then keep it out of git.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .search import search_bookmarks_meta

DEFAULT_QUERIES = (
    "rust",
    "mcp",
    "quantization",
    "video",
    "agent",
    "local-first",
)


def capture_eval(
    store,
    queries: list[str] | tuple[str, ...] = DEFAULT_QUERIES,
    *,
    limit: int = 3,
    active_only: bool = True,
) -> dict[str, Any]:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("search eval limit must be a positive integer")
    cases: list[dict[str, Any]] = []
    for query in queries:
        query = (query or "").strip()
        if not query:
            continue
        result = search_bookmarks_meta(store, query, limit=limit, active_only=active_only)
        cases.append(
            {
                "query": query,
                "count": result.total,
                "top": [hit.status_id for hit in result.hits],
            }
        )
    if not cases:
        raise ValueError("search eval needs at least one non-empty query")
    return {
        "version": 1,
        "active_only": bool(active_only),
        "limit": int(limit),
        "cases": cases,
    }


def check_eval(store, payload: dict[str, Any]) -> list[str]:
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("search eval must be a version 1 object")
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("search eval must contain at least one case")
    active_only = payload.get("active_only", True)
    if not isinstance(active_only, bool):
        raise ValueError("search eval active_only must be a boolean")
    default_limit = payload.get("limit", 3)
    if isinstance(default_limit, bool) or not isinstance(default_limit, int) or default_limit < 1:
        raise ValueError("search eval limit must be a positive integer")
    failures: list[str] = []
    for raw_case in cases:
        if not isinstance(raw_case, dict):
            failures.append("case is not an object")
            continue
        query = str(raw_case.get("query") or "").strip()
        if not query:
            failures.append("case has no query")
            continue
        expected_count = raw_case.get("count")
        if (
            isinstance(expected_count, bool)
            or not isinstance(expected_count, int)
            or expected_count < 0
        ):
            failures.append(f"{query}: count must be a non-negative integer")
            continue
        expected_top = raw_case.get("top") or []
        if not isinstance(expected_top, list):
            failures.append(f"{query}: top must be a list")
            continue
        result = search_bookmarks_meta(store, query, limit=default_limit, active_only=active_only)
        actual_top = [hit.status_id for hit in result.hits]
        if result.total != expected_count:
            failures.append(f"{query}: count {result.total} != {expected_count}")
        if actual_top != [str(item) for item in expected_top]:
            failures.append(f"{query}: top {actual_top} != {expected_top}")
    return failures


def write_eval(path: Path, payload: dict[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def load_eval(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read search eval {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("search eval must contain an object")
    return payload
