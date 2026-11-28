"""Collection commands: collect, enrich, login, chrome-debug."""
from __future__ import annotations

import argparse
import sys

from ..config import load_config
from ._common import _make_collector, _print_analysis_result, _print_progress, _run_analysis


def register_collect(sub) -> None:
    # collect
    collect = sub.add_parser("collect")
    collect.add_argument("--limit", type=int, default=100)
    collect.add_argument("--batch-size", type=int, default=20)
    collect.add_argument("--wait", type=float, default=1.5)
    collect.add_argument("--existing-tab", action="store_true")
    collect.add_argument("--normal-chrome", action="store_true")
    collect.add_argument(
        "--allow-chrome-restart",
        action="store_true",
        help="With --normal-chrome, allow TweetKB to close and reopen Chrome to enable remote debugging. Off by default.",
    )
    collect.add_argument("--apple-events", action="store_true")
    collect.add_argument(
        "--headless",
        action="store_true",
        help="Collect in a background Chrome using a copy of the logged-in profile. Does not restart your daily Chrome.",
    )
    collect.add_argument("--all", action="store_true", help="Collect all bookmarks")
    collect.add_argument(
        "--stop-at-existing",
        action="store_true",
        default=True,
        help="When collecting --all, stop after reaching already-saved bookmark history.",
    )
    collect.add_argument(
        "--no-stop-at-existing",
        dest="stop_at_existing",
        action="store_false",
        help="When collecting --all, rescan the whole bookmark timeline.",
    )
    collect.add_argument(
        "--stop-after-known",
        type=int,
        default=8,
        help="Stop after this many already-saved tweets in a row at the older end of the timeline. Ignores re-bookmarked tweets at the top.",
    )
    collect.add_argument(
        "--reconcile",
        action="store_true",
        help="After a completed --all --no-stop-at-existing scan, mark live rows not seen in that scan inactive.",
    )
    collect.add_argument(
        "--analyze",
        dest="analyze",
        action="store_true",
        default=True,
        help="Run analysis on new rows after collecting (default on).",
    )
    collect.add_argument(
        "--no-analyze",
        dest="analyze",
        action="store_false",
        help="Collect only; skip the analysis pass.",
    )



def register_enrich(sub) -> None:
    # enrich
    enrich = sub.add_parser("enrich", help="Open saved X bookmarks and capture full tweet/article content")
    enrich.add_argument("--apple-events", action="store_true", help="Use logged-in Chrome through Apple Events")
    enrich.add_argument("--category", default=None, help="Only enrich a primary category, e.g. business")
    enrich.add_argument("--since", default=None, help="Only enrich bookmarks captured on/after YYYY-MM-DD")
    enrich.add_argument("--limit", type=int, default=25)
    enrich.add_argument("--wait", type=float, default=2.0)
    enrich.add_argument("--all", action="store_true", help="Re-enrich rows that already have captured content")
    enrich.add_argument("--include-links", action="store_true", help="Also open and capture outbound linked pages")
    enrich.add_argument("--max-links", type=int, default=3, help="Max outbound links to read per bookmark")
    enrich.add_argument("--include-media", action="store_true", help="Analyze images attached to the bookmarked post")
    enrich.add_argument("--max-media", type=int, default=4, help="Max images to analyze per bookmark")
    enrich.add_argument("--vision-provider", default="openai", choices=["openai", "ollama", "metadata"])
    enrich.add_argument("--vision-model", default=None, help="Vision model override")
    enrich.add_argument("--vision-detail", default="auto", choices=["low", "auto", "high"])
    enrich.add_argument(
        "--include-conversation",
        default="auto",
        choices=["auto", "always", "never"],
        help="Capture visible thread/reply context. auto captures it for question bookmarks.",
    )
    enrich.add_argument("--max-conversation-items", type=int, default=12, help="Max thread/reply items to store")



def register_login(sub) -> None:
    # login
    login = sub.add_parser("login")
    login.add_argument("--normal-chrome", action="store_true")



def register_chrome_debug(sub) -> None:
    # chrome-debug
    sub.add_parser("chrome-debug", help="Restart Chrome with remote debugging")



