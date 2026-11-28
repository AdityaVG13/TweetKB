# Export Adapters

## Overview

tweetkb exports bookmarks to multiple knowledge tools. Exports are adapters that read from SQLite and write to target format. The SQLite DB remains the source of truth.

## Adapters

### Obsidian (`obsidian`)

Exports bookmark notes with YAML frontmatter and Markdown body.

**Output structure:**
```text
vault/
  Bookmarks/
    {status_id}-{slug}.md     # One note per bookmark
  Topics/
    {category-slug}.md        # Index per category
  Entities/
    {entity-name}.md          # Index per entity (optional)
  Projects/
    {project-slug}.md         # Project idea notes (optional)
```

**Bookmark note format:**
```markdown
---
type: tweet-bookmark
status_id: "1899012345678901234"
source: https://x.com/username/status/1899012345678901234
author: username
categories:
  - ai-agents
  - browser-automation
confidence: 0.86
review_state: approved
exportable: true
captured: 2026-04-26T12:00:00
---

# Bookmark Summary Here

Source: [x.com](https://x.com/username/status/1899012345678901234)
Author: @username
Categories: [[Topics/AI Agents]], [[Topics/Browser Automation]]

## Summary
Auto-generated summary text...

## Why It Matters
Auto-generated rationale...

## Tweet Text
Original tweet content...

## Links
- https://github.com/example/repo
- https://arxiv.org/paper/1234

## Entities
- [[Entities/Browser-Harness]]
- [[Entities/MCP]]

## Related
- [[Bookmarks/123-another-bookmark|Another Bookmark Title]]
```

### Logseq (`logseq`)

Logseq reads Markdown with property syntax. No app-specific link syntax.

**Output structure:**
```text
vault/
  pages/
    {status_id}-{slug}.md
  journals/           # Optional
```

**Bookmark format:**
```markdown
- type:: tweet-bookmark
- status-id:: 1899012345678901234
- source:: https://x.com/username/status/1899012345678901234
- author:: [[username]]
- categories:: [[AI Agents]], [[Browser Automation]]
- confidence:: 0.86
- review-state:: approved
- captured:: 2026-04-26

# Bookmark Summary Here

## Summary
Auto-generated summary...

## Tweet
> Original tweet text here

## Links
- https://github.com/example/repo
- https://arxiv.org/paper/1234

## Entities
- Browser-Harness
- MCP

## Related
- [[Another Bookmark Title]]
```

### Generic Markdown (`markdown`)

Plain Markdown with standard YAML frontmatter. Avoids Obsidian/Logseq specific syntax.

**Output structure:**
```text
output/
  bookmarks/
    {status_id}-{slug}.md
  topics/
    {category}.md
  projects/
    {project}.md
  index.md
```

### JSONL (`jsonl`)

One JSON object per line. Good for data pipelines, spreadsheets via CSV conversion.

**Record format:**
```json
{"status_id":"1899012345678901234","status_url":"https://x.com/username/status/1899012345678901234","author_handle":"username","author_name":"Display Name","tweet_text":"...","summary":"...","categories":["ai-agents","browser-automation"],"confidence":0.86,"review_state":"approved","entities":["Browser-Harness","MCP"],"links":["https://github.com/..."],"tags":["ai","automation"],"captured_at":"2026-04-26T12:00:00Z"}
```

### CSV (`csv`)

Flattened table suitable for spreadsheets.

**Columns:**
```text
status_id,status_url,author_handle,author_name,tweet_text,summary,primary_category,confidence,review_state,categories,entities,links,captured_at
```

## Row Lists (`tweetkb list`)

`tweetkb list` is the row-oriented path for sorting, spreadsheet review, and
manual unbookmark triage. It reads the same SQLite source as `search`, but
keeps one row per tweet and keeps the tweet permalink separate from its
outbound destinations.

