"""Read-only commands: stats, digest, next, related, map, atlas, search, list."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from ..util import open_urls
from ._common import _iso_date


def register_search(sub) -> None:
    search = sub.add_parser("search", help="Search bookmarks (offline FTS)")
    search.add_argument("query", nargs="*", help="Search query. Also accepts from:handle and cat:slug")
    search.add_argument("--from", dest="from_handle", default=None, help="Author handle, without @")
    search.add_argument("--category", default=None, help="Primary category slug")
    search.add_argument("--domain", default=None, help="Outbound link domain, e.g. github.com")
    search.add_argument("--sort", default="rank", choices=["rank", "saved", "posted"], help="rank, saved (bookmark time), or posted (tweet time)")
    search.add_argument("--saved-after", type=_iso_date, default=None, help="Only bookmarks captured on/after ISO date")
    search.add_argument("--posted-after", type=_iso_date, default=None, help="Only tweets posted on/after ISO date")
    search.add_argument("--any", dest="match_any", action="store_true", help="Match any query token instead of all")
    search.add_argument("--facets", action="store_true", help="Include category, domain, and author counts for the full match set")
    search.add_argument("--json", action="store_true", dest="as_json", help="Write {\"count\":N,\"returned\":M,\"hits\":[...]} to stdout")
    search.add_argument("--open", nargs="?", const=1, type=int, dest="open_count", help="Open the top N tweet URLs")
    search.add_argument("--limit", type=int, default=50)
    search.add_argument("--include-inactive", action="store_true", help="Include inactive rows no longer present in the current bookmark scan")



def register_listing(sub) -> None:
    listing = sub.add_parser("list", help="List bookmarks as rows (table, CSV, or Markdown)")
    listing.add_argument("query", nargs="*", help="Optional search query; accepts from:handle and cat:slug")
    listing.add_argument("--from", dest="from_handle", default=None, help="Author handle, without @")
    listing.add_argument("--category", default=None, help="Primary category slug")
    listing.add_argument("--domain", default=None, help="Outbound link domain, e.g. github.com")
    listing.add_argument("--sort", default="posted", choices=["posted", "saved", "rank"], help="posted, saved, or rank")
    listing.add_argument("--saved-after", type=_iso_date, default=None, help="Only bookmarks captured on/after ISO date")
    listing.add_argument("--posted-after", type=_iso_date, default=None, help="Only tweets posted on/after ISO date")
    listing.add_argument("--has-link", action="store_true", help="Only rows with an outbound link")
    listing.add_argument("--exclude-review", action="store_true", help="Skip bookmarks marked needs_review")
    listing.add_argument("--min-confidence", type=float, default=0.0, help="Minimum primary classification confidence")
    listing.add_argument("--any", dest="match_any", action="store_true", help="Match any query token instead of all")
    listing.add_argument("--limit", type=int, default=50, help="Row limit; 0 means all")
    listing.add_argument("--all", dest="all_rows", action="store_true", help="Ignore --limit")
    listing.add_argument("--format", default="table", choices=["table", "csv", "md"])
    listing.add_argument("--out", "-o", type=Path, default=None, help="Output file (csv/md) or directory (--group-by)")
    listing.add_argument("--no-tweet-body", action="store_true", help="Omit tweet_body from the output")
    listing.add_argument("--links", default="both", choices=["both", "tweet", "outbound"], help="Which URL columns to emit")
    listing.add_argument("--link-kind", default="", help="Comma-separated link kinds: github,paper,model,video,website")
    listing.add_argument("--title", action="store_true", help="Add a short title from the tweet's first line")
    listing.add_argument("--provenance", action="store_true", help="Add membership and last_seen_at fields or annotations")
    listing.add_argument("--explode-links", action="store_true", help="One row per outbound link")
    listing.add_argument("--unique-links", action="store_true", help="One row per unique outbound URL")
    listing.add_argument("--group-by", default=None, choices=["category", "domain"], help="Write one file per group")
    listing.add_argument("--open", nargs="?", const=1, type=int, dest="open_count", help="Open the top N URLs")
    listing.add_argument("--json", action="store_true", dest="as_json", help="Write rows as JSON to stdout")
    listing.add_argument("--bom", action="store_true", help="Write CSV with a UTF-8 BOM for Excel")
    listing.add_argument("--include-inactive", action="store_true", help="Include inactive rows no longer present in the current bookmark scan")



def register_next(sub) -> None:
    nxt = sub.add_parser("next", help="One-shot triage: counts, categories, next commands")
    nxt.add_argument("--json", action="store_true", dest="as_json")



def register_stats(sub) -> None:
    # stats
    sub.add_parser("stats", help="Show database statistics")



def register_digest(sub) -> None:
    digest = sub.add_parser("digest", help="Aggregate categories, domains, and authors")
    digest.add_argument("--json", action="store_true", dest="as_json")
    digest.add_argument("--saved-after", type=_iso_date, default=None, help="Only bookmarks captured on/after ISO date")
    digest.add_argument("--limit", type=int, default=20)
    digest.add_argument("--include-inactive", action="store_true", help="Include inactive rows no longer present in the current bookmark scan")



def register_related(sub) -> None:
    related = sub.add_parser("related", help="Bookmarks connected by url, domain, or author")
    related.add_argument("status_id", help="Status ID of the center tweet")
    related.add_argument("--kinds", default="url,domain,author", help="url, domain, author, cat")
    related.add_argument("--json", action="store_true", dest="as_json")
    related.add_argument("--limit", type=int, default=20)



def register_map(sub) -> None:
    mapped = sub.add_parser("map", help="ASCII geography for one author")
    mapped.add_argument("--from", dest="from_handle", required=True, help="Author handle, without @")
    mapped.add_argument("--json", action="store_true", dest="as_json")
    mapped.add_argument("--limit", type=int, default=20)



def register_atlas(sub) -> None:
    atlas = sub.add_parser("atlas", help="Write a static local map of categories/domains/authors")
    atlas.add_argument("--out", "-o", type=Path, default=Path("exports/atlas.html"))
    atlas.add_argument("--open", action="store_true", dest="open_atlas")



def _cmd_related(args, store) -> int:
    from ..relations import format_related, parse_kinds, related_bookmarks

    try:
        kinds = parse_kinds(getattr(args, "kinds", None))
        hits = related_bookmarks(
            store,
            args.status_id,
            kinds=kinds,
            limit=getattr(args, "limit", 20) or 20,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    center_rows = store.select(
        """
        SELECT b.status_id, b.author_handle,
               IFNULL((SELECT c.category_slug FROM classifications c WHERE c.bookmark_id = b.id AND c.is_primary = 1 LIMIT 1), '') AS category
        FROM bookmarks b WHERE b.status_id = ?
        """,
        (args.status_id,),
    )
    center = center_rows[0] if center_rows else None
    if getattr(args, "as_json", False):
        print(
            json.dumps(
                {
                    "center": args.status_id,
                    "author_handle": (center["author_handle"] if center else "") or "",
                    "category": (center["category"] if center else "") or "",
                    "edges": [
                        {
                            "to": hit.status_id,
                            "kind": hit.kind,
                            "via": hit.via,
                            "author_handle": hit.author_handle,
                            "status_url": hit.status_url,
                            "tweet_text": hit.tweet_text,
                            "category": hit.category,
                        }
                        for hit in hits
                    ],
                }
            )
        )
        return 0
    print(format_related(dict(center) if center else {"status_id": args.status_id}, hits))
    return 0


def _cmd_map(args, store) -> int:
    from ..relations import author_map, format_author_map

    try:
        payload = author_map(store, getattr(args, "from_handle", "") or "", limit=getattr(args, "limit", 20) or 20)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if getattr(args, "as_json", False):
        print(json.dumps(payload, indent=2))
        return 0
    print(format_author_map(payload))
    return 0


def _cmd_atlas(args, store) -> int:
    from ..relations import write_atlas

    out = Path(getattr(args, "out", None) or "exports/atlas.html")
    path = write_atlas(store, out, limit=getattr(args, "limit", 20) or 20)
    print(str(path))
    if getattr(args, "open_atlas", False):
        return open_urls([str(path.resolve())])
    return 0


def _cmd_list(args, store) -> int:
    from ..list_export import (
        LINK_KINDS,
        build_rows,
        record_fieldnames,
        render_table,
        to_records,
        write_csv,
        write_grouped,
        write_markdown,
    )

    query = " ".join(args.query) if isinstance(args.query, list) else (args.query or "")
    limit = None if getattr(args, "all_rows", False) or getattr(args, "limit", 50) == 0 else args.limit
    fmt = args.format
    out = args.out
    if out is not None and fmt == "table":
        suffix = out.suffix.lower()
        if suffix == ".csv":
            fmt = "csv"
        elif suffix in {".md", ".markdown"}:
            fmt = "md"
    if getattr(args, "as_json", False) and out is not None:
        print("choose --json or --out, not both", file=sys.stderr)
        return 2
    if args.group_by:
        if fmt == "table":
            print("--group-by needs --format csv|md and --out DIR", file=sys.stderr)
            return 2
        if out is None:
            print("--group-by needs --out DIR", file=sys.stderr)
            return 2
    elif fmt in {"csv", "md"} and out is None:
        print(f"--format {fmt} needs --out PATH", file=sys.stderr)
        return 2
    elif out is not None and fmt == "table":
        print("--out needs --format csv|md (or a .csv/.md suffix)", file=sys.stderr)
        return 2

    kinds = {part.strip().lower() for part in (args.link_kind or "").split(",") if part.strip()}
    unknown = sorted(kinds - set(LINK_KINDS))
    if unknown:
        print(f"unknown link kind(s): {', '.join(unknown)}; choose {', '.join(LINK_KINDS)}", file=sys.stderr)
        return 2

    try:
        rows = build_rows(
            store,
            query=query,
            limit=limit,
            category=getattr(args, "category", None),
            domain=getattr(args, "domain", None),
            from_handle=getattr(args, "from_handle", None),
            sort=getattr(args, "sort", "posted") or "posted",
            saved_after=getattr(args, "saved_after", None),
            posted_after=getattr(args, "posted_after", None),
            has_link=bool(getattr(args, "has_link", False)),
            exclude_review=bool(getattr(args, "exclude_review", False)),
            min_confidence=float(getattr(args, "min_confidence", 0.0) or 0.0),
            match_any=bool(getattr(args, "match_any", False)),
            link_kinds=kinds or None,
            include_inactive=bool(getattr(args, "include_inactive", False)),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    include_body = not bool(getattr(args, "no_tweet_body", False))
    records = to_records(
        rows,
        links_mode=args.links,
        include_body=include_body,
        include_title=bool(getattr(args, "title", False)),
        explode=bool(getattr(args, "explode_links", False)),
        unique=bool(getattr(args, "unique_links", False)),
        include_provenance=bool(getattr(args, "provenance", False)),
    )

    if getattr(args, "as_json", False):
        print(json.dumps({"count": len(records), "rows": records}, indent=2))
        return 0

    if args.group_by:
        assert out is not None
        counts = write_grouped(
            rows,
            out,
            group_by=args.group_by,
            fmt=fmt,
            links_mode=args.links,
            include_body=include_body,
            include_title=bool(getattr(args, "title", False)),
            explode=bool(getattr(args, "explode_links", False)),
            unique=bool(getattr(args, "unique_links", False)),
            bom=bool(getattr(args, "bom", False)),
            include_provenance=bool(getattr(args, "provenance", False)),
        )
        print(f"rows={len(rows)} groups={len(counts)} out={out}")
        for key, count in counts.items():
            print(f"  {key}: {count}")
        return 0

    if fmt == "csv":
        assert out is not None
        fields = record_fieldnames(
            links_mode=args.links,
            include_body=include_body,
            include_title=bool(getattr(args, "title", False)),
            include_provenance=bool(getattr(args, "provenance", False)),
        )
        write_csv(records, out, fields, bom=bool(getattr(args, "bom", False)))
        print(f"rows={len(records)} out={out}")
    elif fmt == "md":
        assert out is not None
        write_markdown(records, out, links_mode=args.links, include_body=include_body)
        print(f"rows={len(records)} out={out}")
    else:
        if records:
            print(render_table(records, links_mode=args.links))
        else:
            print("no rows", file=sys.stderr)

    if getattr(args, "open_count", None):
        if args.links == "outbound":
            urls: list[str] = []
            for rec in records:
                urls.extend(
                    part.strip()
                    for part in str(rec.get("outbound_url") or "").split(" | ")
                    if part.strip()
                )
        else:
            urls = [row.tweet_url for row in rows if row.tweet_url]
        deduped = list(dict.fromkeys(urls))[: int(args.open_count)]
        return open_urls(deduped)
    return 0


def _cmd_search(args, store) -> int:
    from ..normalize import display_tweet_text
    from ..search import search_bookmarks_meta

    query = " ".join(args.query) if isinstance(args.query, list) else (args.query or "")
    try:
        result = search_bookmarks_meta(
            store,
            query,
            limit=getattr(args, "limit", 50),
            from_handle=getattr(args, "from_handle", None),
            category=getattr(args, "category", None),
            domain=getattr(args, "domain", None),
            sort=getattr(args, "sort", "rank") or "rank",
            saved_after=getattr(args, "saved_after", None),
            posted_after=getattr(args, "posted_after", None),
            match_any=bool(getattr(args, "match_any", False)),
            active_only=not bool(getattr(args, "include_inactive", False)),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    hits = result.hits
    as_json = bool(getattr(args, "as_json", False))
    if as_json:
        payload: dict[str, object] = {
            "count": result.total,
            "returned": len(hits),
            "active_only": result.active_only,
            "query": result.query,
            "hits": [
                {
                    "status_id": hit.status_id,
                    "status_url": hit.status_url,
                    "author_handle": hit.author_handle,
                    "author_name": hit.author_name,
                    "confidence": hit.confidence,
                    "needs_review": hit.needs_review,
                    "tweet_text": hit.tweet_text,
                    "snippet": hit.snippet,
                    "snippet_field": hit.snippet_field,
                    "matched_fields": list(hit.matched_fields),
                    "rank": hit.rank,
                    "category": hit.category,
                    "outbound_links": list(hit.outbound_links),
                    "captured_at": hit.captured_at,
                    "created_at": hit.created_at,
                    "is_active": hit.is_active,
                    "last_seen_at": hit.last_seen_at,
                }
                for hit in hits
            ],
        }
        if getattr(args, "facets", False):
            payload["facets"] = result.facets.as_dict()
        print(json.dumps(payload))
    elif not hits:
        print(f"no matches (0 of {result.total})", file=sys.stderr)
    else:
        print(f"{len(hits)} of {result.total} hits", file=sys.stderr)
        for hit in hits:
            handle = f"@{hit.author_handle}" if hit.author_handle else "-"
            category = hit.category or "-"
            match = f"  match={'+'.join(hit.matched_fields)}" if hit.matched_fields else ""
            print(f"{hit.status_id}  {handle}  {category}{match}")
            text = display_tweet_text(hit.snippet or hit.tweet_text or "")
            print(text[:240])
            if hit.snippet_field and hit.snippet_field != "tweet" and hit.tweet_text:
                tweet = display_tweet_text(hit.tweet_text)
                if tweet and tweet != text:
                    print(f"tweet: {tweet[:240]}")
            if hit.status_url:
                print(hit.status_url)
            for url in hit.outbound_links:
                print(url)
            print()
    if getattr(args, "facets", False) and not as_json and hits:
        for label, values in (
            ("category", result.facets.categories),
            ("domain", result.facets.domains),
            ("author", result.facets.authors),
        ):
            if values:
                print(f"{label}: " + "  ".join(f"{name}={count}" for name, count in values[:10]), file=sys.stderr)
    open_count = getattr(args, "open_count", None)
    if open_count:
        return open_urls([hit.status_url for hit in hits if hit.status_url][: int(open_count)])
    return 0


def run(args, store, db_path) -> int:
    if args.cmd == "stats":
        print(json.dumps(store.stats(), indent=2))
        return 0

    if args.cmd == "digest":
        from ..digest import build_digest, format_digest

        payload = build_digest(
            store,
            saved_after=getattr(args, "saved_after", None),
            limit=getattr(args, "limit", 20) or 20,
            active_only=not bool(getattr(args, "include_inactive", False)),
        )
        if getattr(args, "as_json", False):
            print(json.dumps(payload, indent=2))
        else:
            print(format_digest(payload))
        return 0

    if args.cmd == "related":
        return _cmd_related(args, store)

    if args.cmd == "map":
        return _cmd_map(args, store)

    if args.cmd == "atlas":
        return _cmd_atlas(args, store)

    if args.cmd in {"search", "find"}:
        return _cmd_search(args, store)

    if args.cmd == "next":
        from ..agent import next_payload

        payload = next_payload(store.stats())
        print(json.dumps(payload, indent=2))
        return 0

    if args.cmd == "list":
        return _cmd_list(args, store)
    return 0
