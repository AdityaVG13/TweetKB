"""JavaScript payloads injected into Chrome to scrape the X history page.

Pure string builders: no browser handles, no store access. They change when
X's DOM changes, independently of the Python collection flow in collector.py.
"""
from __future__ import annotations

import textwrap

from .chrome_session import BOOKMARKS_TAB_GUARD_JS, BOOKMARKS_URL


def browser_script(
    limit: int | None,
    batch_size: int,
    wait_seconds: float,
    existing_tab: bool,
    all_bookmarks: bool = False,
    known_status_ids: set[str] | None = None,
    stop_at_existing: bool = True,
) -> str:
    extractor = extractor_js()
    return textwrap.dedent(
        """
@@SCRIPT_BODY@@
        """
    ).replace(
        "@@SCRIPT_BODY@@",
        browser_script_body(
            limit,
            batch_size,
            wait_seconds,
            existing_tab,
            extractor,
            all_bookmarks,
            known_status_ids or set(),
            stop_at_existing,
        ),
    )


def extractor_js() -> str:
    return r"""
(() => {
  const textOf = (node) => node ? (node.innerText || node.textContent || '').trim() : '';
  const abs = (href) => {
try { return new URL(href, location.origin).href; } catch (_) { return href || ''; }
  };
  const articles = Array.from(document.querySelectorAll('article'));
  window.__tweetkbSeen = window.__tweetkbSeen || {};
  window.__tweetkbOrder = window.__tweetkbOrder || [];
  articles.map((article) => {
if (!article.querySelector('[data-testid="removeBookmark"]')) return;
const links = Array.from(article.querySelectorAll('a[href]')).map(a => abs(a.getAttribute('href'))).filter(Boolean);
const time = article.querySelector('time');
const timeLink = time ? time.closest('a[href]') : null;
const statusUrl = timeLink ? abs(timeLink.getAttribute('href')) : (links.find(h => /\/status\/\d+/.test(h)) || '');
const statusMatch = statusUrl.match(/\/status\/(\d+)/);
const userName = article.querySelector('[data-testid="User-Name"]');
const userText = textOf(userName);
const handleMatch = userText.match(/@([A-Za-z0-9_]+)/);
const tweetTextNodes = Array.from(article.querySelectorAll('[data-testid="tweetText"]'));
const tweetText = tweetTextNodes
  .filter((node) => !node.closest('[role="link"]'))
  .map(textOf)
  .filter(Boolean)
  .join('\n\n');
const item = {
  status_url: statusUrl,
  status_id: statusMatch ? statusMatch[1] : '',
  author_name: userText.split('\n')[0] || '',
  author_handle: handleMatch ? handleMatch[1] : '',
  tweet_text: tweetText,
  raw_text: textOf(article),
  created_at: time ? (time.getAttribute('datetime') || '') : '',
  links: Array.from(new Set(links)).filter(h => !h.includes('/analytics'))
};
if (item.status_id) {
  if (!window.__tweetkbSeen[item.status_id]) window.__tweetkbOrder.push(item.status_id);
  window.__tweetkbSeen[item.status_id] = item;
}
  });
  return JSON.stringify(window.__tweetkbOrder.map(id => window.__tweetkbSeen[id]).filter(Boolean));
})()
"""


