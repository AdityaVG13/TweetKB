from __future__ import annotations

import html
import ipaddress
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .categories import CATEGORY_LABELS
from .db import BOOKMARK_SORT_ORDERS, Store

MAX_BODY_BYTES = 1_048_576
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class _BodyTooLarge(ValueError):
    pass


def _hostname(value: str) -> str:
    return (value or "").strip().rstrip(".").lower()


def _hostnetloc(value: str) -> tuple[str, int | None]:
    parsed = urlparse(f"//{value}")
    try:
        port = parsed.port
    except ValueError:
        return "", None
    return _hostname(parsed.hostname or ""), port


def _machine_hostnames() -> frozenset[str]:
    host = socket.gethostname()
    names = {_hostname(host), _hostname(host.split(".")[0])}
    return frozenset(name for name in names if name)


LOCAL_HOSTNAMES = _machine_hostnames()


def host_header_allowed(host: str, server_host: str, server_port: int) -> bool:
    """Reject DNS names that do not belong to this server.

    Loopback names, this machine's hostname, IP literals, and the exact bound
    host are accepted. This blocks DNS-rebinding pages (``evil.example``
    resolving to 127.0.0.1) while still allowing LAN access by address or by
    the machine's own name when the server is bound beyond loopback.
    """
    name, port = _hostnetloc(host)
    if not name:
        return False
    if port is not None and int(port) != int(server_port):
        return False
    if name in LOOPBACK_HOSTS or name in LOCAL_HOSTNAMES or name == _hostname(server_host):
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def origin_allowed(origin: str | None, host: str, server_port: int) -> bool:
    """Allow same-origin browser writes and non-browser clients without Origin."""
    if origin is None:
        return True
    if origin == "null":
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"}:
        return False
    origin_host, origin_port = _hostnetloc(parsed.netloc)
    request_host, request_port = _hostnetloc(host)
    if not origin_host or origin_host != request_host:
        return False
    if origin_port is None:
        origin_port = 443 if parsed.scheme == "https" else 80
    return int(origin_port) == int(request_port or server_port)


def _bookmark_payload(store: Store, row) -> dict:
    """Return one API row without assuming legacy JSON columns exist."""
    payload = dict(row)
    bookmark_id = int(payload["id"])
    classifications = store.get_bookmark_classifications(bookmark_id)
    primary = next(
        (item for item in classifications if item["is_primary"]),
        classifications[0] if classifications else None,
    )
    payload["category"] = primary["category_slug"] if primary else ""
    payload["confidence"] = float(primary["confidence"] or 0.0) if primary else 0.0
    payload["links"] = [
        {"url": link["url"], "domain": link["domain"] or ""}
        for link in store.get_bookmark_links(bookmark_id)
    ]
    payload["entities"] = [
        entity["name"] for entity in store.get_bookmark_entities(bookmark_id)
    ]
    payload["use_cases"] = []
    return payload


def _page_int(raw: str | None, default: int, minimum: int, maximum: int | None = None) -> int:
    try:
        value = int(raw or "")
    except (TypeError, ValueError):
        return default
    value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def _bookmark_payloads(store: Store, rows) -> list[dict]:
    """Hydrate one API page with three queries instead of three per row."""
    rows = list(rows)
    ids = [int(row["id"]) for row in rows]
    by_id = {row_id: dict(row) for row_id, row in zip(ids, rows)}
    classifications = store.classifications_for_ids(ids)
    links = store.links_for_ids(ids)
    entities = store.entity_names_for_ids(ids)
    payloads = []
    for bookmark_id in ids:
        payload = by_id[bookmark_id]
        items = classifications[bookmark_id]
        primary = next(
            (item for item in items if item["is_primary"]),
            items[0] if items else None,
        )
        payload["category"] = primary["category_slug"] if primary else ""
        payload["confidence"] = float(primary["confidence"] or 0.0) if primary else 0.0
        payload["links"] = links[bookmark_id]
        payload["entities"] = entities[bookmark_id]
        payload["use_cases"] = []
        payloads.append(payload)
    return payloads


