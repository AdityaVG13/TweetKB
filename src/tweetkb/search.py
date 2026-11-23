from __future__ import annotations

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

TOKEN_RE = re.compile(r"#?[A-Za-z0-9_+\-./]+(?:#[A-Za-z0-9_+\-./]*)*")


def query_tokens(text: str) -> list[str]:
    """Split query text for LIKE matching, keeping an internal/trailing '#'.

    A leading '#' is a hashtag marker, so '#rust' searches for 'rust'. A '#'
    after a word character is part of the term: 'C#' must not collapse to 'C'.
    """
    return [token.lstrip("#") for token in TOKEN_RE.findall(text)]
FROM_RE = re.compile(r"(?i)\bfrom:@?([A-Za-z0-9_]{1,32})")
CAT_RE = re.compile(r"(?i)\b(?:cat|category):([A-Za-z0-9_-]+)")
LINK_RE = re.compile(r"(?i)\blink:([^\s]+)")
SAVED_RE = re.compile(r"(?i)\bsaved:(\d+)([dw])\b")
NOISE_LINK_HOSTS = {
    "x.com",
    "www.x.com",
    "twitter.com",
    "www.twitter.com",
    "t.co",
    "pic.twitter.com",
    "mobile.twitter.com",
    "help.x.com",
}


@dataclass(frozen=True)
class SearchHit:
    bookmark_id: int
    status_id: str
    status_url: str
    author_handle: str
    tweet_text: str
    snippet: str
    rank: float
    category: str = ""
    outbound_links: tuple[str, ...] = ()
    captured_at: str = ""
    created_at: str = ""
    author_name: str = ""
    summary: str = ""
    confidence: float = 0.0
    needs_review: bool = False
    review_state: str = ""
    snippet_field: str = ""
    matched_fields: tuple[str, ...] = ()
    is_active: bool = True
    last_seen_at: str = ""


@dataclass(frozen=True)
class SearchFacets:
    """Counts over the complete matching set, not just the returned page."""

    categories: tuple[tuple[str, int], ...] = ()
    domains: tuple[tuple[str, int], ...] = ()
    authors: tuple[tuple[str, int], ...] = ()

    def as_dict(self) -> dict[str, list[dict[str, object]]]:
        return {
            "categories": [{"name": name, "count": count} for name, count in self.categories],
            "domains": [{"name": name, "count": count} for name, count in self.domains],
            "authors": [{"name": name, "count": count} for name, count in self.authors],
        }


@dataclass(frozen=True)
class SearchResult:
    """Search hits plus the metadata needed to explain and triage the set."""

    query: str
    total: int
    hits: list[SearchHit]
    facets: SearchFacets
    active_only: bool


@dataclass
class ParsedQuery:
    text: str
    tokens: list[str] = field(default_factory=list)
    from_handles: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    saved_days: int | None = None

    def is_empty(self) -> bool:
        return (
            not self.tokens
            and not self.from_handles
            and not self.categories
            and not self.domains
            and self.saved_days is None
        )


def parse_query(query: str) -> ParsedQuery:
    raw = query or ""
    from_handles = [m.group(1).lstrip("@") for m in FROM_RE.finditer(raw)]
    categories = [m.group(1).lower() for m in CAT_RE.finditer(raw)]
    domains = [m.group(1).lower() for m in LINK_RE.finditer(raw)]
    saved_days = None
    saved_match = SAVED_RE.search(raw)
    if saved_match:
        amount = int(saved_match.group(1))
        saved_days = amount if saved_match.group(2).lower() == "d" else amount * 7
    stripped = FROM_RE.sub(" ", raw)
    stripped = CAT_RE.sub(" ", stripped)
    stripped = LINK_RE.sub(" ", stripped)
    stripped = SAVED_RE.sub(" ", stripped)
    tokens = query_tokens(stripped)
    return ParsedQuery(
        text=" ".join(tokens),
        tokens=tokens,
        from_handles=from_handles,
        categories=categories,
        domains=domains,
        saved_days=saved_days,
    )


