# Architecture

## Overview

tweetkb is a local-first X/Twitter bookmark knowledge base. It collects bookmarks via browser automation, stores them in SQLite, analyzes them with deterministic local algorithms, builds a knowledge graph, proposes project ideas, and exports to multiple knowledge tools.

## Design Principles

1. **Local-first**: All data stays on disk. No cloud dependencies for core functionality.
2. **SQLite as source of truth**: Structured data in SQLite. Exports are adapters, not replacements.
3. **Deterministic analysis**: No LLM required. Optional LLM disabled by default.
4. **Backward compatible CLI**: Existing commands still work.
5. **No hardcoded paths**: All paths resolved from cwd, env, or config.

## System Diagram

```text
Collectors (Browser-Harness, Apple Events)
         |
         v
  SQLite DB (source of truth)
    bookmarks | authors | links | entities | categories
    classifications | clusters | projects | reviews | exports
         |
         v
  Analyzer Pipeline
    normalize -> classify -> entities -> embed -> cluster -> projects -> review-flags
         |
         v
  Export Adapters
    Obsidian | Logseq | Generic Markdown | JSONL | CSV
         |
         v
  Local UI (review server) | Vault (Obsidian/Logseq)
```

## Module Map

```text
src/tweetkb/
  __init__.py          Package init, version
  cli.py               CLI entrypoint and dispatch; wizard lives in wizard.py
  wizard.py            Numbered interactive menu (takes the runner, owns no dispatch)
  commands/
    __init__.py        Command-group package marker
    _common.py         Shared parsing/analysis/collector plumbing
    read.py            stats, digest, next, related, map, atlas, search, list
    curate.py          review, unbookmark, repair-links
    analyze.py         analyze, classify, entities, embed, cluster, projects, graph
    categories.py      category list/add/remove, auto re-classification
    export_cmd.py      export, analyze-export, media-export
    collect.py         collect, enrich, login, chrome-debug
    ops.py             init, migrate, doctor, compact, benchmark, serve, release-audit
  config.py            Config file loading, env var resolution
  db.py                SQLite Store, connection management (transactions nest: only the outermost block commits)
  migrations.py        Schema migration framework
  collector.py         Collection orchestration (BrowserHarnessCollector)
  browser_js.py          JavaScript payloads injected into the browser (pure builders)
  chrome_debug.py      Normal-Chrome debug lifecycle: ports, CDP endpoints, launch
  analyzer.py          Pipeline orchestrator (rules compiled once per run)
  classifier.py        Compiled matcher: exact scan, token-overlap + SymSpell-style near-miss, domain boosts
  entities.py          Entity extraction from text/links/domains
  embeddings.py        Embedding provider abstraction
  graph.py             Graph builder, edge creation
  clusters.py          Cluster generation from bookmarks
  projects.py          Project idea mining from clusters
  exporters/
    __init__.py        Adapter registry
    _common.py         Shared row gates (deleted rows never reach adapters)
    obsidian.py        Obsidian Markdown adapter
    logseq.py          Logseq Markdown adapter
    markdown.py        Generic Markdown adapter
    spec.py            Spec Markdown adapter
    jsonl.py           JSON Lines adapter
    csv.py             CSV adapter
  server.py            Review UI HTTP server (paged/sortable bookmarks API, dynamic labels, category add/remove API)
  tui_app.py           Textual review/search UI (category meters, add/remove screen)
  review.py            ReviewState enum, queue invariant, state validation
  util.py              Shared utilities (incl. noise-link hosts, URL opener)
  search.py            exact-token search, FTS5 ranking, snippets, facets
```

## Data Flow

### Collection
1. Apple Events or Browser-Harness reads x.com/i/history and extracts tweet data
2. Collector calls `store.upsert_bookmark_with_status()` for each tweet
3. Bookmark deduplicated by `status_id`
4. `content_hash` skips re-analysis of unchanged bookmarks
5. Collection metadata is recorded in `processing_events`

### Analysis
1. `tweetkb analyze` runs pipeline stages
2. Each stage is idempotent, skips unchanged rows via per-stage analysis state keyed on text+links
3. Classification: multi-label matching from database rules (exact phrases, token overlap, near-miss fuzzy) plus domain boosts; `misc` fallback
4. Entities: regex + known terms + URL patterns
5. Embeddings: local hash vector (optional Ollama/OpenAI)
6. Clustering: category + entity overlap grouping
7. Projects: heuristic extraction from high-signal clusters

### Export
1. `tweetkb export --adapter <name>` runs selected adapter
2. Adapter reads from SQLite (not from export cache)
3. Each adapter transforms bookmark rows to target format
4. Export runs logged to `export_runs`

## Key Design Decisions

### Why JSON columns for some enrichment?
Rich structured fields (entities, links, tags, classifications) live in normalized join tables (`bookmark_entities`, `bookmark_links`, `bookmark_tags`, `classifications`). Legacy v1 JSON columns exist only for migration and are not read by current exports.

### Why FTS5?
SQLite FTS5 supplies the BM25 ranking signal over tweet text, summary, and author fields. Exact token-boundary matching remains the filter and also covers raw captures, enrichment text, and outbound links, because FTS tokenization differs on punctuation-bearing tokens such as `c++` and `3.14`.

### Why heuristic clustering?
Avoids LLM dependency. Groups bookmarks by primary category, then splits large categories by shared extracted entities. Configurable threshold.

### Why optional LLM?
Users may want AI classification but shouldn't require API keys. Provider abstraction allows local Ollama or cloud OpenAI as opt-in.

## Performance Characteristics

- **Collection**: paced browser scrolling; X rate limits and page load dominate
- **Classification**: local heuristic; no network or model call
- **Export**: adapter-dependent file I/O
- **Search**: measure with `tweetkb benchmark --stage search`; results report p50/p95 over local queries

Run `tweetkb benchmark --stage analyze|export|search` on your own machine for
numbers that apply to your archive and hardware. Benchmarks are measurements,
not guarantees.

## Future Considerations

- Move embeddings to a proper vector column (SQLite doesn't support native vectors)
- Add graph export to GraphML for external visualization
- Scaffold Tauri desktop app when backend is stable
- Add RSS/link enricher as alternative collector