```bash
# Every current bookmark, captured body, destinations grouped per tweet
tweetkb list --all --format csv --out rows.csv

# Include the preserved archive as well
tweetkb list --all --include-inactive --format csv --out all-rows.csv

# Links only: no tweet body, no tweet permalink, one row per unique URL
tweetkb list "inference training" --any --has-link \
  --links outbound --unique-links --all \
  --format csv --out links.csv

# Training-only links: any training-related terms
tweetkb list training finetuning rl rlhf lora distillation --any \
  --has-link --links outbound --unique-links --all \
  --format csv --out filtered-rows.csv

# Papers only, with a short title from the tweet's first line
tweetkb list --link-kind paper --links outbound --title \
  --unique-links --all --format csv --out paper-rows.csv
```

**Default columns (one row per tweet):**

```text
status_id,tweet_url,author,posted_at,saved_at,category,tweet_body,outbound_url,outbound_domain,link_kind
```

Multiple outbound links are joined with ` | ` inside the link columns. Add
`--explode-links` for one row per link, or `--unique-links` to dedupe URLs
across tweets. `--no-tweet-body` removes `tweet_body`; `--links outbound`
removes `status_id`, `tweet_url`, and `tweet_body` entirely. `--title` adds a
short `title` column derived from the first useful line of the tweet. Markdown
keeps every outbound link from a joined field, one `<br>`-separated link per
destination.

Link kinds: `github`, `paper`, `model`, `video`, `website`. `--link-kind`
keeps only matching destinations, so a paper export does not include an
unrelated GitHub link that happened to be in the same tweet.

`--format md` writes a single Markdown table. `--format table` prints to the
terminal. `--group-by category|domain` writes one file per group into `--out
DIR`. `--bom` writes CSV with a UTF-8 BOM for Excel. `--json` prints
`{"count": N, "rows": [...]}` for agents. Add `--provenance` to include
`membership` (`active` or `archive`) and `last_seen_at`; it works in CSV,
Markdown, table, grouped, and JSON output.

Filters: `--from`, `--category`, `--domain`, `--saved-after`,
`--posted-after`, `--has-link`, `--exclude-review`, `--min-confidence`,
`--limit N` (0 means all), `--all`.

Row lists are current-membership by default: an older archive row that was not
present in the last completed bookmark scan stays in SQLite but is left out.
Add `--include-inactive` to read the historical archive; `search` accepts the
same flag. An incomplete or interrupted scan never retires membership.

To establish membership, use the Bookmarks tab of X History and run a full,
paced scan:

```bash
tweetkb collect --all --no-stop-at-existing --reconcile
```

`--reconcile` is accepted only with `--all --no-stop-at-existing`. It retires
rows only after the scan reaches a completed end-of-feed state; rate limits,
login walls, the wrong History tab, and interrupted scans leave membership
unchanged. A completed scan now reports `stop_reason` and `at_bottom`; both
must support the end-of-feed claim before rows are reconciled. The collector
requires the article's remove-bookmark control before ingesting it, so other
History tabs and non-bookmarked articles are ignored.

## Export Filters

All adapters export rows from the latest completed bookmark scan by default.
Use `--include-inactive` to include the preserved archive.

| Flag | Effect |
|------|--------|
| `--include-category cats` | Only these categories |
| `--exclude-category cats` | Exclude these categories |
| `--exclude-review` | Skip bookmarks needing review |
| `--min-confidence N` | Skip below this confidence |
| `--include-projects` | Include project notes (Obsidian/Logseq) |
| `--include-clusters` | Include cluster notes (Obsidian/Logseq) |
| `--include-inactive` | Include rows retired from the current bookmark scan |

## Export Profiles

Saved configurations via `tweetkb export --save-profile my-profile`.

```bash
tweetkb export --adapter obsidian --vault ./vault --exclude-category misc --exclude-review --save-profile clean-vault
tweetkb export --profile clean-vault
```

## Overwrite Behavior

- Adapters write directly to target directory
- Existing files are overwritten with updated content
- Idempotent: re-running produces same output for unchanged bookmarks
- Use `--dry-run` to preview without writing

## Privacy

Exported vault contains bookmark text. Keep vault path out of git.
