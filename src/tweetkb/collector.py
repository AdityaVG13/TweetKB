from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .checkpoint import Checkpoint
from .chrome_session import BOOKMARKS_TAB_GUARD_JS, bookmarks_tab_ready, is_collection_url
from .db import Store
from .util import extract_status_id

BOOKMARKS_URL = "https://x.com/i/history"
DEFAULT_BROWSER_APP = os.environ.get("TWEETKB_BROWSER_APP", "Google Chrome")
DEFAULT_BROWSER_PROFILE = Path(
    os.environ.get("TWEETKB_BROWSER_PROFILE", str(Path.home() / "Library/Application Support/Google/Chrome"))
)
DEFAULT_BROWSER_DEBUG_PORT = int(os.environ.get("TWEETKB_BROWSER_DEBUG_PORT", "9222"))
BROWSER_HARNESS_PROFILE = Path.home() / ".browser-harness/chrome-profiles/default"


def _js_truth(value: Any) -> bool:
    """AppleScript JavaScript returns strings such as 'true'/'false'."""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"true", "1", "yes"}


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
        checkpoint: Checkpoint | None = None,
        executable: str = "browser-harness",
        browser_app: str = DEFAULT_BROWSER_APP,
        browser_profile: Path = DEFAULT_BROWSER_PROFILE,
        debug_port: int = DEFAULT_BROWSER_DEBUG_PORT,
        allow_chrome_restart: bool = False,
    ):
        self.store = store
        self.checkpoint = checkpoint or Checkpoint(self.store.path.parent / "checkpoint.json")
        self.executable = executable
        self.browser_app = browser_app
        self.browser_profile = browser_profile
        self.debug_port = debug_port
        self.allow_chrome_restart = allow_chrome_restart

    def ensure_available(self) -> None:
        if not shutil.which(self.executable):
            raise RuntimeError("browser-harness executable was not found on PATH")

    def ensure_managed_local_ready(self, url: str = BOOKMARKS_URL) -> None:
        self.ensure_available()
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
                self._extractor_js(),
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
        script = self._browser_script(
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
        try:
            rows = self.store.conn.execute(
                "SELECT status_id FROM bookmarks WHERE is_deleted = 0 AND is_active = 1"
            ).fetchall()
        except Exception:
            return set()
        return {str(row["status_id"]) for row in rows if row["status_id"]}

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
        self.checkpoint.add_seen(status_ids)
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
        from .chrome_session import BOOKMARKS_TAB_GUARD_JS, ChromeSessionError, ensure_bookmarks_tab, eval_js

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
            extractor_js=self._extractor_js(),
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

    def _browser_script(
        self,
        limit: int | None,
        batch_size: int,
        wait_seconds: float,
        existing_tab: bool,
        all_bookmarks: bool = False,
        known_status_ids: set[str] | None = None,
        stop_at_existing: bool = True,
    ) -> str:
        extractor_js = self._extractor_js()
        return textwrap.dedent(
            """
@@SCRIPT_BODY@@
            """
        ).replace(
            "@@SCRIPT_BODY@@",
            self._browser_script_body(
                limit,
                batch_size,
                wait_seconds,
                existing_tab,
                extractor_js,
                all_bookmarks,
                known_status_ids or set(),
                stop_at_existing,
            ),
        )

    def _extractor_js(self) -> str:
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

    def _browser_script_body(
        self,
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


def find_normal_chrome_cdp_ws(
    profile_root: Path = DEFAULT_BROWSER_PROFILE,
    debug_port: int = DEFAULT_BROWSER_DEBUG_PORT,
    browser_app: str = DEFAULT_BROWSER_APP,
    auto_start_debug: bool = False,
) -> str:
    fixed_ws = find_cdp_ws_on_port(debug_port)
    if fixed_ws:
        return fixed_ws
    if auto_start_debug and not normal_chrome_has_debugging_flag(browser_app):
        print("normal-chrome: restarting Chrome with remote debugging and opening X bookmarks...", flush=True)
        start_normal_chrome_debug(
            open_bookmarks=True,
            browser_app=browser_app,
            browser_profile=profile_root,
            debug_port=debug_port,
        )
        ws = wait_for_normal_chrome_cdp_ws(profile_root, debug_port)
        if ws:
            return ws
        raise RuntimeError(
            "Chrome was restarted with remote debugging, but CDP is not reachable yet. "
            "If Chrome shows an `Allow remote debugging?` prompt, click Allow, then rerun collection."
        )
    port_file = profile_root / "DevToolsActivePort"
    if not port_file.exists():
        if auto_start_debug:
            print("normal-chrome: enabling remote debugging and opening X bookmarks...", flush=True)
            start_normal_chrome_debug(
                open_bookmarks=True,
                browser_app=browser_app,
                browser_profile=profile_root,
                debug_port=debug_port,
            )
            ws = wait_for_normal_chrome_cdp_ws(profile_root, debug_port)
            if ws:
                return ws
            raise RuntimeError(
                "Normal Chrome did not expose DevToolsActivePort. "
                "If Chrome shows an `Allow remote debugging?` prompt, click Allow, then rerun collection."
            )
        raise RuntimeError(
            "Normal Chrome does not expose DevToolsActivePort. Open chrome://inspect/#remote-debugging, "
            "enable remote debugging, click Allow if prompted, then retry."
        )
    lines = [line.strip() for line in port_file.read_text().splitlines() if line.strip()]
    if len(lines) < 2:
        raise RuntimeError(f"Invalid DevToolsActivePort file: {port_file}")
    if not normal_chrome_has_debugging_flag(browser_app):
        if auto_start_debug:
            print("normal-chrome: restarting Chrome with remote debugging and opening X bookmarks...", flush=True)
            start_normal_chrome_debug(
                open_bookmarks=True,
                browser_app=browser_app,
                browser_profile=profile_root,
                debug_port=debug_port,
            )
            ws = wait_for_normal_chrome_cdp_ws(profile_root, debug_port)
            if ws:
                return ws
            raise RuntimeError(
                "Chrome was restarted with remote debugging, but CDP is not reachable yet. "
                "If Chrome shows an `Allow remote debugging?` prompt, click Allow, then rerun collection."
            )
        raise RuntimeError(
            "Normal Chrome is not running with remote debugging. Quit Chrome, then start it with:\n"
            f"open -na '{browser_app}' --args --remote-debugging-port={debug_port} --remote-allow-origins='*'\n"
            "Then open https://x.com/i/history and rerun collection."
        )
    port = int(lines[0])
    if not is_port_open("127.0.0.1", port):
        if auto_start_debug:
            print("normal-chrome: remote debugging port is stale; restarting Chrome debug session...", flush=True)
            start_normal_chrome_debug(
                open_bookmarks=True,
                browser_app=browser_app,
                browser_profile=profile_root,
                debug_port=debug_port,
            )
            ws = wait_for_normal_chrome_cdp_ws(profile_root, debug_port)
            if ws:
                return ws
            raise RuntimeError(
                "Normal Chrome remote debugging is still unreachable. "
                "If Chrome shows an `Allow remote debugging?` prompt, click Allow, then rerun collection."
            )
        raise RuntimeError(
            f"Normal Chrome remote debugging port {port} is stale or closed. Run:\n"
            "uv run tweetkb chrome-debug\n"
            "Then log into X if needed and rerun collection."
        )
    return f"ws://127.0.0.1:{port}{lines[1]}"


def wait_for_normal_chrome_cdp_ws(
    profile_root: Path = DEFAULT_BROWSER_PROFILE,
    debug_port: int = DEFAULT_BROWSER_DEBUG_PORT,
    timeout_seconds: float = 30.0,
) -> str | None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        fixed_ws = find_cdp_ws_on_port(debug_port)
        if fixed_ws:
            return fixed_ws
        port_file = profile_root / "DevToolsActivePort"
        if port_file.exists():
            try:
                lines = [line.strip() for line in port_file.read_text().splitlines() if line.strip()]
                if len(lines) >= 2:
                    port = int(lines[0])
                    if is_port_open("127.0.0.1", port):
                        return f"ws://127.0.0.1:{port}{lines[1]}"
            except (OSError, ValueError):
                pass
        time.sleep(0.5)
    return None


def find_cdp_ws_on_port(port: int) -> str | None:
    if not is_port_open("127.0.0.1", port):
        return None
    try:
        import urllib.request

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.0) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    ws = data.get("webSocketDebuggerUrl")
    return ws if isinstance(ws, str) and ws.startswith("ws://") else None


def normal_chrome_has_debugging_flag(browser_app: str = DEFAULT_BROWSER_APP) -> bool:
    try:
        proc = subprocess.run(
            ["ps", "axo", "command"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        return True
    for line in proc.stdout.splitlines():
        if f"/Applications/{browser_app}.app/Contents/MacOS/" not in line:
            continue
        if ".browser-harness/chrome-profiles" in line:
            continue
        if "--remote-debugging-port" in line:
            return True
    return False


def _apple_events_javascript_available(browser_app: str = DEFAULT_BROWSER_APP) -> bool:
    script = f'tell application {json.dumps(browser_app)} to tell active tab of front window to execute javascript "location.href"'
    proc = subprocess.run(
        ["osascript", "-e", script],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def start_normal_chrome_debug(
    open_bookmarks: bool = True,
    browser_app: str = DEFAULT_BROWSER_APP,
    browser_profile: Path = DEFAULT_BROWSER_PROFILE,
    debug_port: int = DEFAULT_BROWSER_DEBUG_PORT,
) -> None:
    for path in (
        browser_profile / "DevToolsActivePort",
        BROWSER_HARNESS_PROFILE / "DevToolsActivePort",
    ):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
    subprocess.run(
        ["osascript", "-e", f'tell application {json.dumps(browser_app)} to quit'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    subprocess.run(
        [
            "open",
            "-na",
            browser_app,
            "--args",
            f"--remote-debugging-port={debug_port}",
            "--remote-allow-origins=*",
        ],
        check=True,
    )
    if open_bookmarks:
        subprocess.run(
            [
                "osascript",
                "-e",
                f'tell application {json.dumps(browser_app)} to activate',
                "-e",
                f'tell application {json.dumps(browser_app)} to open location "{BOOKMARKS_URL}"',
            ],
            check=False,
        )