def fts_query(tokens: list[str], match_any: bool = False) -> str:
    if not tokens:
        raise ValueError("search query is required")
    joiner = " OR " if match_any else " AND "
    return joiner.join(f'"{token}"' for token in tokens)


def search_bookmarks_meta(
    store,
    query: str,
    limit: int | None = 50,
    *,
    from_handle: str | None = None,
    category: str | None = None,
    domain: str | None = None,
    sort: str = "rank",
    now: str | None = None,
    saved_after: str | None = None,
    posted_after: str | None = None,
    has_link: bool = False,
    exclude_review: bool = False,
    min_confidence: float = 0.0,
    match_any: bool = False,
    allow_empty: bool = False,
    active_only: bool = True,
) -> SearchResult:
    parsed = parse_query(query)
    if from_handle:
        parsed.from_handles.append(from_handle.lstrip("@"))
    if category:
        parsed.categories.append(category.lower())
    if domain:
        parsed.domains.append(domain.lower())
    if parsed.is_empty() and not allow_empty:
        raise ValueError("search query is required\nTry: tweetkb search rust --from handle --category coding")

    where = ["b.is_deleted = 0"]
    if active_only:
        where.append("b.is_active = 1")
    params: list[object] = []
    tokens = [t.lower() for t in parsed.tokens]
    token_clauses: list[str] = []
    for token in tokens:
        like = f"%{token}%"
        token_clauses.append(
            "(b.tweet_text LIKE ? COLLATE NOCASE OR b.raw_text LIKE ? COLLATE NOCASE "
            "OR IFNULL(b.author_handle,'') LIKE ? COLLATE NOCASE "
            "OR EXISTS (SELECT 1 FROM content_enrichments e WHERE e.bookmark_id = b.id "
            "AND (e.content_text LIKE ? COLLATE NOCASE OR e.title LIKE ? COLLATE NOCASE)) "
            "OR EXISTS (SELECT 1 FROM bookmark_links bl JOIN links l ON l.id = bl.link_id "
            "WHERE bl.bookmark_id = b.id AND (l.url LIKE ? COLLATE NOCASE OR l.domain LIKE ? COLLATE NOCASE)))"
        )
        params.extend([like, like, like, like, like, like, like])
    if token_clauses:
        joiner = " OR " if match_any else " AND "
        where.append("(" + joiner.join(token_clauses) + ")")

    handles = [h.lower() for h in parsed.from_handles if h]
    if handles:
        placeholders = ",".join("?" * len(handles))
        where.append(f"lower(IFNULL(b.author_handle,'')) IN ({placeholders})")
        params.extend(handles)

    categories = [c for c in parsed.categories if c]
    if categories:
        placeholders = ",".join("?" * len(categories))
        where.append(
            "EXISTS (SELECT 1 FROM classifications c WHERE c.bookmark_id = b.id "
            f"AND c.is_primary = 1 AND c.category_slug IN ({placeholders}))"
        )
        params.extend(categories)

    domains = [d.lstrip("@") for d in parsed.domains if d]
    if domains:
        clauses = []
        for domain in domains:
            clauses.append("(lower(l.domain) = ? OR lower(l.domain) LIKE ?)")
            params.extend([domain.lower(), f"%.{domain.lower()}"])
        where.append(
            "EXISTS (SELECT 1 FROM bookmark_links bl JOIN links l ON l.id = bl.link_id "
            f"WHERE bl.bookmark_id = b.id AND ({' OR '.join(clauses)}))"
        )

    cutoff = saved_after
    if parsed.saved_days is not None:
        origin = _as_utc(now)
        cutoff = (origin - timedelta(days=parsed.saved_days)).isoformat()
    if cutoff:
        where.append("b.captured_at >= ?")
        params.append(cutoff)

    if posted_after:
        where.append("b.created_at >= ?")
        params.append(posted_after)

    if has_link:
        where.append(
            "EXISTS (SELECT 1 FROM bookmark_links bl JOIN links l ON l.id = bl.link_id "
            "WHERE bl.bookmark_id = b.id "
            "AND IFNULL(trim(l.domain), '') != '' "
            "AND lower(IFNULL(l.domain, '')) NOT IN "
            "('x.com','www.x.com','twitter.com','www.twitter.com','t.co','pic.twitter.com','mobile.twitter.com','help.x.com'))"
        )

    if exclude_review:
        where.append("b.needs_review = 0")

    if min_confidence > 0:
        where.append(
            "EXISTS (SELECT 1 FROM classifications mc WHERE mc.bookmark_id = b.id "
            "AND mc.is_primary = 1 AND mc.confidence >= ?)"
        )
        params.append(float(min_confidence))

    mode = (sort or "rank").lower()
    if mode not in {"rank", "saved", "posted"}:
        raise ValueError("sort must be rank, saved, or posted")

    sql = f"""
        SELECT
          b.id,
          b.status_id,
          b.status_url,
          b.author_handle,
          b.tweet_text,
          b.raw_text,
          b.captured_at,
          b.created_at,
          b.author_name,
          b.summary,
          b.needs_review,
          b.review_state,
          b.is_active,
          b.last_seen_at,
          IFNULL((
            SELECT c.category_slug FROM classifications c
            WHERE c.bookmark_id = b.id AND c.is_primary = 1
            LIMIT 1
          ), '') AS category,
          IFNULL((
            SELECT c.confidence FROM classifications c
            WHERE c.bookmark_id = b.id AND c.is_primary = 1
            LIMIT 1
          ), 0.0) AS confidence,
          COALESCE(
            (
              SELECT e.content_text FROM content_enrichments e
              WHERE e.bookmark_id = b.id
              ORDER BY e.captured_at DESC LIMIT 1
            ),
            ''
          ) AS enrichment_text,
          COALESCE(
            (
              SELECT group_concat(l.url || ' ' || IFNULL(l.domain, ''), ' ')
              FROM bookmark_links bl JOIN links l ON l.id = bl.link_id
              WHERE bl.bookmark_id = b.id
            ),
            ''
          ) AS link_text,
          COALESCE(
            (
              SELECT group_concat(l.url, char(10))
              FROM bookmark_links bl JOIN links l ON l.id = bl.link_id
              WHERE bl.bookmark_id = b.id
                AND lower(IFNULL(l.domain, '')) NOT IN ('x.com', 'www.x.com', 'twitter.com', 'www.twitter.com', 't.co', 'pic.twitter.com', 'mobile.twitter.com', 'help.x.com')
            ),
            ''
          ) AS outbound
        FROM bookmarks b
        WHERE {' AND '.join(where)}
    """
    rows = store.conn.execute(sql, params).fetchall()
    scores = _fts_scores(store, parsed.tokens, match_any=match_any)

    ranked: list[tuple[float, int, str, str, sqlite3.Row]] = []
    for row in rows:
        blob = " ".join(
            [
                row["tweet_text"] or "",
                row["raw_text"] or "",
                row["enrichment_text"] or "",
                row["link_text"] or "",
                row["author_handle"] or "",
            ]
        )
        counts = [_token_count(blob, token) for token in tokens]
        if tokens:
            if match_any:
                if all(count == 0 for count in counts):
                    continue
            elif any(count == 0 for count in counts):
                continue
        density = sum(counts)
        bookmark_id = int(row["id"])
        fts_rank = scores.get(bookmark_id)
        rank = float(fts_rank) if fts_rank is not None else (100.0 - density)
        ranked.append((rank, -density, row["captured_at"] or "", row["created_at"] or "", row))

    if mode == "saved":
        ranked.sort(key=lambda item: (_invert_iso(item[2]), _invert_iso(str(item[4]["status_id"]))))
    elif mode == "posted":
        ranked.sort(key=lambda item: (_invert_iso(item[3]), _invert_iso(str(item[4]["status_id"]))))
    else:
        ranked.sort(
            key=lambda item: (
                item[0],
                item[1],
                _invert_iso(item[2]),
                _invert_iso(str(item[4]["status_id"])),
            )
        )
    total = len(ranked)
    facets = _build_facets(ranked)
    query_text = parsed.text or " ".join(tokens)
    hits: list[SearchHit] = []
    window = ranked if limit is None else ranked[: max(0, int(limit))]
    for rank, _neg_density, captured_at, created_at, row in window:
        snippet_field, matched_fields, snippet_src = _match_info(row, tokens, match_any)
        if not snippet_src:
            snippet_src = row["tweet_text"] or ""
        hits.append(
            SearchHit(
                bookmark_id=int(row["id"]),
                status_id=str(row["status_id"]),
                status_url=row["status_url"] or "",
                author_handle=row["author_handle"] or "",
                tweet_text=row["tweet_text"] or "",
                snippet=_snippet(snippet_src, query_text),
                rank=rank,
                category=row["category"] or "",
                outbound_links=_outbound(row["outbound"] or ""),
                captured_at=captured_at,
                created_at=created_at,
                author_name=row["author_name"] or "",
                summary=row["summary"] or "",
                confidence=float(row["confidence"] or 0.0),
                needs_review=bool(row["needs_review"]),
                review_state=row["review_state"] or "",
                snippet_field=snippet_field,
                matched_fields=matched_fields,
                is_active=bool(row["is_active"]),
                last_seen_at=row["last_seen_at"] or "",
            )
        )
    return SearchResult(
        query=query_text,
        total=total,
        hits=hits,
        facets=facets,
        active_only=active_only,
    )


