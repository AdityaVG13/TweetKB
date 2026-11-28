"""Normal-Chrome debug lifecycle: find, wait for, and launch a debuggable Chrome.

The collector orchestrates bookmark collection; this module owns the Chrome
process it collects from: debug ports, CDP endpoints, launch flags, profile
dirs. Nothing here knows about bookmarks.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from .chrome_session import BOOKMARKS_URL

DEFAULT_BROWSER_APP = os.environ.get("TWEETKB_BROWSER_APP", "Google Chrome")
DEFAULT_BROWSER_PROFILE = Path(
    os.environ.get("TWEETKB_BROWSER_PROFILE", str(Path.home() / "Library/Application Support/Google/Chrome"))
)
DEFAULT_BROWSER_DEBUG_PORT = int(os.environ.get("TWEETKB_BROWSER_DEBUG_PORT", "9222"))
BROWSER_HARNESS_PROFILE = Path.home() / ".browser-harness/chrome-profiles/default"

# Profile directories per Chromium browser, per platform, relative to home.
# Any Chromium works: a known name resolves here, anything else needs
# --browser-profile. macOS paths verified against stock installs; Linux and
# Windows follow each vendor's documented user-data location.
CHROMIUM_PROFILE_DIRS: dict[str, dict[str, str]] = {
    "darwin": {
        "Google Chrome": "Library/Application Support/Google/Chrome",
        "Chromium": "Library/Application Support/Chromium",
        "Brave Browser": "Library/Application Support/BraveSoftware/Brave-Browser",
        "Arc": "Library/Application Support/Arc",
        "Microsoft Edge": "Library/Application Support/Microsoft Edge",
        "Vivaldi": "Library/Application Support/Vivaldi",
        "Thorium": "Library/Application Support/Thorium",
    },
    "linux": {
        "Google Chrome": ".config/google-chrome",
        "Chromium": ".config/chromium",
        "Brave Browser": ".config/BraveSoftware/Brave-Browser",
        "Microsoft Edge": ".config/microsoft-edge",
        "Vivaldi": ".config/vivaldi",
        "Thorium": ".config/thorium",
    },
    "win32": {
        "Google Chrome": "AppData/Local/Google/Chrome/User Data",
        "Chromium": "AppData/Local/Chromium/User Data",
        "Brave Browser": "AppData/Local/BraveSoftware/Brave-Browser/User Data",
        "Microsoft Edge": "AppData/Local/Microsoft/Edge/User Data",
        "Vivaldi": "AppData/Local/Vivaldi/User Data",
        "Thorium": "AppData/Local/Thorium/User Data",
    },
}

# Executable names for PATH lookup per browser. macOS .app bundles resolve
# generically (/Applications/<name>.app/Contents/MacOS/<name>), so this only
# lists the names each browser uses on PATH.
CHROMIUM_WHICH_NAMES: dict[str, tuple[str, ...]] = {
    "Google Chrome": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
    "Chromium": ("chromium", "chromium-browser"),
    "Brave Browser": ("brave-browser", "brave"),
    "Arc": ("arc",),
    "Microsoft Edge": ("microsoft-edge", "microsoft-edge-stable"),
    "Vivaldi": ("vivaldi", "vivaldi-stable"),
    "Thorium": ("thorium", "thorium-browser"),
}


def default_profile_for(app: str, *, platform: str | None = None, home: Path | None = None) -> Path | None:
    """Return the stock profile directory for a known Chromium, else None."""
    dirs = CHROMIUM_PROFILE_DIRS.get(platform or sys.platform)
    if not dirs:
        return None
    relative = dirs.get(app)
    if relative is None:
        return None
    return (home or Path.home()) / relative


def find_browser_binary(app: str) -> Path | None:
    """Locate a Chromium executable by PATH names, then macOS bundle."""
    for name in (app, *CHROMIUM_WHICH_NAMES.get(app, ())):
        found = shutil.which(name)
        if found:
            return Path(found)
    bundle = Path(f"/Applications/{app}.app/Contents/MacOS/{app}")
    if bundle.exists():
        return bundle
    return None


def resolve_browser_profile(app: str, explicit: str | Path | None = None, *, home: Path | None = None) -> Path:
    """Resolve which profile directory collection reads session files from.

    Precedence: explicit flag/config value, TWEETKB_BROWSER_PROFILE, then the
    stock location for the browser. Unknown browsers fail here with the fix
    instead of silently reading the wrong profile.
    """
    if explicit:
        return Path(explicit).expanduser()
    if from_env := os.environ.get("TWEETKB_BROWSER_PROFILE"):
        return Path(from_env).expanduser()
    found = default_profile_for(app, home=home)
    if found is not None:
        return found
    raise ValueError(f"Unknown browser {app!r}: pass --browser-profile with the profile directory")


def default_harness_profile() -> Path:
    """Where the managed harness Chrome profile lives.

    A convention, not a link: `BROWSER_HARNESS_PROFILE` overrides it, so
    custom installs move without code changes.
    """
    override = os.environ.get("BROWSER_HARNESS_PROFILE")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".browser-harness/chrome-profiles/default"


def resolve_harness_profile() -> Path:
    """Return the managed profile dir, verifying it exists.

    The harness is an external tool: resolve dynamically, then prove the
    directory is really there instead of failing later with a CDP timeout.
    """
    profile = default_harness_profile()
    if not profile.is_dir():
        raise RuntimeError(
            f"browser-harness profile not found: {profile}\n"
            "Run `browser-harness --setup`, or point BROWSER_HARNESS_PROFILE "
            "at the managed profile directory."
        )
    return profile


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
        default_harness_profile() / "DevToolsActivePort",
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