def browser_script_body(
    limit: int | None,
    batch_size: int,
    wait_seconds: float,
    existing_tab: bool,
    extractor_js: str,
    all_bookmarks: bool = False,
    known_status_ids: set[str] | None = None,
    stop_at_existing: bool = True,
) -> str:
    target_limit = "None" if all_bookmarks else str(int(limit or 100))
    max_batches = 5000 if all_bookmarks else 200
    stagnant_limit = 10 if all_bookmarks else 5
    known_ids_literal = repr(sorted(known_status_ids or set()))
    stop_existing_enabled = bool(all_bookmarks and stop_at_existing)
    return textwrap.dedent(
        f"""
        import json, time
        from urllib.parse import urlparse
        def is_bookmarks_url(url):
            parsed = urlparse(url or "")
            host = (parsed.hostname or "").lower()
            return (
                host in ("x.com", "www.x.com", "twitter.com", "www.twitter.com")
                and parsed.path.rstrip("/") in ("/i/history", "/i/bookmarks")
            )

        def attach_existing_bookmarks_tab():
            targets = cdp("Target.getTargets").get("targetInfos", [])
            pages = [t for t in targets if t.get("type") == "page"]
            bookmarks = [
                t for t in pages
                if is_bookmarks_url(t.get("url", ""))
            ]
            if bookmarks:
                return cdp("Target.attachToTarget", targetId=bookmarks[0]["targetId"], flatten=True)["sessionId"]
            return {{
                "total_targets": len(targets),
                "pages": [dict(title=p.get("title", ""), url=p.get("url", "")) for p in pages[:20]],
            }}

        target_session = None
        if {bool(existing_tab)!r}:
            attached = attach_existing_bookmarks_tab()
            target_session = attached if isinstance(attached, str) else None
            if not target_session:
                total_targets = attached.get("total_targets", 0) if isinstance(attached, dict) else 0
                print("TWEETKB_JSON=" + json.dumps({{
                    "needs_bookmarks_tab": True,
                    "debug_targets_empty": total_targets == 0,
                    "message": "CDP sees no Chrome targets" if total_targets == 0 else "CDP cannot see an x.com/i/history tab",
                    "pages": attached.get("pages", []) if isinstance(attached, dict) else [],
                }}))
                raise SystemExit(0)
        else:
            new_tab({BOOKMARKS_URL!r})
            wait_for_load(20)
        time.sleep(2)
        def eval_in_tab(expression):
            if target_session:
                result = cdp("Runtime.evaluate", session_id=target_session, expression=expression, returnByValue=True, awaitPromise=True)
                return result.get("result", {{}}).get("value")
            return js(expression)

        info_raw = eval_in_tab("JSON.stringify({{url:location.href,title:document.title}})")
        info = json.loads(info_raw or "{{}}")
        if "login" in info.get("url", "").lower() or "flow/login" in info.get("url", ""):
            print("TWEETKB_JSON=" + json.dumps({{"login_required": True, "url": info.get("url")}}))
        else:
            if not is_bookmarks_url(info.get("url", "")):
                print("TWEETKB_JSON=" + json.dumps({{
                    "needs_bookmarks_tab": True,
                    "wrong_tab": True,
                    "message": "Browser is on " + (info.get("url") or "an unknown page") + "; open https://x.com/i/history and select Bookmarks.",
                }}))
                raise SystemExit(0)
            guard_raw = eval_in_tab({BOOKMARKS_TAB_GUARD_JS!r})
            try:
                guard = json.loads(guard_raw or "{{}}")
            except (json.JSONDecodeError, TypeError):
                guard = {{}}
            if not (
                (guard.get("bookmarks_tab") and guard.get("bookmarks_selected"))
                or (info.get("url") or "").rstrip("/").endswith("/i/bookmarks")
            ):
                print("TWEETKB_JSON=" + json.dumps({{
                    "needs_bookmarks_tab": True,
                    "wrong_tab": True,
                    "message": "X History is showing " + (guard.get("selected_label") or "another tab") + "; switch to Bookmarks and rerun collect.",
                }}))
                raise SystemExit(0)
            eval_in_tab("window.__tweetkbSeen = {{}}; window.__tweetkbOrder = []; window.scrollTo(0, 0)")
            seen = {{}}
            batches = 0
            stagnant = 0
            existing_stagnant = 0
            previous_new_count = 0
            metrics = {{}}
            stop_reason = "max_batches"
            at_bottom = False
            target_limit = {target_limit}
            known_status_ids = set({known_ids_literal})
            wall_text = str(eval_in_tab("document.body ? document.body.innerText : ''")).lower()
            if any(marker in wall_text for marker in ("looks like it might be automated", "you are rate limited", "sorry, you are rate limited", "rate limit exceeded")):
                print("TWEETKB_JSON=" + json.dumps({{"items": [], "batches": 0, "scan_complete": False, "rate_limited": True}}))
                raise SystemExit(0)
            while batches < {max_batches} and stagnant < {stagnant_limit}:
                raw = eval_in_tab({extractor_js!r})
                items = json.loads(raw or "[]")
                if not isinstance(items, list):
                    items = []
                before = len(seen)
                for item in items:
                    if item.get("status_id"):
                        seen[item["status_id"]] = item
                batches += 1
                if len(seen) == before:
                    stagnant += 1
                    wall_text = str(eval_in_tab("document.body ? document.body.innerText : ''")).lower()
                    if any(marker in wall_text for marker in ("looks like it might be automated", "you are rate limited", "sorry, you are rate limited", "rate limit exceeded")):
                        stop_reason = "rate_limited"
                        break
                else:
                    stagnant = 0
                new_count = sum(1 for status_id in seen if status_id not in known_status_ids)
                if {stop_existing_enabled!r} and len(seen) > 0 and new_count == previous_new_count:
                    existing_stagnant += 1
                else:
                    existing_stagnant = 0
                metrics_raw = eval_in_tab("JSON.stringify({{scroll_y: Math.round(window.scrollY), page_height: document.documentElement.scrollHeight, visible_articles: document.querySelectorAll('article').length}})")
                metrics = json.loads(metrics_raw or "{{}}")
                if not isinstance(metrics, dict):
                    metrics = {{}}
                print(
                    "tweetkb progress: seen={{}} new={{}} batches={{}} scroll_y={{}} page_height={{}} visible_articles={{}}".format(
                        len(seen),
                        new_count,
                        batches,
                        metrics.get("scroll_y", 0),
                        metrics.get("page_height", 0),
                        metrics.get("visible_articles", 0),
                    ),
                    flush=True,
                )
                if target_limit is not None and len(seen) >= target_limit:
                    stop_reason = "limit"
                    break
                if existing_stagnant >= 5:
                    stop_reason = "known_streak"
                    break
                previous_new_count = new_count
                eval_in_tab("window.scrollBy(0, " + str({int(batch_size) * 220}) + ")")
                time.sleep({float(wait_seconds)})
            if stop_reason == "max_batches" and batches < {max_batches}:
                at_bottom_raw = eval_in_tab(
                    "(() => {{ const scrollers = [document.scrollingElement, document.querySelector('[data-testid=\\\"primaryColumn\\\"]')] "
                    ".filter((node) => node && node.scrollHeight > node.clientHeight + 8); "
                    "if (scrollers.some((node) => node.scrollTop + node.clientHeight >= node.scrollHeight - 12)) return true; "
                    "const height = Math.max(document.documentElement.scrollHeight || 0, (document.body && document.body.scrollHeight) || 0); "
                    "return (window.scrollY || window.pageYOffset || 0) + window.innerHeight >= height - 12; }})()"
                )
                at_bottom = (
                    at_bottom_raw
                    if isinstance(at_bottom_raw, bool)
                    else str(at_bottom_raw or "").strip().lower() == "true"
                )
                if at_bottom:
                    stop_reason = "end_of_feed"
            items = list(seen.values())
            if target_limit is not None:
                items = items[:target_limit]
            metrics["at_bottom"] = bool(at_bottom)
            print("TWEETKB_JSON=" + json.dumps({{"items": items, "batches": batches, "stop_reason": stop_reason, "scan_complete": stop_reason == "end_of_feed", "at_bottom": bool(at_bottom), "metrics": metrics}}))
        """
    )