def search_bookmarks(
    store,
    query: str,
    limit: int | None = 50,
    *,
    from_handle: str | None = None,
    category: str | None = None,
    domain: str | None = None,
    sort: str = "rank",
    now: str | None = None,
    saved_after: str | None = None,
    posted_after: str | None = None,
    has_link: bool = False,
    exclude_review: bool = False,
    min_confidence: float = 0.0,
    match_any: bool = False,
    allow_empty: bool = False,
    active_only: bool = True,
) -> list[SearchHit]:
    """Backward-compatible list view; use search_bookmarks_meta for totals/facets."""
    return search_bookmarks_meta(
        store,
        query,
        limit,
        from_handle=from_handle,
        category=category,
        domain=domain,
        sort=sort,
        now=now,
        saved_after=saved_after,
        posted_after=posted_after,
        has_link=has_link,
        exclude_review=exclude_review,
        min_confidence=min_confidence,
        match_any=match_any,
        allow_empty=allow_empty,
        active_only=active_only,
    ).hits


def _has_token(blob: str, token: str) -> bool:
    return _token_count(blob, token) > 0


def _field_texts(row: sqlite3.Row) -> tuple[tuple[str, str], ...]:
    return (
        ("tweet", row["tweet_text"] or ""),
        ("raw", row["raw_text"] or ""),
        ("author", row["author_handle"] or ""),
        ("enrichment", row["enrichment_text"] or ""),
        ("links", row["link_text"] or ""),
    )


