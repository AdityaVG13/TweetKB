"""Row-oriented bookmark lists: table, CSV, and Markdown.

One row per tweet by default, with the tweet permalink kept separate from the
stored outbound destinations. Link-required and link-only modes are explicit:
they never invent a destination and they drop the tweet body only when asked.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlparse

from .search import search_bookmarks
from .util import ensure_dir, slugify, stable_hash

NOISE_HOSTS = {
    "x.com",
    "www.x.com",
    "twitter.com",
    "www.twitter.com",
    "t.co",
    "pic.twitter.com",
    "mobile.twitter.com",
    "help.x.com",
}

KIND_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("github.com", "gist.github.com"), "github"),
    (
        (
            "arxiv.org",
            "openreview.net",
            "aclanthology.org",
            "proceedings.mlr.press",
            "papers.nips.cc",
            "paperswithcode.com",
            "biorxiv.org",
            "medrxiv.org",
            "semanticscholar.org",
            "dl.acm.org",
            "ieeexplore.ieee.org",
            "link.springer.com",
            "nature.com",
            "science.org",
            "sciencedirect.com",
            "usenix.org",
        ),
        "paper",
    ),
    (("huggingface.co", "hf.co"), "model"),
    (("youtube.com", "youtu.be"), "video"),
)

LINK_KINDS = ("github", "paper", "model", "video", "website")

_THREAD_PREFIX = re.compile(r"^\s*\d+\s*/\s*")
_URL_LINE = re.compile(
    r"^(?:https?://\S*|(?:www\.)?"
    r"(?:arxivb?\.org|doi\.org|openreview\.net|aclanthology\.org|papers\.nips\.cc|proceedings\.mlr\.press)/\S*)$",
    re.IGNORECASE,
)
_TITLE_NOISE = re.compile(
    r"^(?:arxiv\s+)?(?:paper|papers|pdf|link|thread|read|source|code|blog|with)$", re.IGNORECASE
)
_TITLE_LABEL = re.compile(r"^(?:arxiv\s+)?(?:paper|papers|pdf|link|blog|repo|github|code)\s*:\s*", re.IGNORECASE)
_TITLE_PREAMBLE = re.compile(
    r"^(?:joint\s+work\s+with|work\s+with|authors?\s*:|by\s*:|"
    r"to\s+read\s+more|read\s+more|here'?s|link\s+in|paper\s+in|full\s+paper|"
    r"the\s+paper\b(?:\s+(?:is|here)\b|\s*$|:)|thread\s*:|html\s+version|🧵)",
    re.IGNORECASE,
)
_MENTION_LINE = re.compile(r"^@[\w.]+$")
_DOMAIN_LINE = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?$", re.IGNORECASE)
_LEADING_EMOJI = re.compile(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+\s*")
_LEADING_PUNCT = re.compile(r"^[,;:#]\s*")
_LEADING_MARKS = "📄📝🔗🧵👉📌"
_ARXIV_ID = re.compile(r"(?<![\d.])(\d{4}\.\d{4,5}(?:v\d+)?)")


@dataclass(frozen=True)
class LinkRef:
    url: str
    domain: str
    kind: str


@dataclass(frozen=True)
class ListRow:
    status_id: str
    tweet_url: str
    author: str
    author_name: str
    posted_at: str
    saved_at: str
    category: str
    tweet_body: str
    links: tuple[LinkRef, ...]
    confidence: float = 0.0
    needs_review: bool = False
    is_active: bool = True
    last_seen_at: str = ""


def domain_for(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def kind_for(domain: str, url: str = "") -> str:
    host = (domain or "").lower()
    if host in {"huggingface.co", "hf.co"}:
        try:
            path = urlparse(url).path
        except ValueError:
            path = ""
        return "paper" if path.startswith("/papers/") else "model"
    for suffixes, kind in KIND_RULES:
        for suffix in suffixes:
            if host == suffix or host.endswith("." + suffix):
                return kind
    return "website"


def normalize_url(url: str) -> str:
    """Canonicalize paper links without touching unrelated destinations."""
    raw = (url or "").strip()
    try:
        parsed = urlparse(raw)
    except ValueError:
        return raw
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host in {"arxiv.org", "arxivb.org"}:
        match = _ARXIV_ID.search(parsed.path)
        if match:
            return f"https://arxiv.org/abs/{match.group(1)}"
    if host in {"huggingface.co", "hf.co"} and parsed.path.startswith("/papers/"):
        return f"https://huggingface.co{parsed.path}"
    return raw


def link_identity(url: str) -> str:
    """Stable identity for dedupe without changing the displayed URL."""
    raw = url or ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return raw.split("#", 1)[0]
    if parsed.scheme and parsed.netloc:
        return parsed._replace(
            scheme=parsed.scheme.lower(),
            netloc=parsed.netloc.lower(),
            fragment="",
        ).geturl()
    return raw.split("#", 1)[0]


def link_refs(urls: tuple[str, ...] | list[str]) -> tuple[LinkRef, ...]:
    seen: set[str] = set()
    refs: list[LinkRef] = []
    for url in urls:
        url = normalize_url(url)
        if not url:
            continue
        identity = link_identity(url)
        if identity in seen:
            continue
        domain = domain_for(url)
        if not domain or domain in NOISE_HOSTS:
            continue
        seen.add(identity)
        refs.append(LinkRef(url=url, domain=domain, kind=kind_for(domain, url)))
    return tuple(refs)


def title_for(row: ListRow, limit: int = 160) -> str:
    """First useful line of the stored tweet text. Not a fabricated page title."""
    lines = [_compact(line) for line in (row.tweet_body or "").splitlines()]
    lines = [line for line in lines if line]
    for line in lines:
        candidate = _title_candidate(line)
        if candidate:
            return _truncate(candidate, limit)
    return ""


def _title_candidate(line: str) -> str:
    line = _THREAD_PREFIX.sub("", line).strip()
    line = line.lstrip(_LEADING_MARKS).strip()
    line = _LEADING_EMOJI.sub("", line).strip()
    line = _LEADING_PUNCT.sub("", line).strip()
    if _title_rejected(line):
        return ""
    line = _TITLE_LABEL.sub("", line).strip()
    line = line.lstrip(_LEADING_MARKS).strip()
    line = _LEADING_EMOJI.sub("", line).strip()
    line = _LEADING_PUNCT.sub("", line).strip()
    if _title_rejected(line):
        return ""
    return line


def _title_rejected(line: str) -> bool:
    core = line.strip(" :—-–|")
    return (
        not core
        or "page=" in core.lower()
        or bool(_URL_LINE.match(core))
        or bool(_DOMAIN_LINE.match(core))
        or bool(_MENTION_LINE.match(core))
        or bool(_TITLE_NOISE.fullmatch(core))
        or bool(_TITLE_PREAMBLE.match(core))
    )


def build_rows(
    store,
    *,
    query: str = "",
    limit: int | None = 50,
    category: str | None = None,
    domain: str | None = None,
    from_handle: str | None = None,
    sort: str = "posted",
    saved_after: str | None = None,
    posted_after: str | None = None,
    has_link: bool = False,
    exclude_review: bool = False,
    min_confidence: float = 0.0,
    match_any: bool = False,
    link_kinds: set[str] | None = None,
    include_inactive: bool = False,
) -> list[ListRow]:
    hits = search_bookmarks(
        store,
        query,
        limit=None if link_kinds else limit,
        from_handle=from_handle,
        category=category,
        domain=domain,
        sort=sort,
        saved_after=saved_after,
        posted_after=posted_after,
        has_link=has_link,
        exclude_review=exclude_review,
        min_confidence=min_confidence,
        match_any=match_any,
        allow_empty=True,
        active_only=not include_inactive,
    )
    rows: list[ListRow] = []
    for hit in hits:
        refs = link_refs(hit.outbound_links)
        if link_kinds:
            refs = tuple(ref for ref in refs if ref.kind in link_kinds)
            if not refs:
                continue
        rows.append(
            ListRow(
                status_id=hit.status_id,
                tweet_url=hit.status_url,
                author=hit.author_handle,
                author_name=hit.author_name,
                posted_at=hit.created_at,
                saved_at=hit.captured_at,
                category=hit.category or "misc",
                tweet_body=hit.tweet_text,
                links=refs,
                confidence=hit.confidence,
                needs_review=hit.needs_review,
                is_active=hit.is_active,
                last_seen_at=hit.last_seen_at,
            )
        )
        if link_kinds and limit is not None and len(rows) >= limit:
            break
    return rows


def record_fieldnames(
    *,
    links_mode: str = "both",
    include_body: bool = True,
    include_title: bool = False,
    include_provenance: bool = False,
) -> list[str]:
    fields: list[str] = []
    if links_mode != "outbound":
        fields.append("status_id")
        fields.append("tweet_url")
    fields.extend(["author", "posted_at", "saved_at"])
    if include_provenance:
        fields.extend(["membership", "last_seen_at"])
    fields.append("category")
    if include_title:
        fields.append("title")
    if include_body and links_mode != "outbound":
        fields.append("tweet_body")
    if links_mode != "tweet":
        fields.extend(["outbound_url", "outbound_domain", "link_kind"])
    return fields


def to_records(
    rows: list[ListRow],
    *,
    links_mode: str = "both",
    include_body: bool = True,
    include_title: bool = False,
    explode: bool = False,
    unique: bool = False,
    include_provenance: bool = False,
) -> list[dict[str, str]]:
    if links_mode not in {"both", "tweet", "outbound"}:
        raise ValueError("links mode must be both, tweet, or outbound")

    records: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def base(row: ListRow) -> dict[str, str]:
        rec: dict[str, str] = {}
        if links_mode != "outbound":
            rec["status_id"] = row.status_id
            rec["tweet_url"] = row.tweet_url
        rec["author"] = row.author
        rec["posted_at"] = row.posted_at
        rec["saved_at"] = row.saved_at
        if include_provenance:
            rec["membership"] = "active" if row.is_active else "archive"
            rec["last_seen_at"] = row.last_seen_at
        rec["category"] = row.category
        if include_title:
            rec["title"] = title_for(row)
        if include_body and links_mode != "outbound":
            rec["tweet_body"] = row.tweet_body
        return rec

    def with_links(rec: dict[str, str], links: tuple[LinkRef, ...]) -> dict[str, str]:
        rec["outbound_url"] = " | ".join(link.url for link in links)
        rec["outbound_domain"] = " | ".join(link.domain for link in links)
        rec["link_kind"] = " | ".join(link.kind for link in links)
        return rec

    for row in rows:
        if links_mode == "tweet":
            records.append(base(row))
            continue

        per_link = explode or unique or links_mode == "outbound"
        if not per_link:
            records.append(with_links(base(row), row.links))
            continue

        for link in row.links:
            if unique:
                identity = link_identity(link.url)
                if identity in seen_urls:
                    continue
                seen_urls.add(identity)
            records.append(with_links(base(row), (link,)))
    return records


def write_csv(
    records: list[dict[str, str]],
    path: Path,
    fieldnames: list[str],
    *,
    bom: bool = False,
) -> Path:
    path = Path(path)
    ensure_dir(path.parent)
    encoding = "utf-8-sig" if bom else "utf-8"
    with path.open("w", newline="", encoding=encoding) as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for rec in records:
            writer.writerow({key: rec.get(key, "") for key in fieldnames})
    return path


def write_markdown(
    records: list[dict[str, str]],
    path: Path,
    *,
    links_mode: str = "both",
    include_body: bool = True,
) -> Path:
    path = Path(path)
    ensure_dir(path.parent)

    include_state = any(rec.get("membership") for rec in records)
    include_title = any(rec.get("title") for rec in records)
    include_seen = any(rec.get("last_seen_at") for rec in records)
    if links_mode != "outbound":
        header = ["Posted", "Author", "Tweet", "Category"]
    else:
        header = ["Posted", "Author", "Category"]
    if include_title:
        header.insert(-1 if header[-1] == "Category" else len(header), "Title")
    if include_state:
        header.append("State")
    if include_seen:
        header.append("Last seen")
    if links_mode != "tweet":
        header.append("Link")
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]

    for rec in records:
        posted = _md((rec.get("posted_at") or "")[:10])
        author = _md(rec.get("author") or "")
        category = _md(rec.get("category") or "")
        cells: list[str] = [posted, f"@{author}" if author else "-"]
        if links_mode != "outbound":
            url = rec.get("tweet_url") or ""
            if include_body:
                label = _truncate(_compact(rec.get("tweet_body") or ""), 90)
                cells.append(_md_link(label or "open tweet", url))
            else:
                cells.append(_md_link("open tweet", url))
        if include_title:
            cells.append(_md(rec.get("title") or ""))
        cells.append(category)
        if include_state:
            cells.append(_md(rec.get("membership") or ""))
        if include_seen:
            cells.append(_md((rec.get("last_seen_at") or "")[:19]))
        if links_mode != "tweet":
            cells.append(_md_links(rec))
        lines.append("| " + " | ".join(cells) + " |")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def render_table(records: list[dict[str, str]], *, links_mode: str = "both", max_rows: int | None = None) -> str:
    lines: list[str] = []
    limit = len(records) if max_rows is None else min(len(records), max_rows)
    for rec in records[:limit]:
        posted = (rec.get("posted_at") or "")[:10]
        author = rec.get("author") or "-"
        category = rec.get("category") or "-"
        state = rec.get("membership") or ""
        seen = (rec.get("last_seen_at") or "")[:19]
        title = _truncate(_compact(rec.get("title") or ""), 180)
        provenance = " ".join(
            part for part in (f"[{state}]" if state else "", f"[seen {seen}]" if seen else "") if part
        )
        if links_mode == "outbound":
            lines.append(f"{posted}  @{author}  [{category}]" + (f"  {provenance}" if provenance else ""))
            if title:
                lines.append(f"  {title}")
            lines.append(f"  -> {rec.get('outbound_domain') or ''}  {rec.get('outbound_url') or ''}")
            lines.append("")
            continue
        lines.append(
            f"{posted}  @{author}  [{category}]" + (f"  {provenance}" if provenance else "")
            + f"  {rec.get('tweet_url') or ''}"
        )
        if title:
            lines.append(f"  {title}")
        body = _truncate(_compact(rec.get("tweet_body") or ""), 180)
        if body:
            lines.append(f"  {body}")
        if links_mode != "tweet":
            for url, domain in _split_pairs(rec.get("outbound_url"), rec.get("outbound_domain")):
                lines.append(f"  -> {domain}  {url}")
        lines.append("")
    if limit < len(records):
        lines.append(f"... {len(records) - limit} more rows")
    return "\n".join(lines).rstrip()


def group_key(row: ListRow, group_by: str) -> str:
    if group_by == "category":
        return row.category or "misc"
    if group_by == "domain":
        return row.links[0].domain if row.links else "no-link"
    raise ValueError("group_by must be category or domain")


def write_grouped(
    rows: list[ListRow],
    out_dir: Path,
    *,
    group_by: str,
    fmt: str,
    links_mode: str,
    include_body: bool,
    include_title: bool,
    explode: bool,
    unique: bool,
    bom: bool,
    include_provenance: bool = False,
) -> dict[str, int]:
    out_dir = ensure_dir(Path(out_dir))
    buckets: dict[str, list[ListRow]] = {}
    for row in rows:
        if group_by == "domain":
            by_domain: dict[str, list] = {}
            for link in row.links:
                by_domain.setdefault(link.domain or "no-link", []).append(link)
            if not by_domain:
                buckets.setdefault("no-link", []).append(row)
            for domain, links in by_domain.items():
                buckets.setdefault(domain, []).append(replace(row, links=tuple(links)))
        else:
            buckets.setdefault(group_key(row, group_by), []).append(row)

    counts: dict[str, int] = {}
    used_stems: dict[str, str] = {}
    for key in sorted(buckets):
        subset = buckets[key]
        records = to_records(
            subset,
            links_mode=links_mode,
            include_body=include_body,
            include_title=include_title,
            explode=explode,
            unique=unique,
            include_provenance=include_provenance,
        )
        stem = slugify(key) or "list"
        if used_stems.get(stem, key) != key:
            stem = f"{stem}-{stable_hash(key)[:8]}"
        used_stems[stem] = key
        if fmt == "csv":
            fields = record_fieldnames(
                links_mode=links_mode,
                include_body=include_body,
                include_title=include_title,
                include_provenance=include_provenance,
            )
            write_csv(records, out_dir / f"{stem}.csv", fields, bom=bom)
        elif fmt == "md":
            write_markdown(
                records,
                out_dir / f"{stem}.md",
                links_mode=links_mode,
                include_body=include_body,
            )
        else:
            raise ValueError("grouped output supports csv or md")
        counts[key] = len(records)
    return counts


def _split_pairs(urls: str | None, domains: str | None) -> list[tuple[str, str]]:
    url_parts = [part.strip() for part in (urls or "").split(" | ") if part.strip()]
    domain_parts = [part.strip() for part in (domains or "").split(" | ") if part.strip()]
    return [
        (url, domain_parts[index] if index < len(domain_parts) else "")
        for index, url in enumerate(url_parts)
    ]


def _md_links(record: dict[str, str]) -> str:
    """Render every outbound link, not just the first one in a joined field."""
    pairs = _split_pairs(record.get("outbound_url"), record.get("outbound_domain"))
    if not pairs:
        return "—"
    return "<br>".join(
        _md_link(domain or "link", url) for url, domain in pairs if url
    ) or "—"


def _compact(text: str) -> str:
    return " ".join((text or "").split())


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _md(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _md_link(label: str, url: str) -> str:
    if not url:
        return _md(label)
    return f"[{_md(label)}](<{url}>)"
