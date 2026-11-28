"""Operational commands: init, migrate, doctor, compact, benchmark, serve, release-audit."""
from __future__ import annotations

import sys
from pathlib import Path

from ..config import load_config
from ..db import Store as DBStore
from ..server import ReviewServer


def register_init(sub) -> None:
    # init
    sub.add_parser("init", help="Initialize a fresh database")



def register_migrate(sub) -> None:
    # migrate
    sub.add_parser("migrate", help="Run database migrations")



def register_doctor(sub) -> None:
    # doctor
    sub.add_parser("doctor", help="Diagnose system health")



def register_benchmark(sub) -> None:
    # benchmark
    bench = sub.add_parser("benchmark", help="Run performance benchmarks")
    bench.add_argument("--stage", default="all", choices=["all", "analyze", "export", "search"])
    bench.add_argument("--eval", type=Path, default=None, help="Check a private search eval JSON; exits 1 on drift")
    bench.add_argument("--write-eval", type=Path, default=None, help="Capture current search results into an eval JSON")
    bench.add_argument("--eval-query", action="append", default=[], help="Query for --write-eval (repeatable)")
    bench.add_argument("--eval-limit", type=int, default=3, help="Number of top status IDs to pin per eval case")



def register_compact(sub) -> None:
    # compact
    compact = sub.add_parser("compact", help="Database maintenance")
    compact.add_argument("--vacuum", action="store_true", help="Run VACUUM after stats")
    compact.add_argument("--dry-run", action="store_true", help="Show stats without vacuuming")
    compact.add_argument("--backup", type=Path, default=None, help="Backup path")



def register_serve(sub) -> None:
    # serve
    serve = sub.add_parser("serve", help="Start the review UI server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)



def register_release_audit(sub) -> None:
    release_audit = sub.add_parser("release-audit", help="Scan tracked files for public-release blockers")
    release_audit.add_argument("--strict-worktree", action="store_true", help="Also fail on ignored local data files")
    release_audit.add_argument("--history", action="store_true", help="Also scan git history for removed private files")



def _cmd_doctor(store, db_path: Path) -> int:
    import platform
    import sys

    print("=== tweetkb doctor ===")
    print(f"Python: {sys.version.split()[0]}")
    print(f"Platform: {platform.system()} {platform.release()}")
    print(f"Database: {db_path}")

    # Check db exists
    if db_path.exists():
        size = db_path.stat().st_size
        print(f"  DB size: {size:,} bytes ({size / 1024 / 1024:.1f} MB)")
    else:
        print("  WARNING: DB does not exist (run `tweetkb init`)")

    # Schema version
    try:
        version = store.schema_version()
        print(f"  Schema version: {version}")
    except Exception as e:
        print(f"  ERROR reading schema: {e}")

    # Bookmark count
    try:
        stats = store.stats()
        print(f"  Bookmarks: {stats['total']}")
        print(f"  Needs review: {stats['needs_review']}")
        print(f"  Categories: {len(stats['categories'])}")
    except Exception as e:
        print(f"  ERROR reading stats: {e}")

    # Page stats
    try:
        page_stats = store.page_stats()
        print(f"  Page size: {page_stats.get('page_size', '?')} bytes")
        print(f"  Page count: {page_stats.get('page_count', '?')}")
        print(f"  Free pages: {page_stats.get('freelist_count', '?')}")
    except Exception as e:
        print(f"  ERROR reading page stats: {e}")

    # Check browser harness
    import shutil

    from ..collector import harness_stale, probe_harness_version

    if shutil.which("browser-harness"):
        version = probe_harness_version("browser-harness")
        detail = ".".join(map(str, version)) if version else "unknown version"
        stale = " (stale; consider upgrading)" if harness_stale(version) else ""
        print(f"  browser-harness: found ({detail}){stale}")
        from ..chrome_debug import default_harness_profile

        print(f"  harness profile: {default_harness_profile()}")
    else:
        print("  WARNING: browser-harness not on PATH (collection unavailable)")

    # Check macOS
    if platform.system() == "Darwin":
        print("  macOS: detected (Apple Events available)")
        try:
            app = load_config().get("browser", {}).get("app", "Google Chrome")
            import subprocess

            result = subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to return name of processes'],
                capture_output=True, text=True, timeout=5
            )
            if app in result.stdout:
                print(f"  {app}: running")
            else:
                print(f"  {app}: not running (open it before collecting)")
        except Exception:
            pass

    return 0


