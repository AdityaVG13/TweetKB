from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .commands import (
    analyze as analyze_cmd,
)
from .commands import (
    categories as categories_cmd,
)
from .commands import (
    collect as collect_cmd,
)
from .commands import (
    curate as curate_cmd,
)
from .commands import export_cmd
from .commands import (
    ops as ops_cmd,
)
from .commands import (
    read as read_cmd,
)
from .commands._common import _make_collector  # noqa: F401  (re-exported for tests)
from .config import resolve_db_path
from .db import Store as DBStore
from .wizard import (
    _interactive_command_for_choice,  # noqa: F401  (re-exported for tests)
    _interactive_menu,
)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        from .agent import USAGE

        print(USAGE, end="" if USAGE.endswith("\n") else "\n")
        return 0

    rewritten = _rewrite_argv(argv)
    if rewritten is None:
        return 2
    argv = rewritten

    parser = argparse.ArgumentParser(prog="tweetkb")
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--browser-app", default=None)
    parser.add_argument("--browser-profile", type=Path, default=None)
    parser.add_argument("--debug-port", type=int, default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)

    ops_cmd.register_init(sub)
    ops_cmd.register_migrate(sub)
    collect_cmd.register_collect(sub)
    collect_cmd.register_enrich(sub)
    collect_cmd.register_login(sub)
    collect_cmd.register_chrome_debug(sub)
    analyze_cmd.register_analyze(sub)
    analyze_cmd.register_analyze_export(sub)
    analyze_cmd.register_classify(sub)
    analyze_cmd.register_entities(sub)
    analyze_cmd.register_embed(sub)
    analyze_cmd.register_cluster(sub)
    analyze_cmd.register_projects(sub)
    export_cmd.register_export(sub)
    curate_cmd.register_review(sub)
    categories_cmd.register_category(sub)
    analyze_cmd.register_graph(sub)
    read_cmd.register_search(sub)
    read_cmd.register_listing(sub)
    sub.add_parser("tui", help="Instrument-panel TUI (search, meters, mermaid graph)")
    sub.add_parser("wizard", help="Numbered command menu")
    cap = sub.add_parser("capabilities", help="Print the machine-readable CLI contract")
    cap.add_argument("--json", action="store_true", dest="as_json", help="Always JSON; flag accepted for agents")
    sub.add_parser("agent-guide", help="Print a paste-ready handbook for agents")
    read_cmd.register_next(sub)
    ops_cmd.register_doctor(sub)
    export_cmd.register_media_export(sub)
    ops_cmd.register_release_audit(sub)
    ops_cmd.register_benchmark(sub)
    ops_cmd.register_compact(sub)
    read_cmd.register_stats(sub)
    read_cmd.register_digest(sub)
    read_cmd.register_related(sub)
    read_cmd.register_map(sub)
    read_cmd.register_atlas(sub)
    curate_cmd.register_repair_links(sub)
    curate_cmd.register_unbookmark(sub)
    ops_cmd.register_serve(sub)

    args = parser.parse_args(argv)

    if args.cmd == "release-audit":
        from .commands.ops import _cmd_release_audit

        return _cmd_release_audit(args)
    if args.cmd == "capabilities":
        from .agent import capabilities_json

        print(capabilities_json(), end="")
        return 0
    if args.cmd == "agent-guide":
        from .agent import AGENT_GUIDE

        print(AGENT_GUIDE)
        return 0
    if args.cmd == "wizard":
        try:
            return _interactive_menu(main)
        except KeyboardInterrupt:
            print("\nInterrupted.", file=sys.stderr)
            return 130

    # Resolve db path
    db_path = resolve_db_path(getattr(args, "db", None))

    try:
        return _dispatch(args, db_path)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        if "--debug" in sys.argv:
            raise
        return 1


def _dispatch(args, db_path: Path) -> int:
    """Create the store, then hand off to the owning command group."""
    handlers = {
        "init": ops_cmd.run,
        "migrate": ops_cmd.run,
        "doctor": ops_cmd.run,
        "compact": ops_cmd.run,
        "benchmark": ops_cmd.run,
        "serve": ops_cmd.run,
        "stats": read_cmd.run,
        "digest": read_cmd.run,
        "next": read_cmd.run,
        "related": read_cmd.run,
        "map": read_cmd.run,
        "atlas": read_cmd.run,
        "search": read_cmd.run,
        "find": read_cmd.run,
        "list": read_cmd.run,
        "review": curate_cmd.run,
        "unbookmark": curate_cmd.run,
        "repair-links": curate_cmd.run,
        "category": categories_cmd.run,
        "analyze": analyze_cmd.run,
        "classify": analyze_cmd.run,
        "entities": analyze_cmd.run,
        "embed": analyze_cmd.run,
        "cluster": analyze_cmd.run,
        "projects": analyze_cmd.run,
        "graph": analyze_cmd.run,
        "export": export_cmd.run,
        "analyze-export": export_cmd.run,
        "media-export": export_cmd.run,
        "collect": collect_cmd.run,
        "enrich": collect_cmd.run,
        "login": collect_cmd.run,
        "chrome-debug": collect_cmd.run,
    }
    create = args.cmd in {"init", "migrate"}
    store = DBStore(db_path, create=create)
    store.init()
    if args.cmd == "tui":
        return _cmd_tui(store)
    handler = handlers.get(args.cmd)
    if handler is None:
        return 0
    return handler(args, store, db_path)



def _cmd_tui(store) -> int:
    try:
        from ..tui_app import run_tui
    except ImportError:
        print("TUI needs textual. Try: uv sync --extra tui", file=sys.stderr)
        return 2
    return run_tui(store)


def _rewrite_argv(argv: list[str]) -> list[str] | None:
    from .agent import ALIASES, KNOWN_COMMANDS, closest_command

    flags = []
    rest = list(argv)
    while rest and rest[0].startswith("-"):
        flag = rest.pop(0)
        flags.append(flag)
        if flag in {"--db", "--browser-app", "--browser-profile", "--debug-port"} and rest:
            flags.append(rest.pop(0))
    if not rest:
        return argv
    head = rest[0]
    if head in ALIASES:
        return flags + [ALIASES[head], *rest[1:]]
    if head in KNOWN_COMMANDS or head.startswith("-"):
        return argv
    suggestion = closest_command(head)
    print(f"unknown command {head!r}", file=sys.stderr)
    if suggestion:
        extra = " ".join(rest[1:])
        print(f"Did you mean: tweetkb {suggestion}{(' ' + extra) if extra else ''}", file=sys.stderr)
    else:
        print("Try: tweetkb search QUERY --json", file=sys.stderr)
        print("     tweetkb capabilities --json", file=sys.stderr)
    return None


if __name__ == "__main__":
    raise SystemExit(main())