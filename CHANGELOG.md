# Changelog

## 0.7.0

- Categories are data, not code. `tweetkb category add/remove/list` manages custom rules (keywords + domain boosts); the matcher is offline exact/overlap/near-miss/domain scoring with a `misc` fallback and 21 protected built-ins.
- Classification compiles its rules once per run and matches with a deletion index instead of scanning every keyword per row.
- Collection verifies the `browser-harness` executable and managed profile up front (warns below 0.1.0, fails fast on a missing profile) and commits payload, run log, and reconciliation in one transaction.
- `tweetkb collect` chains analysis by default (`--no-analyze` opts out) after runs that save or change rows.
- The review web UI pages and sorts server-side (`limit`/`offset`, 200 default, 1000 cap) with bulk-hydrated rows; saving a review updates the page in place instead of reloading.
- `tweetkb category remove` deletes the removed label from bookmarks and re-runs classification on CLI, web, and TUI.
- Migrations heal tables without history and no longer depend on the caller's SQLite row factory.

## 0.6.3

- TUI hit list draws only the visible rows, so a broad search does not mount one widget per hit.
- Search builds snippets for the returned slice only. Word-boundary matching is faster and still returns the same hits.
- `tweetkb release-audit --history` flags removed private files and home paths that remain in git history. The default audit still checks the tracked tree only.
- Docs no longer claim the tool never deletes. `tweetkb unbookmark --ids … --yes` is the one write to X; local rows stay.
- Removed the stale terminal-menu screenshot.

## 0.6.2

- TUI: scrollable hit list with match count, tab between search and results, esc/ctrl+c quit, enter opens the tweet, `l` opens the outbound link, j/k in the list.
- Search prints hit count on stderr; `--json` includes `"count"`.

## 0.6.1

- Default archive is `$XDG_DATA_HOME/tweetkb/bookmarks.sqlite3` (usually `~/.local/share/tweetkb/bookmarks.sqlite3`) so `tweetkb` works from any directory. Existing `./data/bookmarks.sqlite3` still wins. Override with `--db` or `TWEETKB_DB`.
- The published tree still ships no bookmark database — only `data/.gitkeep`.

## 0.6.0

- Product is gather → SQLite → search → analyze. Removed TweetZip/compress v1–v6 and the stale roadmap.
- Default collect talks to already-running Chrome via Apple Events on `https://x.com/i/history`. `--headless` clones the logged-in profile into an isolated Chrome.
- `--all` uses an in-page scroller and polls every few seconds (not one Apple Event per tweet). Incremental stop skips a known prefix and halts on a trailing known streak.
- `tweetkb search` is offline FTS5 (BM25). Query syntax: `from:`, `cat:`, `link:`, `saved:7d`. `--json`, `--sort rank|saved|posted`, `--open`.
- Reconstruct outbound URLs from tweet text (`https://` split onto the next line). `tweetkb repair-links` backfills without a browser.
- `tweetkb digest` / `related` / `map` / `atlas` organize by category, domain, and author. Related edges are facts (same URL/domain/author), not embeddings.
- `tweetkb tui` is search + selected tweet + related neighbors. `tweetkb wizard` is the old numbered menu. Bare `tweetkb` prints usage.
- `tweetkb unbookmark --ids … --yes` removes selected tweets from X; local rows stay.
- Agent surfaces: `capabilities --json`, `next --json`, `agent-guide`. After install the command is `tweetkb` (`uv tool install -e ".[tui]"`).
- Missing DB hard-fails except `init`/`migrate`. Local-hash embeddings are process-stable. Tests live in `tests/` and are failure-first.
- Removed machine-specific `~/Developer` install paths from docs.

## 0.5.0

- Added normal Chrome and Apple Events collection paths for logged-in X sessions.
- Added full X article capture during enrichment.
- Added optional tweet image analysis and media review bundle export.
- Added `--all` collection stopping when already-saved bookmark history is reached.
- Added per-stage analysis state so unchanged classify, entity, and embed work is skipped.
- Preserved visual bookmark order during collection and made enrichment print queued rows.
- Reordered the interactive menu to match the intended collect, enrich, analyze, export workflow.
- Improved Browser-Harness/CDP fallback behavior and Apple Events script escaping.

## 0.4.0

- Added question-aware thread/reply context enrichment for X conversations.
- Added interactive `spec` export and a menu path for analyze-and-export workflows.

## 0.3.0

- Renamed the public package metadata to `tweetkb`.
- Added `uv tool install` docs for direct `tweetkb` usage.
- Added Browser-Harness setup docs for public users.
- Added terminal menu screenshot and transcript docs.
- Added release notes for the `v0.3.0` GitHub release.
- Added interactive terminal menu and progress output for long-running workflows.
- Added selective analysis filters for categories, review states, and limits.
- Removed internal prompt docs and personal release helper from the tracked tree.
- Added public release audit command.
- Added license, security policy, contributing guide, release checklist, and config example.
- Hardened git ignores for runtime data, local config, exports, and release artifacts.
- Expanded config paths from `~` and environment variables.
- Added Ruff to the development checks.

## 0.2.0

- Added collection, analysis, graph, project mining, review, export, and compression workflows.
- Added SQLite migrations and tests for the core local-first pipeline.