def _cmd_benchmark(args, store) -> int:
    import time

    if args.stage in ("all", "analyze"):
        import sqlite3
        import tempfile

        from ..analyzer import run_analysis

        with tempfile.TemporaryDirectory() as tmpdir:
            bench_path = Path(tmpdir) / "benchmark.sqlite3"
            target = sqlite3.connect(bench_path)
            try:
                store.conn.backup(target)
            finally:
                target.close()
            bench_store = DBStore(bench_path)
            try:
                start = time.perf_counter()
                run_analysis(bench_store, stage="all", changed_only=False)
                elapsed = time.perf_counter() - start
                bookmarks = bench_store.conn.execute(
                    "SELECT count(*) FROM bookmarks WHERE is_deleted = 0"
                ).fetchone()[0]
            finally:
                bench_store.close()
        print(f"analyze: {elapsed:.2f}s for {bookmarks} bookmarks ({bookmarks/elapsed:.0f}/s)")

    if args.stage in ("all", "export"):
        import tempfile

        from ..exporters.obsidian import export_obsidian
        with tempfile.TemporaryDirectory() as tmpdir:
            start = time.perf_counter()
            export_obsidian(store, Path(tmpdir))
            elapsed = time.perf_counter() - start
            bookmarks = store.scalar(
                "SELECT count(*) FROM bookmarks WHERE is_deleted = 0 AND is_active = 1"
            )
            print(f"export (obsidian): {elapsed:.2f}s for {bookmarks} bookmarks ({bookmarks/elapsed:.0f}/s)")

    if args.stage in ("all", "search"):
        from ..search import search_bookmarks_meta
        from ..search_eval import (
            DEFAULT_QUERIES,
            capture_eval,
            check_eval,
            load_eval,
            write_eval,
        )

        queries = list(getattr(args, "eval_query", []) or DEFAULT_QUERIES)
        if getattr(args, "write_eval", None):
            try:
                payload = capture_eval(
                    store, queries, limit=getattr(args, "eval_limit", 3)
                )
                path = write_eval(args.write_eval, payload)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            print(f"wrote search eval: {path} ({len(payload['cases'])} cases)")
        if getattr(args, "eval", None):
            try:
                eval_payload = load_eval(args.eval)
                failures = check_eval(store, eval_payload)
            except ValueError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            if failures:
                for failure in failures:
                    print(f"search eval: {failure}", file=sys.stderr)
                return 1
            print(f"search eval: ok ({len(eval_payload.get('cases', []))} cases)")
        timings: list[float] = []
        totals: list[int] = []
        for query in queries:
            start = time.perf_counter()
            result = search_bookmarks_meta(store, query, limit=50)
            timings.append(time.perf_counter() - start)
            totals.append(result.total)
        ordered = sorted(timings)
        p50 = ordered[len(ordered) // 2]
        p95 = ordered[max(0, int(len(ordered) * 0.95) - 1)]
        print(
            f"search: p50={p50 * 1000:.1f}ms p95={p95 * 1000:.1f}ms "
            f"queries={len(queries)} matches={sum(totals)}"
        )

    return 0


def _cmd_compact(args, store) -> int:
    stats = store.page_stats()
    print("=== Database Compact Report ===")
    print(f"Path:        {stats['database_path']}")
    print(f"File size:  {stats['file_size_bytes']:,} bytes ({stats['file_size_bytes']/1024/1024:.2f} MB)")
    print(f"Page size:  {stats['page_size']} bytes")
    print(f"Pages:      {stats['page_count']}")
    print(f"Free pages: {stats['freelist_count']}")
    print(f"Reclaimable: {stats.get('estimated_reclaimable_bytes', 0):,} bytes")
    print(f"Bookmarks:  {stats['bookmark_count']}")
    print(f"Links:      {stats['link_count']}")
    print(f"Entities:   {stats['entity_count']}")
    print(f"Embeddings: {stats['embedding_count']}")

    if args.backup:
        import shutil
        db_path = Path(store.path)
        shutil.copy2(db_path, args.backup)
        print(f"\nBacked up to {args.backup}")

    if not args.dry_run and stats.get("freelist_count", 0) > 0:
        print("\nRunning VACUUM...")
        store.vacuum()
        new_stats = store.page_stats()
        print(f"New file size: {new_stats['file_size_bytes']:,} bytes")
        print(f"Freed ~{stats['file_size_bytes'] - new_stats['file_size_bytes']:,} bytes")

    return 0


def _cmd_release_audit(args) -> int:
    from ..release_audit import audit_repository, format_violations, scan_history

    root = Path.cwd()
    violations = audit_repository(root, strict_worktree=args.strict_worktree)
    if args.history:
        violations.extend(scan_history(root))
    if violations:
        print(format_violations(violations), file=sys.stderr)
        return 1
    print("release audit passed")
    return 0


def run(args, store, db_path) -> int:
    if args.cmd == "init":
        store.init()
        print(f"initialized {db_path}")
        print(f"schema version: {store.schema_version()}")
        return 0

    if args.cmd == "migrate":
        store.init()
        print(f"schema version: {store.schema_version()}")
        return 0

    store.init()

    if args.cmd == "doctor":
        return _cmd_doctor(store, db_path)

    if args.cmd == "benchmark":
        return _cmd_benchmark(args, store)

    if args.cmd == "compact":
        return _cmd_compact(args, store)

    if args.cmd == "serve":
        store.close()
        ReviewServer(db_path).serve(args.host, args.port)
        return 0
    return 0
