from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

STATUS_RE = re.compile(r"(?:x\.com|twitter\.com)/([^/\s]+)/status/(\d+)")
ANY_STATUS_RE = re.compile(r"/status/(\d+)")


def extract_status_id(url: str | None) -> str | None:
    if not url:
        return None
    match = STATUS_RE.search(url) or ANY_STATUS_RE.search(url)
    if not match:
        return None
    return match.group(2) if len(match.groups()) == 2 else match.group(1)


def normalize_status_url(url: str | None, handle: str | None = None, status_id: str | None = None) -> str | None:
    sid = status_id or extract_status_id(url)
    if not sid:
        return url
    parsed_handle = None
    if url:
        match = STATUS_RE.search(url)
        parsed_handle = match.group(1) if match else None
    clean_handle = (handle or parsed_handle or "i").lstrip("@")
    return f"https://x.com/{clean_handle}/status/{sid}"


# Query parameters that only describe how a visitor arrived, never the target.
TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "ref_url",
    "source",
}


def normalize_link_url(url: str | None) -> str:
    """Strip fragments and known tracking parameters from a destination URL."""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return raw
    if not parsed.scheme or not parsed.netloc:
        return raw
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
        and not key.lower().startswith(("utm_", "ref_", "mc_"))
    ]
    return urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urlencode(query, doseq=True),
            "",
        )
    )


def slugify(value: str, fallback: str = "bookmark") -> str:
    value = value.strip().lower()
    value = re.sub(r"https?://", "", value)
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-")
    return value[:90] or fallback


def stable_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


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


def open_urls(urls: list[str]) -> int:
    """Open urls with the system opener. Rim helper shared by CLI and TUI."""
    if not urls:
        print("no urls to open", file=sys.stderr)
        return 0
    opener = shutil.which("open") or shutil.which("xdg-open")
    if not opener:
        print("no system opener found; install macOS open or xdg-open", file=sys.stderr)
        print("Try: tweetkb search QUERY --json", file=sys.stderr)
        return 1
    for url in urls:
        subprocess.run([opener, url], check=False)
    print(f"opened={len(urls)}", file=sys.stderr)
    return 0


def link_domain(url: str) -> str:
    try:
        # hostname strips userinfo and ports; netloc would leak credentials
        # into categories, filters, and exported rows.
        return (urlparse(url).hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""

