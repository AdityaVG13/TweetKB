# TweetKB

X bookmarks pile up and you can't search them. TweetKB keeps them in a local
database you can search, classify, review, and export.

<p>
  <a href="https://github.com/AdityaVG13/TweetKB/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/AdityaVG13/TweetKB?style=flat-square"></a>
  <a href="https://github.com/AdityaVG13/TweetKB/blob/main/LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-2f3437?style=flat-square"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-2f3437?style=flat-square&logo=python&logoColor=white">
</p>

| Saved bookmarks | Usable knowledge |
| --- | --- |
| Browser-only, newest-first, no search | Local SQLite: full text, links, authors, timestamps |
| A pile of links you'll never reopen | Offline categories, entities, summaries, "why it matters" |
| No review, no triage | Needs-review queue, confidence scores, review states |
| Stuck inside X | Obsidian, Logseq, Markdown, JSONL, CSV, or an interactive HTML spec |

Collection reads your logged-in browser, so there is no X password to enter.
Nothing leaves your machine unless you turn on a cloud provider.

## Install

Requires Python 3.11+, `uv`, and any Chromium browser for collection.

```bash
uv tool install git+https://github.com/AdityaVG13/TweetKB.git
uv tool update-shell
```

From source (this also installs the `tweetkb` command):

```bash
git clone https://github.com/AdityaVG13/TweetKB.git TweetKB
cd TweetKB
uv tool install -e ".[tui]" --force
uv tool update-shell
```

Upgrade, and install `uv` itself if missing:

```bash
uv tool upgrade tweetkb
curl -LsSf https://astral.sh/uv/install.sh | sh
```

## Five minutes

```bash
tweetkb init                        # ~/.local/share/tweetkb/bookmarks.sqlite3
tweetkb collect --all               # reads your logged-in browser, then analyzes
tweetkb search rust --json
tweetkb tui                         # search, open, relate; c manages categories
tweetkb serve                       # review UI at http://127.0.0.1:8765
```

`--db` or `TWEETKB_DB` overrides the database path; an existing `./data/bookmarks.sqlite3` wins over the home directory. Dev loop in a checkout: `uv sync --extra dev`, `uv run pytest`, `uv run ruff check .`.

## Commands

| Goal | Command |
| --- | --- |
| Collect (visible browser, default) | `tweetkb collect --all` / `--limit 100 --batch-size 20` |
| Collect (background Chrome) | `tweetkb collect --headless --limit 200` |
| Collect only, skip analysis | `tweetkb collect --no-analyze` |
| Search offline | `tweetkb search 'from:alice gpu' --category coding --json` |
| List / digest / relate / map | `tweetkb list`, `tweetkb digest`, `tweetkb related STATUS_ID`, `tweetkb map`, `tweetkb atlas` |
| Classify, entities, embeddings | `tweetkb analyze --stage classify` / `entities` / `embed` / `all` |
| Own categories | `tweetkb category add gardening --keywords "garden,plants,soil"` |
| Capture threads, links, images | `tweetkb enrich --apple-events --limit 100` |
| Review queue | `tweetkb review list`, `approve`, `exclude`, `tag`, `junk` |
| Export | `tweetkb export --adapter obsidian --vault ./obsidian-vault` |
| Agents start here | `tweetkb capabilities --json`, `tweetkb next --json`, `tweetkb agent-guide` |

Search tokens are AND by default (`--any` for OR): `from:` author, `cat:` primary category, `link:` outbound host, `saved:7d` bookmark age. `--sort rank|saved|posted`. `related` shares exact URL, domain, or author — SQLite facts, not embedding similarity. Empty query exits 2; empty results exit 0.

## Categories

TweetKB comes with 21 built-in categories. Add yours when your bookmarks cover other interests:

```bash
tweetkb category list
tweetkb category add gardening --label Gardening --keywords "garden,plants,soil" --domains "gardenweb.com=4"
tweetkb category remove gardening
```

Rules live in the database and match offline: exact keywords, multi-word overlap, near-misspellings, domain boosts. No match lands in `misc`. Add and remove re-run classification on CLI, TUI, and web (`--no-reanalyze` opts out on CLI). Built-ins can't be removed.

## Collection

On macOS the default drives your already-running browser through Apple Events
(the browser must allow JavaScript from Apple Events). Any Chromium works:
`--browser-app "Brave Browser"` picks the browser, `--browser-profile` points
at your profile when it lives elsewhere. `--headless` copies the logged-in
profile beside the database, runs a background copy, and deletes it after.
`--normal-chrome` uses remote debugging when available and falls back to Apple
Events; `--allow-chrome-restart` permits relaunching the browser.

`--all` skips already-saved re-bookmarks at the top and stops after `--stop-after-known` known tweets in a row at the old end; `--no-stop-at-existing` rescans everything. `--reconcile` after a full scan marks unseen rows inactive instead of deleting them. If Chrome sits on `/i/bookmarks`, that alias still resolves; the live page is `/i/history`.

## Review

![TweetKB progress output](docs/assets/tweetkb-progress.png)

```bash
tweetkb review list --limit 50
tweetkb review approve 1234567890123456789
tweetkb review junk --limit 25
```

Low-confidence items land in the needs-review queue (`NEW`, `NEEDS_REVIEW`); finished items never re-enter on their own. The web UI has no login and listens on loopback by default. Keep it that way unless you put authentication in front of it.

