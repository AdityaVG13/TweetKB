# Privacy & Safety

## Data Storage

- **SQLite DB**: All bookmark text, metadata, and analysis stored locally in the user data directory (`$XDG_DATA_HOME/tweetkb/bookmarks.sqlite3`, or `data/bookmarks.sqlite3` in a checkout)
- **Checkpoint**: Collection state beside the database (`checkpoint.json`)
- **Export vault**: Markdown notes at user-specified path
- **No cloud storage by default**: Core features stay on your machine. Optional cloud providers receive only the data you explicitly send.
- **No bundled personal data**: The public repository ships only `data/.gitkeep`, not a bookmark database or exported vault

## What's Collected

When you run `tweetkb collect`, the browser automation reads:

- Tweet text and raw DOM content
- Author name and handle
- Tweet timestamp
- All URLs in the tweet
- Status URL (bookmark link)

The collector does **not** collect:
- Your account credentials
- Your timeline, DMs, or follows
- Anything outside the bookmarks page

## Browser Automation

- Uses your **logged-in browser session** (Browser-Harness managed Chrome or your normal Chrome)
- Read-only by default: scrolls, reads DOM, extracts text.
- `tweetkb unbookmark --ids … --yes` removes selected bookmarks on X. Local rows stay. Without `--yes` it does not click anything.
- It does not post, like, follow, message, or change account settings.

## Optional LLM Features

If you explicitly enable a provider:

- `analyze --provider openai` sends tweet text for the embedding stage to OpenAI; `--provider ollama` sends it to localhost only.
- `enrich --include-media --vision-provider openai` sends image URLs and a short bookmark context to OpenAI; `--vision-provider ollama` downloads the image and sends it to localhost only.
- Provider API keys are read from environment variables or config, not stored in code.
- Disabled by default. You must opt in with `--provider` or `--vision-provider`.

## What Leaves Your Machine

| Feature | Data Sent | Where |
|---------|-----------|-------|
| Collection | None (reads local browser) | N/A |
| Classification (default) | None | N/A |
| Embedding (OpenAI) | Tweet text | OpenAI API |
| Embedding (Ollama) | Tweet text | localhost:11434 |
| Vision enrichment (OpenAI) | Image URL and short bookmark context | OpenAI API |
| Vision enrichment (Ollama) | Downloaded image bytes | localhost:11434 |
| Link enrichment (`enrich --include-links`) | URL for title/description fetch | Target domain |

## Link Enrichment

`tweetkb enrich --include-links` fetches page titles and descriptions from URLs. This sends the URL to the target domain's server. It:

- Uses timeouts and respects rate limits
- Stores linked-page captures in `content_enrichments`
- Never scrapes full page content aggressively
- Limits linked pages with `--max-links`

## Export Privacy

Exported vault files contain:
- Captured tweet text (the visible body; long posts may be excerpts)
- Author info
- All extracted URLs
- Classification results

**Keep your vault private**. Vault exports are ignored by default. Local design
mockups under `sketches/` are also ignored because they may contain archive text.

## Secrets

- No API keys or secrets in code
- No credentials committed to git
- Config file (`tweetkb.toml`) should not contain secrets
- Use environment variables for sensitive config

## Browser Profile

Browser-Harness uses a separate Chrome profile at `~/.browser-harness/chrome-profiles/default`. It does not use your normal Chrome profile.

If using `--normal-chrome`, the collector drives your standard Chrome session through remote debugging. By default it never closes or reopens Chrome: when the debug port is not listening it falls back to Apple Events. Pass `--allow-chrome-restart` to allow the collector to close and reopen Chrome with debugging enabled; save any open work first.

## Local Review UI

`tweetkb serve` starts a local web app for reviewing bookmarks. It binds `127.0.0.1:8765` by default and has no login or access token. Requests whose Host header or Origin does not match the bound server are refused, which blocks DNS-rebinding and cross-site writes. Those checks are not authentication: any local process or user that can reach the port can read and edit your bookmarks. Keep the bind address on loopback, or put the server behind an authenticated proxy before exposing it to a network.

## Security Recommendations

1. Prefer a dedicated browser profile for collection when you can; the default Apple Events mode uses your normal Chrome session.
2. Don't use `--normal-chrome` on a shared machine
3. Review `SECURITY.md` for reporting vulnerabilities
4. Keep runtime data out of git
5. Don't commit vault exports to git

## X/Twitter Terms

Using browser automation to access X may conflict with their Terms of Service. This tool is for personal use with your own bookmarks. Use responsibly.
