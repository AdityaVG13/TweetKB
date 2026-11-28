# Browser-Harness Setup

TweetKB collects bookmarks by reading your logged-in browser. It does not ask for
your X/Twitter password, browser cookies, or API tokens.

The default interactive collector uses Apple Events against your already-running
Chrome. Browser-Harness is optional. It is deterministic CDP automation, not an
AI browser agent: it runs a fixed JavaScript extractor through local
Browser-Harness and does not use an LLM model, Browser Use cloud browser, or paid
API. `BROWSER_USE_API_KEY` is only needed if you separately use Browser-Harness
cloud browsers or profile sync.

## Install

```bash
git clone https://github.com/browser-use/browser-harness
cd browser-harness
uv tool install -e .
browser-harness --setup
browser-harness --doctor
```

If `browser-harness` is not found after install, refresh your shell:

```bash
uv tool update-shell
exec "$SHELL" -l
```

Then verify:

```bash
command -v browser-harness
browser-harness --version
browser-harness --doctor
```

## Recommended Flow

Install TweetKB as a tool:

```bash
uv tool install git+https://github.com/AdityaVG13/TweetKB.git
uv tool update-shell
```

Open a new terminal, then run:

```bash
tweetkb init
tweetkb login
tweetkb collect --limit 100 --batch-size 20
```

From a source checkout, prefix commands with `uv run`:

```bash
uv run tweetkb init
uv run tweetkb login
uv run tweetkb collect --limit 100 --batch-size 20
```

## Browser Modes

Interactive collection defaults to `apple-events`, which reads your already-open
browser tab at `https://x.com/i/history`. Use this when your normal browser
is already logged in to X.

With `--all`, collection stops after it reaches already-saved bookmark history.
Use `--no-stop-at-existing` only when you intentionally want a full timeline
rescan.

Any Chromium browser works. `--browser-app` picks the browser (default
`Google Chrome`); `--browser-profile` overrides the stock profile directory
when yours lives elsewhere. Unknown browsers fail fast naming the flag
instead of reading the wrong profile.

Already-running browser, with remote debugging:

```bash
tweetkb chrome-debug
tweetkb collect --normal-chrome --existing-tab --limit 100
```

`--normal-chrome` on its own drives the already-running browser and never restarts
it; if CDP is unavailable it falls back to Apple Events. `tweetkb chrome-debug`
or `collect --normal-chrome --allow-chrome-restart` closes and reopens the browser
with remote debugging, so save open work first.

Default managed profile:

```bash
tweetkb login
tweetkb collect --limit 100
```

Browser-Harness keeps its managed Chrome profile under
`~/.browser-harness/chrome-profiles/default`. Log in to X/Twitter once there and
the session remains for later collection runs. Set `BROWSER_HARNESS_PROFILE` to
use a different managed profile directory. `tweetkb collect` verifies the
profile exists before launching; a missing directory fails fast with the fix
instead of timing out on CDP later.

TweetKB needs browser-harness 0.1.0 or newer (`browser-harness --version`).
`tweetkb doctor` prints the installed version and profile path; collection
warns when the installed release predates the floor.

If the managed Browser-Harness browser is not already running, `tweetkb collect`
launches it before collection.

macOS Apple Events fallback:

```bash
tweetkb collect --apple-events --limit 100 --batch-size 10 --wait 1
```

Use this if Browser-Harness cannot attach. Chrome must allow JavaScript from
Apple Events.

## Troubleshooting

Run:

```bash
tweetkb doctor
browser-harness --doctor
```

Common fixes:

- `browser-harness not on PATH`: run `uv tool update-shell`, then restart the shell.
- Login page opens: log in to X/Twitter in the opened browser profile, then rerun collection.
- Empty collection: open `https://x.com/i/history` in the same profile and confirm bookmarks are visible.
- Browser asks about remote debugging: click allow, then rerun the command.
- Normal Chrome attach is flaky: use the default managed profile instead.
- Apple Events fails on macOS: allow Chrome automation in System Settings.

## Privacy

TweetKB only stores collected data in your local SQLite database. By default that
database lives in the user data directory (`$XDG_DATA_HOME/tweetkb/bookmarks.sqlite3`);
in a source checkout with `./data/`, it uses `data/bookmarks.sqlite3`. Runtime
data is ignored by git except for `data/.gitkeep`.

The public repository and GitHub source archives do not include a bookmark
database.
