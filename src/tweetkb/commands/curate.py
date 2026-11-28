"""Curation commands: review, unbookmark, repair-links."""
from __future__ import annotations

import json
import sys

from ..config import load_config
from ..review import ReviewState


def register_review(sub) -> None:
    # review
    review = sub.add_parser("review", help="Review bookmark actions")
    review_sub = review.add_subparsers(dest="review_cmd", required=True)
    review_list = review_sub.add_parser("list", help="List bookmarks needing review")
    review_list.add_argument("--category", default=None)
    review_list.add_argument("--state", default=None)
    review_list.add_argument("--limit", type=int, default=50)
    review_approve = review_sub.add_parser("approve", help="Approve a bookmark")
    review_approve.add_argument("status_id", help="Tweet status ID")
    review_exclude = review_sub.add_parser("exclude", help="Exclude a bookmark from export")
    review_exclude.add_argument("status_id")
    review_tag = review_sub.add_parser("tag", help="Add a tag to a bookmark")
    review_tag.add_argument("status_id")
    review_tag.add_argument("tag")
    review_junk = review_sub.add_parser("junk", help="List likely junk bookmarks or captures")
    review_junk.add_argument("--limit", type=int, default=50)
    review_open_junk = review_sub.add_parser("open-junk", help="Open likely junk bookmarks in Chrome for manual unbookmarking")
    review_open_junk.add_argument("--limit", type=int, default=10)



def register_repair_links(sub) -> None:
    sub.add_parser("repair-links", help="Rebuild outbound URLs from stored tweet text (no browser)")



def register_unbookmark(sub) -> None:
    unbookmark = sub.add_parser("unbookmark", help="Remove selected tweets from X bookmarks; keep local copies")
    unbookmark.add_argument("--search", default="", help="List matching bookmarks to select")
    unbookmark.add_argument("--ids", nargs="+", default=[], help="Status IDs to unbookmark on X")
    unbookmark.add_argument("--yes", action="store_true", help="Required to actually click unbookmark on X")
    unbookmark.add_argument("--json", action="store_true", dest="as_json")
    unbookmark.add_argument("--limit", type=int, default=50)



def _cmd_review(args, store) -> int:
    if args.review_cmd == "list":
        bookmarks = store.list_bookmarks(
            needs_review=True,
            category=args.category,
            review_state=args.state,
            limit=args.limit,
        )
        print(f"=== Review Queue ({len(bookmarks)} bookmarks) ===")
        for row in bookmarks:
            text = (row["summary"] or row["tweet_text"] or "")[:80]
            print(f"  [{row['id']}] {row['status_id']} | {row['author_handle']} | {row['category'] if 'category' in row else '?'} | {text}")
        return 0

    if args.review_cmd == "approve":
        row = store.get_bookmark_by_status(args.status_id)
        if not row:
            print(f"Not found: {args.status_id}")
            return 1
        store.review_bookmark(int(row["id"]), ReviewState.APPROVED, exportable=True)
        print(f"approved {args.status_id}")
        return 0

    if args.review_cmd == "exclude":
        row = store.get_bookmark_by_status(args.status_id)
        if not row:
            print(f"Not found: {args.status_id}")
            return 1
        store.review_bookmark(int(row["id"]), ReviewState.EXCLUDED, exportable=False)
        print(f"excluded {args.status_id}")
        return 0

    if args.review_cmd == "tag":
        row = store.get_bookmark_by_status(args.status_id)
        if not row:
            print(f"Not found: {args.status_id}")
            return 1
        store.add_tags(int(row["id"]), [args.tag])
        print(f"tagged {args.status_id} with #{args.tag}")
        return 0

    if args.review_cmd in ("junk", "open-junk"):
        from ..junk import list_junk_candidates, open_bookmarks

        candidates = list_junk_candidates(store, limit=args.limit)
        print(f"=== Likely Junk ({len(candidates)} bookmarks) ===")
        for item in candidates:
            print(f"[{item.id}] {item.status_id} @{item.author_handle} | {item.reason} | {item.sample}")
            print(f"    {item.status_url}")
        if args.review_cmd == "open-junk":
            opened = open_bookmarks(
                [item.status_url for item in candidates],
                browser_app=getattr(args, "browser_app", None) or load_config().get("browser", {}).get("app", "Google Chrome"),
            )
            print(f"opened={opened}")
        return 0

    return 0


def _cmd_unbookmark(args, store) -> int:
    from ..unbookmark import list_unbookmark_candidates, mark_unbookmarked, unbookmark_on_x

    query = (getattr(args, "search", "") or "").strip()
    ids = list(getattr(args, "ids", None) or [])
    if query:
        candidates = list_unbookmark_candidates(store, query, limit=getattr(args, "limit", 50) or 50)
        if getattr(args, "as_json", False):
            print(
                json.dumps(
                    {
                        "candidates": [
                            {
                                "status_id": item.status_id,
                                "status_url": item.status_url,
                                "author_handle": item.author_handle,
                                "snippet": item.snippet,
                            }
                            for item in candidates
                        ]
                    }
                )
            )
        else:
            for item in candidates:
                handle = f"@{item.author_handle}" if item.author_handle else "-"
                print(f"{item.status_id}  {handle}")
                print(item.snippet)
                if item.status_url:
                    print(item.status_url)
                print()
            if candidates:
                joined = " ".join(item.status_id for item in candidates)
                print(f"unbookmark with: tweetkb unbookmark --ids {joined} --yes", file=sys.stderr)
        return 0
    if not ids:
        print("search or --ids is required\nTry: tweetkb unbookmark --search rust", file=sys.stderr)
        return 2
    if not getattr(args, "yes", False):
        joined = " ".join(ids)
        print("Refusing to remove X bookmarks without --yes.", file=sys.stderr)
        print(f"Did you mean: tweetkb unbookmark --ids {joined} --yes", file=sys.stderr)
        print("Local copies stay in TweetKB.", file=sys.stderr)
        return 2
    for status_id in ids:
        result = unbookmark_on_x(status_id, browser_app=getattr(args, "browser_app", None) or "Google Chrome")
        if not result.get("ok"):
            print(f"could not unbookmark {status_id}: {result.get('reason', 'unknown')}", file=sys.stderr)
            print("Local row was not marked. Open https://x.com/i/history and retry.", file=sys.stderr)
            return 1
        mark_unbookmarked(store, status_id)
        print(f"unbookmarked {status_id}")
    return 0


def run(args, store, db_path) -> int:
    if args.cmd == "unbookmark":
        return _cmd_unbookmark(args, store)

    if args.cmd == "repair-links":
        from ..normalize import repair_links_from_text

        result = repair_links_from_text(store)
        print(f"bookmarks={result['bookmarks']} urls={result['urls']}")
        return 0

    if args.cmd == "review":
        return _cmd_review(args, store)
    return 0