def _match_info(
    row: sqlite3.Row, tokens: list[str], match_any: bool
) -> tuple[str, tuple[str, ...], str]:
    """Return the best snippet field, every field that matched, and its text."""
    fields = _field_texts(row)
    if not tokens:
        for name, text in fields:
            if text:
                return name, (), text
        return "", (), ""

    candidates: list[tuple[str, str, list[int]]] = []
    matched: list[str] = []
    tweet_counts: list[int] | None = None
    for name, text in fields:
        counts = [_token_count(text, token) for token in tokens]
        if name == "tweet":
            tweet_counts = counts
        if any(counts):
            if name == "raw" and tweet_counts is not None:
                if match_any and not any(
                    count > 0 and tweet_count == 0
                    for count, tweet_count in zip(counts, tweet_counts)
                ):
                    continue
                if not match_any and _covers(tweet_counts, False):
                    continue
            matched.append(name)
            candidates.append((name, text, counts))
    if not candidates:
        return "", (), ""

    if not match_any:
        complete = [
            candidate for candidate in candidates if all(count > 0 for count in candidate[2])
        ]
        if complete:
            return complete[0][0], tuple(matched), complete[0][1]

    indexed = list(enumerate(candidates))
    _, chosen = max(
        indexed,
        key=lambda pair: (sum(pair[1][2]), -pair[0]),
    )
    return chosen[0], tuple(matched), chosen[1]


