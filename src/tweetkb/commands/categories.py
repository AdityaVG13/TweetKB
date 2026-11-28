"""Category commands: list, add, remove.

Categories are data: built-ins ship matching rules, users can add their own.
Adding a category re-runs classification so existing bookmarks pick it up.
Removing one deletes its labels and re-runs classification so they disappear.
"""
from __future__ import annotations

import json


def register_category(sub) -> None:
    category = sub.add_parser("category", help="Manage bookmark categories")
    category_sub = category.add_subparsers(dest="category_cmd", required=True)
    category_list = category_sub.add_parser("list", help="List categories and their matching rules")
    category_list.add_argument("--json", action="store_true", dest="as_json")
    category_add = category_sub.add_parser("add", help="Add a custom category")
    category_add.add_argument("slug", help="URL-safe name, e.g. gardening")
    category_add.add_argument("--label", default="", help="Display label (defaults to title case)")
    category_add.add_argument(
        "--keywords",
        default="",
        help="Comma-separated match terms, e.g. 'garden,plants,soil'",
    )
    category_add.add_argument(
        "--domains",
        default="",
        help="Comma-separated domain=weight boosts, e.g. 'gardenweb.com=4'",
    )
    category_add.add_argument(
        "--no-reanalyze",
        action="store_true",
        help="Skip re-running classification after adding",
    )
    category_remove = category_sub.add_parser("remove", help="Remove a custom category")
    category_remove.add_argument("slug", help="Custom category slug")
    category_remove.add_argument(
        "--no-reanalyze",
        action="store_true",
        help="Skip re-running classification after removing",
    )


def _parse_domains(value: str) -> dict[str, float]:
    domains: dict[str, float] = {}
    for item in (value or "").split(","):
        item = item.strip()
        if not item:
            continue
        if "=" in item:
            domain, _, weight = item.partition("=")
            try:
                domains[domain.strip().lower()] = float(weight)
            except ValueError as exc:
                raise ValueError(f"Bad domain boost: {item!r} (expected domain=weight)") from exc
        else:
            domains[item.lower()] = 1.0
    return domains


def _cmd_list(args, store) -> int:
    as_json = bool(getattr(args, "as_json", False))
    rows = store.conn.execute("SELECT * FROM categories ORDER BY label").fetchall()
    if as_json:
        print(json.dumps([dict(row) for row in rows], ensure_ascii=True))
        return 0
    for row in rows:
        custom = "custom" if row["is_custom"] else "built-in"
        keywords = ", ".join(json.loads(row["keywords_json"] or "[]")[:6])
        print(f"  [{row['slug']}] {row['label']} ({custom}) :: {keywords}")
    return 0


def _cmd_add(args, store) -> int:
    keywords = [item.strip() for item in args.keywords.split(",") if item.strip()]
    domains = _parse_domains(args.domains)
    slug = store.add_custom_category(args.slug, label=args.label, keywords=keywords, domains=domains)
    print(f"added {slug}")
    if not args.no_reanalyze:
        from ..analyzer import run_analysis
        from ._common import _print_analysis_result, _print_progress

        result = run_analysis(store, stage="classify", changed_only=False, progress=_print_progress)
        _print_analysis_result(result)
    return 0


def _cmd_remove(args, store) -> int:
    store.remove_custom_category(args.slug)
    print(f"removed {args.slug.strip().lower()}")
    if not getattr(args, "no_reanalyze", False):
        from ..analyzer import run_analysis
        from ._common import _print_analysis_result, _print_progress

        result = run_analysis(store, stage="classify", changed_only=False, progress=_print_progress)
        _print_analysis_result(result)
    return 0


def run(args, store, db_path) -> int:
    if args.cmd == "category":
        if args.category_cmd == "list":
            return _cmd_list(args, store)
        if args.category_cmd == "add":
            return _cmd_add(args, store)
        if args.category_cmd == "remove":
            return _cmd_remove(args, store)
    return 0