class ReviewServer:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    def handler(self):
        db_path = self.db_path

        class Handler(BaseHTTPRequestHandler):
            def _request_host(self) -> str:
                return self.headers.get("Host", "")

            def _host_ok(self) -> bool:
                return host_header_allowed(
                    self._request_host(),
                    str(getattr(self.server, "server_name", "")),
                    int(getattr(self.server, "server_port", 0)),
                )

            def _reject_host(self) -> bool:
                if self._host_ok():
                    return False
                self._json({"error": "invalid host"}, status=403)
                return True

            def do_GET(self):
                if self._reject_host():
                    return
                parsed = urlparse(self.path)
                if parsed.path == "/api/bookmarks":
                    payload, status = self._bookmarks(parsed.query)
                    self._json(payload, status=status)
                    return
                if parsed.path.startswith("/api/"):
                    self._json({"error": "not found"}, status=404)
                    return
                self._html(index_html(_index_labels(db_path)))

            def do_POST(self):
                if self._reject_host():
                    return
                host = self._request_host()
                if not origin_allowed(
                    self.headers.get("Origin"),
                    host,
                    int(getattr(self.server, "server_port", 0)),
                ):
                    self._json({"error": "cross-origin request refused"}, status=403)
                    return
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if ctype != "application/json":
                    self._json({"error": "content-type must be application/json"}, status=415)
                    return
                parsed = urlparse(self.path)
                try:
                    data = self._read_json()
                except _BodyTooLarge:
                    self._json({"error": "request body too large"}, status=413)
                    return
                except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                    self._json({"error": "invalid JSON body"}, status=400)
                    return
                if parsed.path == "/api/categories":
                    self._categories(data)
                    return
                parts = parsed.path.split("/")
                if (
                    len(parts) == 4
                    and parts[1] == "api"
                    and parts[2] == "bookmarks"
                    and parts[3].isdigit()
                ):
                    bookmark_id = int(parts[3])
                else:
                    self._json({"error": "not found"}, status=404)
                    return
                store = Store(db_path)
                row = store.get_bookmark(bookmark_id)
                if not row:
                    store.close()
                    self._json({"error": "not found"}, status=404)
                    return
                category = data.get("category")
                if category is not None and not isinstance(category, str):
                    store.close()
                    self._json({"error": "category must be a string"}, status=400)
                    return
                if category and not store.get_category(category):
                    store.close()
                    self._json({"error": "unknown category"}, status=400)
                    return
                needs_review = data.get("needs_review", bool(row["needs_review"]))
                if not isinstance(needs_review, bool):
                    store.close()
                    self._json({"error": "needs_review must be a boolean"}, status=400)
                    return
                review_note = data.get("review_note", row["review_note"] or "")
                if not isinstance(review_note, str):
                    store.close()
                    self._json({"error": "review_note must be a string"}, status=400)
                    return
                if category:
                    current = [
                        {
                            "slug": item["category_slug"],
                            "confidence": float(item["confidence"] or 0.0),
                            "method": item["method"],
                            "rationale": item["rationale"] or "",
                        }
                        for item in store.get_bookmark_classifications(bookmark_id)
                    ]
                    target = next(
                        (item for item in current if item["slug"] == category),
                        None,
                    )
                    if target is None:
                        target = {"slug": category, "confidence": 1.0}
                        current.append(target)
                    store.set_classifications(
                        bookmark_id,
                        current,
                        primary=category,
                        confidence=target["confidence"],
                    )
                store.set_review_fields(bookmark_id, needs_review, review_note)
                payload = _bookmark_payload(store, store.get_bookmark(bookmark_id))
                stats = store.stats()
                store.close()
                self._json({"ok": True, "bookmark": payload, "stats": stats})
                return

            def _read_json(self) -> dict:
                raw_length = self.headers.get("content-length", "0")
                length = int(raw_length)
                if length < 0:
                    raise ValueError("negative content length")
                if length > MAX_BODY_BYTES:
                    raise _BodyTooLarge("request body too large")
                raw = self.rfile.read(length) if length else b""
                if not raw:
                    return {}
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("JSON body must be an object")
                return data

            def _categories(self, data: dict) -> None:
                action = data.get("action", "list")
                store = Store(db_path)
                try:
                    if action == "list":
                        self._json({"categories": _category_labels(store)})
                    elif action == "add":
                        keywords = data.get("keywords", [])
                        if isinstance(keywords, str):
                            keywords = [item.strip() for item in keywords.split(",") if item.strip()]
                        domains = data.get("domains", {})
                        if isinstance(domains, str):
                            parsed_domains: dict[str, float] = {}
                            for item in domains.split(","):
                                item = item.strip()
                                if not item:
                                    continue
                                if "=" in item:
                                    domain, _, weight = item.partition("=")
                                    parsed_domains[domain.strip().lower()] = float(weight)
                                else:
                                    parsed_domains[item.lower()] = 1.0
                            domains = parsed_domains
                        slug = store.add_custom_category(
                            str(data.get("slug") or ""),
                            label=str(data.get("label") or ""),
                            keywords=list(keywords),
                            domains=dict(domains),
                        )
                        self._json({"ok": True, "slug": slug})
                    elif action == "remove":
                        store.remove_custom_category(str(data.get("slug") or ""))
                        self._json({"ok": True})
                    else:
                        self._json({"error": "unknown action"}, status=400)
                except ValueError as exc:
                    self._json({"error": str(exc)}, status=400)
                finally:
                    store.close()
                return

            def _bookmarks(self, query: str):
                args = parse_qs(query)
                category = args.get("category", [""])[0] or None
                q = args.get("q", [""])[0] or None
                review_arg = args.get("review", [""])[0]
                review = True if review_arg == "1" else False if review_arg == "0" else None
                sort = args.get("sort", ["posted"])[0]
                if sort not in BOOKMARK_SORT_ORDERS:
                    return {"error": f"unknown sort: {sort!r}"}, 400
                limit = _page_int(args.get("limit", ["200"])[0], 200, 1, 1000)
                offset = _page_int(args.get("offset", ["0"])[0], 0, 0)
                store = Store(db_path)
                rows = store.list_bookmarks(
                    category=category,
                    needs_review=review,
                    q=q,
                    sort=sort,
                    limit=limit,
                    offset=offset,
                )
                total = store.count_bookmarks(category=category, needs_review=review, q=q)
                payloads = _bookmark_payloads(store, rows)
                stats = store.stats()
                labels = _category_labels(store)
                custom = [row["slug"] for row in store.get_categories() if row["is_custom"]]
                store.close()
                return (
                    {
                        "bookmarks": payloads,
                        "total": total,
                        "has_more": offset + len(payloads) < total,
                        "stats": stats,
                        "categories": labels,
                        "custom_categories": custom,
                    },
                    200,
                )

            def _json(self, payload, status: int = 200):
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _html(self, body: str):
                encoded = body.encode("utf-8")
                self.send_response(200)
                self.send_header("content-type", "text/html; charset=utf-8")
                self.send_header("content-length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, format, *args):
                return

        return Handler

    def serve(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        httpd = ThreadingHTTPServer((host, port), self.handler())
        if _hostnetloc(host)[0] not in LOOPBACK_HOSTS:
            print(
                "warning: the review UI has no authentication; anyone who can reach "
                f"{host}:{port} can read and edit your bookmarks."
            )
        print(f"tweetkb review UI: http://{host}:{port}")
        httpd.serve_forever()


def _category_labels(store) -> dict[str, str]:
    """Display labels keyed by slug, custom categories included."""
    labels = {row["slug"]: row["label"] for row in store.get_categories()}
    return labels or dict(CATEGORY_LABELS)


def _index_labels(db_path) -> dict[str, str]:
    store = Store(db_path)
    try:
        return _category_labels(store)
    finally:
        store.close()


def index_html(labels: dict[str, str] | None = None) -> str:
    categories = "".join(
        f'<option value="{html.escape(k)}">{html.escape(v)}</option>' for k, v in (labels or CATEGORY_LABELS).items()
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Twitter Bookmark KB</title>
<style>
body {{ margin:0; font:14px system-ui, -apple-system, BlinkMacSystemFont, sans-serif; background:#f6f7f8; color:#16181c; }}
header {{ display:flex; gap:10px; align-items:center; padding:14px 18px; background:#fff; border-bottom:1px solid #d8dde3; position:sticky; top:0; }}
h1 {{ font-size:18px; margin:0 18px 0 0; }}
input, select, button, textarea {{ font:inherit; border:1px solid #ccd2d9; border-radius:6px; padding:7px 9px; background:#fff; }}
button {{ cursor:pointer; }}
main {{ display:grid; grid-template-columns: 320px 1fr; min-height:calc(100vh - 58px); }}
#list {{ border-right:1px solid #d8dde3; background:#fff; overflow:auto; }}
.item {{ padding:12px 14px; border-bottom:1px solid #edf0f2; cursor:pointer; }}
.item:hover, .item.active {{ background:#edf6ff; }}
.item strong {{ display:block; margin-bottom:4px; }}
.meta {{ color:#536471; font-size:12px; }}
#detail {{ padding:22px; max-width:980px; }}
.panel {{ background:#fff; border:1px solid #d8dde3; border-radius:8px; padding:18px; }}
.row {{ display:flex; gap:10px; flex-wrap:wrap; margin:10px 0; }}
.pill {{ background:#eef1f4; border-radius:999px; padding:3px 8px; font-size:12px; }}
textarea {{ width:100%; min-height:90px; box-sizing:border-box; }}
pre {{ white-space:pre-wrap; line-height:1.45; }}
a {{ color:#0f62fe; }}
</style>
</head>
<body>
<header>
<h1>Bookmark KB</h1>
<input id="q" placeholder="Search">
<select id="category"><option value="">All categories</option>{categories}</select>
<select id="review"><option value="">All</option><option value="1">Needs review</option><option value="0">Reviewed</option></select>
<select id="sort"><option value="posted">Newest first</option><option value="confidence_desc">Confidence ↓</option><option value="confidence_asc">Confidence ↑</option></select>
<button onclick="load()">Search</button><button id="more" onclick="load(true)">More</button>
<span id="stats" class="meta"></span>
<details><summary>Categories</summary>
<div class="row"><input id="cat-slug" placeholder="slug"><input id="cat-label" placeholder="Label"><input id="cat-keywords" placeholder="keywords, comma separated"><input id="cat-domains" placeholder="domain=weight, ..."><button onclick="addCategory()">Add</button></div>
<div id="catlist" class="row"></div>
</details>
</header>
<main>
<section id="list"></section>
<section id="detail"><div class="panel">Select a bookmark.</div></section>
</main>
<script>
let rows = [];
let offset = 0;
let total = 0;
let selected = null;
function renderList() {{
  list.innerHTML = rows.map(r => `<div class="item" onclick="show(${{r.id}})" id="row-${{r.id}}"><strong>${{escapeHtml(r.summary || r.tweet_text.slice(0,90))}}</strong><div class="meta">@${{escapeHtml(r.author_handle || '')}} · ${{escapeHtml(r.category)}} · ${{Math.round(r.confidence*100)}}%</div></div>`).join('');
}}
async function load(append) {{
  if (!append) {{ offset = 0; rows = []; }}
  const p = new URLSearchParams();
  if (q.value) p.set('q', q.value);
  if (category.value) p.set('category', category.value);
  if (review.value) p.set('review', review.value);
  if (sort.value) p.set('sort', sort.value);
  p.set('limit', 200);
  p.set('offset', offset);
  const res = await fetch('/api/bookmarks?' + p.toString());
  const data = await res.json();
  rows = append ? rows.concat(data.bookmarks) : data.bookmarks;
  offset = rows.length;
  total = data.total ?? rows.length;
  if (data.categories) {{
    const current = category.value;
    category.innerHTML = '<option value="">All categories</option>' + Object.entries(data.categories).map(([k, v]) => `<option value="${{k}}">${{escapeHtml(v)}}</option>`).join('');
    if (current && data.categories[current]) category.value = current;
  }}
  if (data.custom_categories) {{
    document.getElementById('catlist').innerHTML = data.custom_categories.map(k => `<span class="pill">${{escapeHtml(k)}} <a href="#" onclick="removeCategory('${{k}}');return false">remove</a></span>`).join(' ');
  }}
  stats.textContent = `${{rows.length}} of ${{total}} shown, ${{data.stats.needs_review}} need review`;
  more.style.display = data.has_more ? '' : 'none';
  renderList();
}}
function show(id) {{
  selected = rows.find(r => r.id === id);
  if (!selected) {{
    detail.innerHTML = '<div class="panel">This bookmark is no longer in the current filter.</div>';
    return;
  }}
  document.querySelectorAll('.item').forEach(e => e.classList.remove('active'));
  const el = document.getElementById('row-' + id); if (el) el.classList.add('active');
  detail.innerHTML = `<div class="panel">
    <h2>${{escapeHtml(selected.summary || selected.status_id)}}</h2>
    <div class="row"><span class="pill">${{escapeHtml(selected.category)}}</span><span class="pill">${{selected.needs_review ? 'needs review' : 'reviewed'}}</span><span class="pill">${{Math.round(selected.confidence*100)}}%</span></div>
    <p><a href="${{escapeHtml(selected.status_url)}}" target="_blank" rel="noopener noreferrer">Open source tweet</a></p>
    <h3>Why It Matters</h3><p>${{escapeHtml(selected.why_it_matters)}}</p>
    <h3>Tweet Text</h3><pre>${{escapeHtml(selected.tweet_text || '')}}</pre>
    <h3>Use Cases</h3><ul>${{selected.use_cases.map(x => `<li>${{escapeHtml(x)}}</li>`).join('')}}</ul>
    <h3>Entities</h3><div class="row">${{selected.entities.map(x => `<span class="pill">${{escapeHtml(x)}}</span>`).join('')}}</div>
    <h3>Review Note</h3><textarea id="note">${{escapeHtml(selected.review_note || '')}}</textarea>
    <div class="row"><button onclick="save(false)">Mark reviewed</button><button onclick="save(true)">Keep in review</button></div>
  </div>`;
}}
async function save(needsReview) {{
  const res = await fetch('/api/bookmarks/' + selected.id, {{method:'POST', headers:{{'content-type':'application/json'}}, body:JSON.stringify({{needs_review: needsReview, review_note: note.value}})}});
  const data = await res.json();
  const updated = data.bookmark;
  const idx = rows.findIndex(r => r.id === updated.id);
  const visible = (review.value === '' || (review.value === '1') === !!updated.needs_review)
    && (category.value === '' || updated.category === category.value);
  if (idx >= 0) {{
    if (visible) rows[idx] = updated; else {{ rows.splice(idx, 1); total -= 1; }}
  }}
  if (data.stats) stats.textContent = `${{rows.length}} of ${{total}} shown, ${{data.stats.needs_review}} need review`;
  renderList();
  if (visible) show(updated.id);
  else detail.innerHTML = '<div class="panel">Saved. It left the current filter.</div>';
}}
function escapeHtml(s) {{ return String(s || '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c])); }}
async function addCategory() {{
  const body = {{action:'add', slug: document.getElementById('cat-slug').value, label: document.getElementById('cat-label').value, keywords: document.getElementById('cat-keywords').value, domains: document.getElementById('cat-domains').value}};
  const res = await fetch('/api/categories', {{method:'POST', headers:{{'content-type':'application/json'}}, body:JSON.stringify(body)}});
  if (!res.ok) {{ alert(await res.text()); return; }}
  await load();
}}
async function removeCategory(slug) {{
  const res = await fetch('/api/categories', {{method:'POST', headers:{{'content-type':'application/json'}}, body:JSON.stringify({{action:'remove', slug}})}});
  if (!res.ok) {{ alert(await res.text()); return; }}
  await load();
}}
q.addEventListener('keydown', e => {{ if(e.key === 'Enter') load(); }});
load();
</script>
</body>
</html>"""