def run(args, store, db_path) -> int:
    if args.cmd == "chrome-debug":
        collector = _make_collector(store, args)
        collector.start_normal_chrome_debug()
        print("Chrome restarted with remote debugging.")
        return 0

    if args.cmd == "login":
        collector = _make_collector(store, args)
        collector.open_login(normal_chrome=args.normal_chrome)
        return 0

    if args.cmd == "collect":
        if getattr(args, "reconcile", False) and not (args.all and not args.stop_at_existing):
            print("--reconcile requires --all --no-stop-at-existing so every live row is checked.", file=sys.stderr)
            return 2
        if getattr(args, "allow_chrome_restart", False) and not args.normal_chrome:
            print("--allow-chrome-restart only applies with --normal-chrome.", file=sys.stderr)
            return 2
        if not args.normal_chrome and not args.apple_events and not args.headless and sys.platform == "darwin":
            args.apple_events = True
        collector = _make_collector(store, args)
        if not args.apple_events and not args.headless:
            collector.ensure_available()
        collect_limit = None if args.all else args.limit
        if args.headless:
            mode = "headless"
        elif args.apple_events:
            mode = "apple-events"
        elif args.normal_chrome:
            mode = "normal-chrome"
        else:
            mode = "browser-harness"
        print(
            f"collect: limit={'all' if collect_limit is None else collect_limit} "
            f"batch_size={args.batch_size} wait={args.wait} mode={mode}",
            flush=True,
        )
        if mode == "browser-harness":
            print("browser-harness: using local managed Chrome; no AI model or cloud API is used.", flush=True)
        if mode == "apple-events":
            print("apple-events: using your already-running Chrome. No remote debugging, no Chrome restart.", flush=True)
        if mode == "normal-chrome":
            if getattr(args, "allow_chrome_restart", False):
                print(
                    "normal-chrome: --allow-chrome-restart is set; Chrome may be closed and reopened with remote debugging.",
                    flush=True,
                )
            else:
                print(
                    "normal-chrome: using your already-running Chrome. It will not be restarted; Apple Events are used if CDP is unavailable.",
                    flush=True,
                )
        if mode == "headless":
            print("headless: isolated Chrome copy of your profile. Your daily Chrome is left alone.", flush=True)
        if args.all:
            print(
                "collect: --all runs an in-page scroller and polls every few seconds "
                "(not one Apple Event per tweet). Stops if X shows a rate-limit wall.",
                file=sys.stderr,
                flush=True,
            )
        if args.all and args.stop_at_existing:
            print(
                "collect: will stop once already-saved bookmark history is reached "
                "(use --no-stop-at-existing to rescan everything).",
                flush=True,
            )
        result = collector.collect(
            collect_limit,
            args.batch_size,
            args.wait,
            existing_tab=args.existing_tab,
            normal_chrome=args.normal_chrome,
            apple_events=args.apple_events,
            headless=args.headless,
            all_bookmarks=args.all,
            stop_at_existing=args.stop_at_existing,
            known_streak=getattr(args, "stop_after_known", 8),
            reconcile=bool(getattr(args, "reconcile", False)),
        )
        if result.login_required:
            print("X login required. Run `uv run tweetkb login`, finish login, then rerun collect.")
            return 2
        if result.needs_bookmarks_tab:
            if result.message:
                print(result.message, file=sys.stderr)
            elif result.debug_targets_empty:
                print("Normal Chrome is open, but Browser-Harness/CDP sees zero tabs. "
                      "Restart normal Chrome with remote debugging enabled:\n"
                      "uv run tweetkb chrome-debug\n"
                      "Then open https://x.com/i/history and rerun:\n"
                      "uv run tweetkb collect --normal-chrome --existing-tab")
            else:
                suffix = " --normal-chrome" if args.normal_chrome else ""
                print(f"Open https://x.com/i/history in Chrome, then rerun with `uv run tweetkb collect{suffix} --existing-tab`.")
            return 3
        print(f"saved={result.saved} changed={result.changed} unchanged={result.unchanged} "
              f"seen={result.seen} batches={result.batches}")
        if result.rate_limited:
            print("rate_limited=yes (local rows kept; current bookmark state was not reconciled)", file=sys.stderr)
        if getattr(args, "reconcile", False):
            if result.reconciled:
                print(
                    f"reconciled=yes inactive={result.inactive} scan_complete=yes "
                    f"at_bottom={'yes' if result.at_bottom else 'no'} stop={result.stop_reason or 'unknown'}"
                )
            else:
                print(
                    f"reconciled=no (full scan did not finish; active state unchanged) "
                    f"at_bottom={'yes' if result.at_bottom else 'no'} stop={result.stop_reason or 'unknown'}",
                    file=sys.stderr,
                )
        if getattr(args, "analyze", True) and (result.saved or result.changed):
            _print_analysis_result(
                _run_analysis(
                    argparse.Namespace(
                        stage="all",
                        provider="local-hash",
                        changed_only=True,
                        include_category="",
                        exclude_category="",
                        needs_review=None,
                        review_state=None,
                        limit=None,
                    ),
                    store,
                )
            )
        return 0

    if args.cmd == "enrich":
        if not args.apple_events:
            print("Use `uv run tweetkb enrich --apple-events` so the app can read your logged-in Chrome session.")
            return 2
        from ..enricher import enrich_with_apple_events

        bookmarks = store.list_bookmarks_for_enrichment(
            category=args.category,
            since=args.since,
            limit=args.limit,
            missing_only=not args.all,
            missing_source_type="image-analysis" if args.include_media else None,
        )
        target = "image-analysis" if args.include_media else "text/article"
        mode = "missing" if not args.all else "all matching"
        print(
            f"enrich: selecting {len(bookmarks)} {mode} {target} bookmarks "
            f"newest collected/bookmark-page order first",
            flush=True,
        )
        for row in bookmarks[:5]:
            text = " ".join((row["tweet_text"] or "").split())[:90]
            print(f"enrich: queued {row['status_id']} {row['status_url']} {text}", flush=True)
        if len(bookmarks) > 5:
            print(f"enrich: ... {len(bookmarks) - 5} more queued", flush=True)
        result = enrich_with_apple_events(
            store,
            bookmarks,
            browser_app=args.browser_app or load_config().get("browser", {}).get("app", "Google Chrome"),
            wait_seconds=args.wait,
            include_links=args.include_links,
            max_links=args.max_links,
            include_media=args.include_media,
            max_media=args.max_media,
            vision_provider=args.vision_provider,
            vision_model=args.vision_model,
            vision_detail=args.vision_detail,
            include_conversation=args.include_conversation,
            max_conversation_items=args.max_conversation_items,
            progress=_print_progress,
        )
        print(
            f"selected={len(bookmarks)} enriched={result.enriched} conversations={result.conversations} "
            f"media_analyzed={result.media_analyzed} skipped={result.skipped} failed={result.failed}"
        )
        return 0
    return 0