def _covers(counts: list[int], match_any: bool) -> bool:
    return any(count > 0 for count in counts) if match_any else all(count > 0 for count in counts)


def _host_of(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def _build_facets(ranked: list[tuple[float, int, str, str, sqlite3.Row]]) -> SearchFacets:
    categories: Counter[str] = Counter()
    domains: Counter[str] = Counter()
    authors: Counter[str] = Counter()
    for _rank, _neg_density, _captured_at, _created_at, row in ranked:
        categories[(row["category"] or "uncategorized").lower()] += 1
        hosts = {
            host
            for url in _outbound(row["outbound"] or "")
            if (host := _host_of(url))
        }
        for host in hosts:
            domains[host] += 1
        handle = (row["author_handle"] or "").lower().lstrip("@")
        if handle:
            authors[handle] += 1
    return SearchFacets(
        categories=_top_counts(categories),
        domains=_top_counts(domains),
        authors=_top_counts(authors),
    )


def _top_counts(counter: Counter[str], limit: int = 20) -> tuple[tuple[str, int], ...]:
    return tuple(sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:limit])


def _is_ascii_word(ch: str) -> bool:
    return ch == "_" or "0" <= ch <= "9" or "a" <= ch <= "z"


def _token_count(blob: str, token: str) -> int:
    if not token or not blob:
        return 0
    haystack = blob.lower()
    needle = token.lower()
    width = len(needle)
    count = 0
    start = 0
    while True:
        index = haystack.find(needle, start)
        if index < 0:
            return count
        before_ok = index == 0 or not _is_ascii_word(haystack[index - 1])
        after = index + width
        after_ok = after == len(haystack) or not _is_ascii_word(haystack[after])
        if before_ok and after_ok:
            count += 1
            start = after
        else:
            start = index + 1


def _outbound(value: str) -> tuple[str, ...]:
    return tuple(item for item in value.split("\n") if item)


def _as_utc(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _invert_iso(value: str) -> str:
    return "".join(chr(255 - ord(ch)) for ch in value) if value else "~"


def _fts_scores(store, tokens: list[str], *, match_any: bool = False) -> dict[int, float]:
    if not tokens:
        return {}
    try:
        rows = store.conn.execute(
            "SELECT rowid, bm25(bookmarks_fts) AS rank FROM bookmarks_fts WHERE bookmarks_fts MATCH ?",
            (fts_query(tokens, match_any=match_any),),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {int(row["rowid"]): float(row["rank"]) for row in rows}


def _snippet(text: str, query: str, radius: int = 90) -> str:
    compact = " ".join((text or "").split())
    if not compact:
        return ""
    lower = compact.lower()
    needle = (query or "").strip().lower()
    index = lower.find(needle) if needle else 0
    if index < 0:
        for token in query_tokens(needle):
            index = lower.find(token.lower())
            if index >= 0:
                break
    if index < 0:
        return compact[: radius * 2]
    start = max(0, index - 20)
    end = min(len(compact), index + radius)
    prefix = "…" if start else ""
    suffix = "…" if end < len(compact) else ""
    return f"{prefix}{compact[start:end]}{suffix}"
