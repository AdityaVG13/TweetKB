from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from urllib.parse import urlparse

BOOKMARKS_URL = "https://x.com/i/history"
COLLECTION_PATHS = ("/i/history", "/i/bookmarks")
BOOKMARKS_TAB_GUARD_JS = r"""
(() => {
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  const labelOf = (tab) => (tab ? (tab.innerText || tab.textContent || '').trim() : '');
  const bookmarksTab = tabs.find(t => /bookmarks/i.test(labelOf(t)));
  const selected = tabs.find(t => t.getAttribute('aria-selected') === 'true');
  return JSON.stringify({
    url: location.href,
    tabs: tabs.map(labelOf),
    bookmarks_tab: !!bookmarksTab,
    bookmarks_selected: !!(bookmarksTab && bookmarksTab.getAttribute('aria-selected') === 'true'),
    selected_label: labelOf(selected),
    articles: document.querySelectorAll('article').length
  });
})()
"""


def bookmarks_tab_ready(guard: dict) -> bool:
    """Fail closed unless the page is the Bookmarks tab.

    History exposes Bookmarks as one of several tabs, so it needs an
    affirmative presence+selection match. The legacy /i/bookmarks page is
    bookmarks-only and has no tab strip; its exact URL is enough.
    """
    if not isinstance(guard, dict):
        return False
    if guard.get("bookmarks_tab") and guard.get("bookmarks_selected"):
        return True
    url = guard.get("url")
    if not isinstance(url, str):
        return False
    return is_collection_url(url) and urlparse(url).path.rstrip("/") == "/i/bookmarks"


def is_collection_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
        return False
    return parsed.path.rstrip("/") in COLLECTION_PATHS


@dataclass(frozen=True)
class ChromeTab:
    window: int
    tab: int
    url: str


class ChromeSessionError(RuntimeError):
    pass


def run_osascript(source: str, timeout: int = 60) -> str:
    proc = subprocess.run(
        ["osascript"],
        input=source,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        timeout=timeout,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        if "Executing JavaScript through AppleScript is turned off" in err:
            raise ChromeSessionError(
                "Chrome blocks Apple Events JavaScript. Enable "
                "View > Developer > Allow JavaScript from Apple Events, then rerun collect."
            )
        raise ChromeSessionError(err or "osascript failed")
    return (proc.stdout or "").strip()


def list_tabs(app: str) -> list[ChromeTab]:
    script = f"""
    tell application {json.dumps(app)}
      set out to ""
      set wi to 0
      repeat with w in windows
        set wi to wi + 1
        set ti to 0
        repeat with t in tabs of w
          set ti to ti + 1
          set out to out & wi & "\\t" & ti & "\\t" & (URL of t) & linefeed
        end repeat
      end repeat
      return out
    end tell
    """
    text = run_osascript(script)
    tabs: list[ChromeTab] = []
    for line in text.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            continue
        tabs.append(ChromeTab(window=int(parts[0]), tab=int(parts[1]), url=parts[2]))
    return tabs


def find_bookmarks_tab(app: str) -> ChromeTab | None:
    tabs = list_tabs(app)
    for tab in tabs:
        if is_collection_url(tab.url) and urlparse(tab.url).path.rstrip("/") == "/i/history":
            return tab
    for tab in tabs:
        if is_collection_url(tab.url):
            return tab
    return None


def ensure_bookmarks_tab(app: str, wait_seconds: float = 2.0) -> ChromeTab:
    existing = find_bookmarks_tab(app)
    if existing:
        return existing
    script = f"""
    tell application {json.dumps(app)}
      open location {json.dumps(BOOKMARKS_URL)}
    end tell
    """
    run_osascript(script)
    deadline = time.time() + 25
    while time.time() < deadline:
        found = find_bookmarks_tab(app)
        if found:
            time.sleep(wait_seconds)
            return found
        time.sleep(0.4)
    raise ChromeSessionError(
        "Could not open X bookmarks in Chrome. Open https://x.com/i/history and rerun collect."
    )


def eval_js(app: str, tab: ChromeTab, expression: str, timeout: int = 60) -> str:
    script = f"""
    tell application {json.dumps(app)}
      tell tab {tab.tab} of window {tab.window}
        execute javascript {json.dumps(expression)}
      end tell
    end tell
    """
    return run_osascript(script, timeout=timeout)
