"""Shared command plumbing: parsing helpers, analysis runner, collector factory."""
from __future__ import annotations

import argparse
import sys
from datetime import date

from ..chrome_debug import resolve_browser_profile
from ..collector import BrowserHarnessCollector
from ..config import load_config


def _iso_date(value: str) -> str:
    """Reject date filters that would silently match nothing (typos, junk)."""
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"expected YYYY-MM-DD, got {value!r}"
        ) from exc
    return value


def _parse_csv_set(value: str | None) -> set[str]:
    return {item.strip() for item in (value or "").split(",") if item.strip()}


def _print_progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _run_analysis(args, store) -> dict:
    from ..analyzer import run_analysis

    include_cats = _parse_csv_set(args.include_category) or None
    exclude_cats = _parse_csv_set(args.exclude_category) or None
    return run_analysis(
        store,
        stage=args.stage,
        provider=args.provider,
        changed_only=args.changed_only,
        include_categories=include_cats,
        exclude_categories=exclude_cats,
        needs_review=args.needs_review,
        review_state=args.review_state,
        limit=args.limit,
        progress=_print_progress,
    )


def _print_analysis_result(result: dict) -> None:
    print(
        f"selected={result['selected']} analyzed={result['total']} classified={result['classified']} "
        f"entities_added={result['entities_added']} embedded={result['embedded']}"
    )


def _make_collector(store, args):
    config = load_config()
    browser_cfg = config.get("browser", {})
    app = args.browser_app or browser_cfg.get("app", "Google Chrome")
    return BrowserHarnessCollector(
        store,
        browser_app=app,
        browser_profile=resolve_browser_profile(app, args.browser_profile or browser_cfg.get("profile") or None),
        debug_port=args.debug_port or browser_cfg.get("debug_port", 9222),
        allow_chrome_restart=bool(getattr(args, "allow_chrome_restart", False)),
    )
