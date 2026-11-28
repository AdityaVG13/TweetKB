from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .browser_js import browser_script, extractor_js
from .chrome_debug import (
    DEFAULT_BROWSER_APP,
    DEFAULT_BROWSER_DEBUG_PORT,
    DEFAULT_BROWSER_PROFILE,
    _apple_events_javascript_available,
    find_normal_chrome_cdp_ws,
    resolve_harness_profile,
    start_normal_chrome_debug,
)
from .chrome_session import (
    BOOKMARKS_TAB_GUARD_JS,
    BOOKMARKS_URL,
    bookmarks_tab_ready,
    is_collection_url,
)
from .db import Store
from .util import extract_status_id


def _js_truth(value: Any) -> bool:
    """AppleScript JavaScript returns strings such as 'true'/'false'."""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"true", "1", "yes"}


MIN_HARNESS_VERSION = (0, 1, 0)


def probe_harness_version(executable: str = "browser-harness") -> tuple[int, ...] | None:
    """Parse `browser-harness --version`; None when it cannot run or parse."""
    try:
        proc = subprocess.run(
            [executable, "--version"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", proc.stdout + proc.stderr)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def harness_stale(version: tuple[int, ...] | None) -> bool:
    """True when a detected version predates the floor we collect against."""
    return version is not None and tuple(version) < MIN_HARNESS_VERSION


@dataclass
class CollectResult:
    saved: int
    seen: int
    batches: int
    changed: int = 0
    unchanged: int = 0
    login_required: bool = False
    needs_bookmarks_tab: bool = False
    debug_targets_empty: bool = False
    message: str = ""
    scroll_y: int = 0
    page_height: int = 0
    visible_articles: int = 0
    at_bottom: bool = False
    stop_reason: str = ""
    scan_complete: bool = False
    reconciled: bool = False
    inactive: int = 0
    wrong_tab: bool = False
    rate_limited: bool = False


class BrowserHarnessCollector:
    def __init__(
        self,
        store: Store,
        executable: str = "browser-harness",
        browser_app: str = DEFAULT_BROWSER_APP,
        browser_profile: Path = DEFAULT_BROWSER_PROFILE,
        debug_port: int = DEFAULT_BROWSER_DEBUG_PORT,
        allow_chrome_restart: bool = False,
    ):
        self.store = store
        self.executable = executable
        self.browser_app = browser_app
        self.browser_profile = browser_profile
        self.debug_port = debug_port
        self.allow_chrome_restart = allow_chrome_restart

    def ensure_available(self) -> None:
        if not shutil.which(self.executable):
            raise RuntimeError("browser-harness executable was not found on PATH")

    def harness_version(self) -> tuple[int, ...] | None:
        return probe_harness_version(self.executable)

    def ensure_managed_local_ready(self, url: str = BOOKMARKS_URL) -> None:
        self.ensure_available()
        resolve_harness_profile()
        version = self.harness_version()
        if version is not None and harness_stale(version):
            print(
                f"browser-harness {'.'.join(map(str, version))} predates "
                f"{'.'.join(map(str, MIN_HARNESS_VERSION))}; upgrade for current collect behavior.",
                flush=True,
            )
        proc = subprocess.run(
            [self.executable, "--launch-local", url],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip()
            raise RuntimeError(f"browser-harness could not launch managed Chrome: {detail}")

    def open_login(self, normal_chrome: bool = False) -> None:
        self.ensure_available()
        if normal_chrome:
            subprocess.run(["open", "-a", self.browser_app, BOOKMARKS_URL], check=True)
        else:
            subprocess.run([self.executable, "--launch-local", BOOKMARKS_URL], check=True)

    def start_normal_chrome_debug(self, open_bookmarks: bool = True) -> None:
        start_normal_chrome_debug(
            open_bookmarks=open_bookmarks,
            browser_app=self.browser_app,
            browser_profile=self.browser_profile,
            debug_port=self.debug_port,
        )

    def collect(
        self,
        limit: int | None = 100,
        batch_size: int = 20,
        wait_seconds: float = 1.5,
        existing_tab: bool = False,
        normal_chrome: bool = False,
        apple_events: bool = False,
        headless: bool = False,
        all_bookmarks: bool = False,
        stop_at_existing: bool = True,
        known_streak: int = 8,
        reconcile: bool = False,
    ) -> CollectResult:
        if reconcile and not (all_bookmarks and not stop_at_existing):
            raise ValueError("reconcile requires all_bookmarks=True and stop_at_existing=False")
        if not apple_events and not headless:
            self.ensure_available()
        known_status_ids = self._known_status_ids() if stop_at_existing else set()
        if headless:
            from .headless import collect_headless

            payload = collect_headless(
                extractor_js(),
                browser_app=self.browser_app,
                profile_root=self.browser_profile,
                clone_dir=self.store.path.parent / "chrome-profile",
                limit=limit,
                batch_size=batch_size,
                wait_seconds=wait_seconds,
                all_bookmarks=all_bookmarks,
                known_status_ids=known_status_ids,
                stop_at_existing=stop_at_existing,
                known_streak=known_streak,
            )
            if payload.get("login_required"):
                self.store.log_event("collect_login_required", "X login required", payload)
                return CollectResult(saved=0, seen=0, batches=0, login_required=True)
            if payload.get("needs_bookmarks_tab"):
                self.store.log_event("collect_needs_bookmarks_tab", "Bookmarks tab required", payload)
                return CollectResult(
                    saved=0,
                    seen=0,
                    batches=0,
                    needs_bookmarks_tab=True,
                    wrong_tab=bool(payload.get("wrong_tab")),
                    message=payload.get("message", ""),
                )
            payload = self._apply_limit(payload, limit, all_bookmarks)
            return self._save_payload(payload, reconcile=reconcile)
        if apple_events:
            payload = self._collect_with_apple_events(
                limit=limit,
                batch_size=batch_size,
                wait_seconds=wait_seconds,
                all_bookmarks=all_bookmarks,
                known_status_ids=known_status_ids,
                stop_at_existing=stop_at_existing,
                known_streak=known_streak,
            )
            return self._finish_apple_events_payload(payload, limit, all_bookmarks, reconcile)
        if not normal_chrome:
            self.ensure_managed_local_ready()
        script = browser_script(
            limit=limit,
            batch_size=batch_size,
            wait_seconds=wait_seconds,
            existing_tab=existing_tab,
            all_bookmarks=all_bookmarks,
            known_status_ids=known_status_ids,
            stop_at_existing=stop_at_existing,
        )
        env = os.environ.copy()
        if normal_chrome and "BU_CDP_WS" not in env:
            try:
                env["BU_CDP_WS"] = find_normal_chrome_cdp_ws(
                    profile_root=self.browser_profile,
                    debug_port=self.debug_port,
                    browser_app=self.browser_app,
                    auto_start_debug=self.allow_chrome_restart,
                )
            except RuntimeError as exc:
                if _apple_events_javascript_available(self.browser_app):
                    print(
                        f"normal-chrome: CDP unavailable ({exc}); falling back to Apple Events.",
                        flush=True,
                    )
                    payload = self._collect_with_apple_events(
                        limit=limit,
                        batch_size=batch_size,
                        wait_seconds=wait_seconds,
                        all_bookmarks=all_bookmarks,
                        known_status_ids=known_status_ids,
                        stop_at_existing=stop_at_existing,
                        known_streak=known_streak,
                    )
                    return self._finish_apple_events_payload(payload, limit, all_bookmarks, reconcile)
                if self.allow_chrome_restart:
                    raise
                raise RuntimeError(
                    f"{exc}\nNormal Chrome was not restarted. Rerun with "
                    "--allow-chrome-restart to let TweetKB close and reopen Chrome "
                    "with remote debugging, or run `tweetkb chrome-debug`."
                ) from exc
        proc = self._run_browser_harness_script(script, env)
        if proc.returncode != 0:
            raise RuntimeError(f"browser-harness failed: {proc.stderr.strip() or proc.stdout.strip()}")
        payload = self._parse_payload(proc.stdout)
        if payload.get("login_required"):
            self.store.log_event("collect_login_required", "X login required", payload)
            return CollectResult(saved=0, seen=0, batches=0, login_required=True)
        if payload.get("needs_bookmarks_tab"):
            self.store.log_event("collect_needs_bookmarks_tab", "Open X bookmarks tab required", payload)
            return CollectResult(
                saved=0,
                seen=0,
                batches=0,
                needs_bookmarks_tab=True,
                debug_targets_empty=bool(payload.get("debug_targets_empty")),
                wrong_tab=bool(payload.get("wrong_tab")),
                message=payload.get("message", ""),
            )

        return self._save_payload(payload, reconcile=reconcile)

    def _finish_apple_events_payload(
        self,
        payload: dict[str, Any],
        limit: int | None,
        all_bookmarks: bool,
        reconcile: bool,
    ) -> CollectResult:
        if payload.get("login_required"):
            self.store.log_event("collect_login_required", "X login required", payload)
            return CollectResult(saved=0, seen=0, batches=0, login_required=True)
        if payload.get("needs_bookmarks_tab"):
            self.store.log_event("collect_needs_bookmarks_tab", "Bookmarks tab required", payload)
            return CollectResult(
                saved=0,
                seen=0,
                batches=0,
                needs_bookmarks_tab=True,
                wrong_tab=bool(payload.get("wrong_tab")),
                message=payload.get("message", ""),
            )
        payload = self._apply_limit(payload, limit, all_bookmarks)
        return self._save_payload(payload, reconcile=reconcile)

    def _known_status_ids(self) -> set[str]:
        return self.store.known_status_ids()

    def _apply_limit(self, payload: dict[str, Any], limit: int | None, all_bookmarks: bool) -> dict[str, Any]:
        if all_bookmarks or limit is None:
            return payload
        items = payload.get("items")
        if isinstance(items, list):
            payload = dict(payload)
            payload["items"] = items[: int(limit)]
        return payload

    def _save_payload(self, payload: dict[str, Any], reconcile: bool = False) -> CollectResult:
        saved = 0
        changed = 0
        unchanged = 0
        status_ids: list[str] = []
        captured_at_base = datetime.now(timezone.utc)
        raw_items = payload.get("items")
        items = raw_items if isinstance(raw_items, list) else []
        with self.store.transaction():
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                item.setdefault("captured_at", (captured_at_base - timedelta(microseconds=index)).isoformat())
                upserted = self.store.upsert_bookmark_with_status(item)
                bookmark_id = upserted[0] if upserted else None
                status_id = item.get("status_id") or extract_status_id(item.get("status_url"))
                if status_id:
                    status_ids.append(status_id)
                if bookmark_id:
                    saved += 1
                    if upserted and upserted[1]:
                        changed += 1
                    else:
                        unchanged += 1
            seen_at = captured_at_base.isoformat()
            seen_count = self.store.mark_seen(status_ids, seen_at)
            at_bottom = _js_truth(payload.get("at_bottom", False))
            stop_reason = str(payload.get("stop_reason") or "")
            scan_complete = (
                _js_truth(payload.get("scan_complete"))
                and at_bottom
                and stop_reason == "end_of_feed"
            )
            inactive = 0
            reconciled = False
            if reconcile and scan_complete and status_ids:
                inactive = self.store.reconcile_active(status_ids, seen_at)
                reconciled = True
            elif reconcile:
                self.store.log_event(
                    "collect_reconcile_skipped",
                    "Full bookmark scan did not finish; active rows were not retired",
                    {
                        "scan_complete": scan_complete,
                        "at_bottom": at_bottom,
                        "stop_reason": stop_reason,
                        "seen": seen_count,
                    },
                )
            self.store.log_event(
                "collect",
                f"Collected {saved} bookmarks",
                {
                    "seen": len(status_ids),
                    "changed": changed,
                    "unchanged": unchanged,
                    "batches": payload.get("batches", 0),
                    "scroll_y": payload.get("scroll_y", 0),
                    "page_height": payload.get("page_height", 0),
                    "visible_articles": payload.get("visible_articles", 0),
                    "at_bottom": at_bottom,
                    "stop_reason": stop_reason,
                    "scan_complete": scan_complete,
                    "reconciled": reconciled,
                    "inactive": inactive,
                },
            )
        return CollectResult(
            saved=saved,
            seen=len(status_ids),
            changed=changed,
            unchanged=unchanged,
            batches=int(payload.get("batches", 0)),
            scroll_y=int(payload.get("scroll_y", 0) or 0),
            page_height=int(payload.get("page_height", 0) or 0),
            visible_articles=int(payload.get("visible_articles", 0) or 0),
            at_bottom=at_bottom,
            stop_reason=stop_reason,
            scan_complete=scan_complete,
            reconciled=reconciled,
            inactive=inactive,
            rate_limited=_js_truth(payload.get("rate_limited")),
        )

    def _run_browser_harness_script(self, script: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        proc = subprocess.Popen(
            [self.executable],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []

        def read_stream(stream, sink: list[str], echo_progress: bool = False) -> None:
            for line in stream:
                sink.append(line)
                if echo_progress and line.startswith("tweetkb progress:"):
                    print(line, end="", flush=True)

        assert proc.stdout is not None
        assert proc.stderr is not None
        stdout_thread = threading.Thread(target=read_stream, args=(proc.stdout, stdout_lines, True), daemon=True)
        stderr_thread = threading.Thread(target=read_stream, args=(proc.stderr, stderr_lines, False), daemon=True)
        stdout_thread.start()
        stderr_thread.start()
        try:
            assert proc.stdin is not None
            proc.stdin.write(script)
            proc.stdin.close()
            returncode = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            raise
        finally:
            stdout_thread.join(timeout=1)
            stderr_thread.join(timeout=1)
        return subprocess.CompletedProcess(
            args=[self.executable],
            returncode=returncode,
            stdout="".join(stdout_lines),
            stderr="".join(stderr_lines),
        )

    def _collect_with_apple_events(
        self,
        limit: int | None,
        batch_size: int,
        wait_seconds: float,
        all_bookmarks: bool = False,
        known_status_ids: set[str] | None = None,
        stop_at_existing: bool = True,
        known_streak: int = 8,
    ) -> dict[str, Any]:
        from .chrome_session import ChromeSessionError, ensure_bookmarks_tab, eval_js

        try:
            tab = ensure_bookmarks_tab(self.browser_app)
        except ChromeSessionError as exc:
            raise RuntimeError(str(exc)) from exc
        known_json = json.dumps({status_id: True for status_id in sorted(known_status_ids or set())})
        reset_js = (
            "if (window.__tweetkbRunner) window.__tweetkbRunner.running = false; "
            "window.__tweetkbSeen = {}; window.__tweetkbOrder = []; window.__tweetkbCursor = 0; "
            f"window.__tweetkbKnown = {known_json}; window.scrollTo(0, 0)"
        )
        try:
            page_url = eval_js(self.browser_app, tab, "location.href")
        except ChromeSessionError as exc:
            raise RuntimeError(str(exc)) from exc
        if "flow/login" in page_url:
            return {"login_required": True, "url": page_url, "items": [], "batches": 0}
        if not is_collection_url(page_url):
            return {
                "needs_bookmarks_tab": True,
                "wrong_tab": True,
                "message": f"Chrome is on {page_url or 'an unknown page'}; open https://x.com/i/history and select Bookmarks.",
                "items": [],
                "batches": 0,
            }
        try:
            guard = json.loads(eval_js(self.browser_app, tab, BOOKMARKS_TAB_GUARD_JS) or "{}")
        except (ChromeSessionError, json.JSONDecodeError, TypeError):
            guard = {}
        if not bookmarks_tab_ready(guard):
            return {
                "needs_bookmarks_tab": True,
                "wrong_tab": True,
                "message": (
                    f"X History is showing {guard.get('selected_label') or 'another tab'}; "
                    "switch to Bookmarks and rerun collect."
                ),
                "items": [],
                "batches": 0,
            }
        eval_js(self.browser_app, tab, reset_js)
        target = None if all_bookmarks else int(limit or 100)
        known = known_status_ids or set()
        if all_bookmarks:
            runner_payload = self._collect_apple_events_runner(
                tab,
                known=known,
                known_streak=known_streak,
                stop_at_existing=stop_at_existing,
                target=target,
            )
            if runner_payload is not None:
                return runner_payload
        return self._collect_apple_events_ticked(
            tab,
            extractor_js=extractor_js(),
            known=known,
            known_streak=known_streak,
            stop_at_existing=stop_at_existing,
            target=target,
            wait_seconds=wait_seconds,
            all_bookmarks=all_bookmarks,
        )

    def _collect_apple_events_runner(
        self,
        tab,
        *,
        known: set[str],
        known_streak: int,
        stop_at_existing: bool,
        target: int | None,
    ) -> dict[str, Any] | None:
        from .chrome_session import ChromeSessionError, eval_js
        from .collect_runner import RUNNER_JS, SNAPSHOT_JS, STOP_JS, parse_snapshot, poll_seconds
        from .collect_stop import decide_scroll_stop, merge_batch

        try:
            started = eval_js(self.browser_app, tab, RUNNER_JS)
        except ChromeSessionError:
            return None
        if started not in {"started", "already"}:
            return None
        print(
            "collect: in-page scroller started. Python only polls every few seconds.",
            file=sys.stderr,
            flush=True,
        )
        order: list[str] = []
        collected: dict[str, dict[str, Any]] = {}
        empty_polls = 0
        added_last = 0
        batches = 0
        stop_reason = "max_polls"
        last_snap: dict[str, Any] = {}
        try:
            while batches < 400:
                time.sleep(poll_seconds(added=added_last, empty_polls=empty_polls))
                raw = eval_js(self.browser_app, tab, SNAPSHOT_JS)
                snap = parse_snapshot(raw)
                last_snap = snap
                if snap["rate_limited"]:
                    stop_reason = "rate_limited"
                    print(
                        "collect: X showed a rate-limit wall. Stopping. Local saves so far are kept. Wait and rerun collect.",
                        file=sys.stderr,
                        flush=True,
                    )
                    break
                if not snap["ok"]:
                    stop_reason = "page_error"
                    if order:
                        break
                    return None
                order, collected, added = merge_batch(order, collected, snap["items"])
                added_last = added
                batches += 1
                if added == 0:
                    empty_polls += 1
                else:
                    empty_polls = 0
                    self._save_payload(
                        {"items": [collected[status_id] for status_id in order[-added:]], "batches": batches}
                    )
                new_count = sum(1 for status_id in order if status_id not in known)
                decision = decide_scroll_stop(
                    order,
                    known,
                    empty_scrolls=empty_polls,
                    empty_scroll_limit=4,
                    known_streak=known_streak,
                    limit=target,
                    stop_at_existing=stop_at_existing,
                )
                print(
                    f"tweetkb progress: seen={len(order)} new={new_count} added={added} polls={batches} "
                    f"page_total={snap.get('total', 0)} stop={decision.reason}",
                    file=sys.stderr,
                    flush=True,
                )
                if decision.stop:
                    if decision.reason == "end_of_feed" and not snap.get("at_bottom"):
                        print(
                            "collect: feed stopped growing but the page is not at the bottom; continuing.",
                            file=sys.stderr,
                            flush=True,
                        )
                        empty_polls = 0
                    else:
                        stop_reason = decision.reason
                        break
        finally:
            try:
                eval_js(self.browser_app, tab, STOP_JS)
            except ChromeSessionError:
                pass

        # SNAPSHOT_JS advances a cursor 80 rows at a time. Stop the scroller,
        # then drain anything the fast in-page runner collected after the last
        # poll. Otherwise at-bottom proof could reconcile unseen rows inactive.
        drained = False
        try:
            for _ in range(1000):
                snap = parse_snapshot(eval_js(self.browser_app, tab, SNAPSHOT_JS))
                if not snap.get("ok"):
                    break
                if not snap.get("items"):
                    drained = True
                    break
                order, collected, added = merge_batch(order, collected, snap["items"])
                if added:
                    self._save_payload(
                        {"items": [collected[status_id] for status_id in order[-added:]], "batches": batches}
                    )
        except ChromeSessionError:
            drained = False
        return {
            "items": [collected[status_id] for status_id in order],
            "batches": batches,
            "stop_reason": stop_reason,
            "scan_complete": (
                stop_reason == "end_of_feed" and drained and bool(last_snap.get("at_bottom"))
            ),
            "at_bottom": bool(last_snap.get("at_bottom")),
            "scroll_y": int(last_snap.get("scroll_y") or 0),
            "page_height": int(last_snap.get("scroll_height") or 0),
            "visible_articles": int(last_snap.get("visible_articles") or 0),
        }

    def _collect_apple_events_ticked(
        self,
        tab,
        *,
        extractor_js: str,
        known: set[str],
        known_streak: int,
        stop_at_existing: bool,
        target: int | None,
        wait_seconds: float,
        all_bookmarks: bool,
    ) -> dict[str, Any]:
        from .chrome_session import eval_js
        from .collect_pace import sleep_seconds
        from .collect_stop import decide_scroll_stop, merge_batch

        max_batches = 5000 if all_bookmarks else 200
        stagnant = 0
        batches = 0
        stop_reason = "max_batches"
        order: list[str] = []
        collected: dict[str, dict[str, Any]] = {}
        metrics: dict[str, Any] = {}
        at_bottom_seen = False
        while batches < max_batches:
            raw = eval_js(self.browser_app, tab, extractor_js)
            try:
                batch_items = json.loads(raw or "[]")
            except json.JSONDecodeError:
                batch_items = []
            if not isinstance(batch_items, list):
                batch_items = []
            batches += 1
            order, collected, added = merge_batch(order, collected, batch_items)
            if added == 0:
                stagnant += 1
            else:
                stagnant = 0
                self._save_payload({"items": [collected[status_id] for status_id in order[-added:]], "batches": batches})
            decision = decide_scroll_stop(
                order,
                known,
                empty_scrolls=stagnant,
                known_streak=known_streak,
                limit=target,
                stop_at_existing=stop_at_existing,
            )
            print(
                f"tweetkb progress: seen={len(order)} new={sum(1 for status_id in order if status_id not in known)} "
                f"added={added} batches={batches} stop={decision.reason}",
                file=sys.stderr,
                flush=True,
            )
            if decision.stop:
                if decision.reason == "end_of_feed":
                    at_bottom = _js_truth(
                        eval_js(
                            self.browser_app,
                            tab,
                            """(() => {
  const scrollers = [document.scrollingElement, document.querySelector('[data-testid="primaryColumn"]')]
    .filter((node) => node && node.scrollHeight > node.clientHeight + 8);
  if (scrollers.some((node) => node.scrollTop + node.clientHeight >= node.scrollHeight - 12)) return true;
  const height = Math.max(document.documentElement.scrollHeight || 0, (document.body && document.body.scrollHeight) || 0);
  return (window.scrollY || window.pageYOffset || 0) + window.innerHeight >= height - 12;
})()""",
                        )
                    )
                    if not at_bottom:
                        stagnant = 0
                    else:
                        # One last read after the bottom proof catches rows
                        # that lazy-load after the previous poll. Only declare
                        # the scan complete when that read adds nothing.
                        time.sleep(sleep_seconds(wait_seconds, batches, all_bookmarks=all_bookmarks))
                        raw = eval_js(self.browser_app, tab, extractor_js)
                        final_ok = True
                        try:
                            final_items = json.loads(raw or "[]")
                        except json.JSONDecodeError:
                            final_items = []
                            final_ok = False
                        if not isinstance(final_items, list):
                            final_items = []
                            final_ok = False
                        order, collected, added = merge_batch(order, collected, final_items)
                        if added:
                            stagnant = 0
                            self._save_payload(
                                {"items": [collected[status_id] for status_id in order[-added:]], "batches": batches}
                            )
                            continue
                        if not final_ok:
                            stop_reason = "page_error"
                            break
                        at_bottom_seen = True
                        stop_reason = decision.reason
                        break
                else:
                    stop_reason = decision.reason
                    break
            eval_js(
                self.browser_app,
                tab,
                """(() => {
  const articles = document.querySelectorAll('article');
  const last = articles[articles.length - 1];
  if (last) last.scrollIntoView({block: 'end', inline: 'nearest'});
  const col = document.querySelector('[data-testid="primaryColumn"]') || document.scrollingElement;
  if (col && col !== last) col.scrollBy(0, 1400);
  return articles.length;
})()""",
            )
            time.sleep(sleep_seconds(wait_seconds, batches, all_bookmarks=all_bookmarks))
        return {
            "items": [collected[status_id] for status_id in order],
            "batches": batches,
            "stop_reason": stop_reason,
            "at_bottom": at_bottom_seen,
            "scan_complete": stop_reason == "end_of_feed" and at_bottom_seen,
            **metrics,
        }

    def _parse_payload(self, stdout: str) -> dict[str, Any]:
        for line in reversed(stdout.splitlines()):
            if line.startswith("TWEETKB_JSON="):
                payload = json.loads(line.removeprefix("TWEETKB_JSON="))
                metrics = payload.pop("metrics", None)
                if isinstance(metrics, dict):
                    payload.update(metrics)
                return payload
        raise RuntimeError(f"No TWEETKB_JSON payload found in browser-harness output: {stdout[-1000:]}")