## Export

```bash
tweetkb export --adapter obsidian --vault ./obsidian-vault
tweetkb export --adapter spec --vault ./exports/spec
tweetkb export --adapter markdown --vault ./exports/markdown --exclude-category misc
tweetkb export --adapter jsonl --vault ./exports/jsonl --exclude-review
tweetkb export --adapter csv --vault ./exports/csv --include-category ai-agents,coding
```

`spec` writes a static searchable `index.html`. Exports use current membership; `--include-inactive` opens the preserved archive.

## Privacy

- The repo tracks only `data/.gitkeep`. Databases, exports, vaults, profiles, cookies, `.env`, and `tweetkb.toml` stay out of git.
- Collection is read-only scrolling and reading. The single write to X is `tweetkb unbookmark --ids … --yes`; local rows stay.
- Cloud providers (OpenAI, Ollama endpoints) run only when you select them. Everything else is local hash + SQLite.

## Troubleshooting

| Error | Fix |
| --- | --- |
| `Run 'tweetkb init' first`, or a command fails on a missing database | `tweetkb init` (or pass `--db` / `TWEETKB_DB`) |
| `browser-harness executable was not found on PATH` | Install `browser-harness` 0.1.0+ and re-open the shell; `tweetkb doctor` shows the detected version |
| `browser-harness profile not found` | Run `browser-harness --setup`, or point `BROWSER_HARNESS_PROFILE` at the managed profile |
| Apple Events collection does nothing | The browser must allow JavaScript from Apple Events |
| `Unknown browser` error | Your Chromium is not in the known list; pass `--browser-profile` |
| `tweetkb serve` port clash | `tweetkb serve --port 8766` |
| Stale results after rule changes | `tweetkb analyze --stage classify --no-changed-only` |

## Limitations

- Collection needs a logged-in Chromium browser with visible bookmarks; X markup changes can break selectors until updated.
- Apple Events driving is macOS-only; elsewhere use `--headless` or Browser-Harness mode.
- Classification is keyword and domain rules, not an LLM. It is precise and offline, but it will not infer topics that no rule names. Embeddings need Ollama or OpenAI explicitly.
- `serve` has no authentication; loopback-only by default.
- One X write exists (`unbookmark`); everything else never touches your account.

## FAQ

**Where is my data?** `~/.local/share/tweetkb/bookmarks.sqlite3` (or `$XDG_DATA_HOME`), `./data/bookmarks.sqlite3` if it exists, or your `--db` path. Exports go wherever `--vault` / `--out` points.

**Do I need an X API key?** No. Collection reads your logged-in browser; no password, no token.

**How do agents drive it?** `tweetkb capabilities --json`, `tweetkb next --json`, `tweetkb agent-guide`. Point coding agents at [Instructions for AI coding agents](#instructions-for-ai-coding-agents).

**How do I regression-test search?** `tweetkb benchmark --stage search --write-eval data/search-eval.json`, then `--eval` later. The eval file holds archive material and stays out of git.

**How do I audit before publishing?** `tweetkb release-audit`, plus `--history` for old commits and `--strict-worktree` for ignored local files.

**Why not just use X bookmarks or Raindrop?** X bookmarks aren't searchable offline, have no categories, and can't leave X. Clipper tools save pages but don't classify, queue review, or reconstruct threads. TweetKB is the local pipeline between the two.

## Instructions for AI coding agents

Use this when an agent is asked to download, install, or verify TweetKB.

```text
You are installing TweetKB from source.

Rules:
- Do not ask for X/Twitter credentials.
- Do not inspect or upload browser cookies, browser profiles, `.env`, `data/`,
  `exports/`, or vault folders.
- Do not run `collect`, `enrich`, `chrome-debug`, or `--normal-chrome` unless
  the user explicitly asks you to operate their browser.
- Use synthetic data for tests.

Install and verify:
1. Ensure `uv` exists (https://docs.astral.sh/uv/getting-started/installation/).
2. Run: git clone https://github.com/AdityaVG13/TweetKB.git TweetKB
3. Run: cd TweetKB
4. Run: uv tool install -e ".[tui]" --force
5. Run: uv sync --extra dev
6. Run: tweetkb --db /tmp/tweetkb-smoke.sqlite3 init
7. Run: tweetkb --help && tweetkb && tweetkb capabilities --json
8. Run: uv run pytest && uv run ruff check . && tweetkb release-audit

Success means the CLI prints usage (not a blocking menu), capabilities JSON works, tests pass, lint passes, and release audit passes.
```

## Docs

[Architecture](docs/ARCHITECTURE.md) · [Browser-Harness setup](docs/BROWSER_HARNESS.md) · [Data model](docs/DATA_MODEL.md) · [Exports](docs/EXPORTS.md) · [Privacy](docs/PRIVACY.md) · [Release](docs/RELEASE.md) · [Terminal demo](docs/TERMINAL_DEMO.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

Release notes: [v0.5.0](docs/RELEASE_NOTES_v0.5.0.md) · [v0.4.0](docs/RELEASE_NOTES_v0.4.0.md) · [v0.3.0](docs/RELEASE_NOTES_v0.3.0.md)

MIT — see [LICENSE](LICENSE). Issues and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md). If TweetKB saves you time, [Ko-fi](https://ko-fi.com/adityavg13) funds maintenance and docs.
