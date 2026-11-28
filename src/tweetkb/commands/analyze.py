"""Analysis pipeline commands: analyze, classify, entities, embed, cluster, projects, graph."""
from __future__ import annotations

from pathlib import Path

from ..exporters import ADAPTERS
from ..graph import export_graph_json
from ._common import _print_analysis_result, _run_analysis


def register_analyze(sub) -> None:
    # analyze
    analyze = sub.add_parser("analyze", help="Run the full analysis pipeline")
    analyze.add_argument("--stage", default="all", choices=["all", "classify", "entities", "embed"])
    analyze.add_argument("--provider", default="local-hash", choices=["local-hash", "ollama", "openai"])
    analyze.add_argument("--changed-only", action="store_true", default=True)
    analyze.add_argument("--no-changed-only", dest="changed_only", action="store_false")
    analyze.add_argument("--include-category", default="", help="Analyze only already-classified categories")
    analyze.add_argument("--exclude-category", default="", help="Skip already-classified categories")
    analyze.add_argument("--needs-review", action="store_true", default=None, help="Analyze only bookmarks needing review")
    analyze.add_argument("--reviewed", dest="needs_review", action="store_false", help="Analyze only reviewed bookmarks")
    analyze.add_argument("--review-state", default=None, help="Analyze only one review state")
    analyze.add_argument("--limit", type=int, default=None, help="Analyze at most N selected bookmarks")



def register_analyze_export(sub) -> None:
    # analyze-export
    analyze_export = sub.add_parser("analyze-export", help="Run analysis, then export to a selected folder")
    analyze_export.add_argument("--stage", default="all", choices=["all", "classify", "entities", "embed"])
    analyze_export.add_argument("--provider", default="local-hash", choices=["local-hash", "ollama", "openai"])
    analyze_export.add_argument("--changed-only", action="store_true", default=True)
    analyze_export.add_argument("--no-changed-only", dest="changed_only", action="store_false")
    analyze_export.add_argument("--include-category", default="", help="Analyze/export only selected categories")
    analyze_export.add_argument("--exclude-category", default="", help="Skip selected categories")
    analyze_export.add_argument("--needs-review", action="store_true", default=None, help="Analyze/export only rows needing review")
    analyze_export.add_argument("--reviewed", dest="needs_review", action="store_false", help="Analyze/export only reviewed rows")
    analyze_export.add_argument("--review-state", default=None, help="Analyze only one review state")
    analyze_export.add_argument("--limit", type=int, default=None, help="Analyze at most N selected bookmarks")
    analyze_export.add_argument("--adapter", "-a", default="spec", choices=list(ADAPTERS.keys()))
    analyze_export.add_argument("--vault", "--out", "-o", type=Path, required=False)
    analyze_export.add_argument("--exclude-review", action="store_true")
    analyze_export.add_argument("--min-confidence", type=float, default=0.0)
    analyze_export.add_argument("--include-projects", action="store_true", default=True)
    analyze_export.add_argument("--include-clusters", action="store_true", default=False)
    analyze_export.add_argument("--include-inactive", action="store_true", help="Include inactive rows from the preserved archive")



def register_classify(sub) -> None:
    # classify (legacy, delegates to analyze)
    classify = sub.add_parser("classify", help="Classify bookmarks (alias for analyze --stage classify)")
    classify.add_argument("--include-category", default="", help="Classify only already-classified categories")
    classify.add_argument("--exclude-category", default="", help="Skip already-classified categories")
    classify.add_argument("--needs-review", action="store_true", default=None, help="Classify only bookmarks needing review")
    classify.add_argument("--reviewed", dest="needs_review", action="store_false", help="Classify only reviewed bookmarks")
    classify.add_argument("--review-state", default=None, help="Classify only one review state")
    classify.add_argument("--limit", type=int, default=None, help="Classify at most N selected bookmarks")



def register_entities(sub) -> None:
    # entities
    sub.add_parser("entities", help="Extract entities from all bookmarks")



def register_embed(sub) -> None:
    # embed
    embed = sub.add_parser("embed", help="Generate embeddings for all bookmarks")
    embed.add_argument("--provider", default="local-hash", choices=["local-hash", "ollama", "openai"])



def register_cluster(sub) -> None:
    # cluster
    cluster = sub.add_parser("cluster", help="Generate topic clusters")
    cluster.add_argument("--min-size", type=int, default=3)
    cluster.add_argument("--min-confidence", type=float, default=0.4)



def register_projects(sub) -> None:
    # projects
    projects = sub.add_parser("projects", help="Generate project ideas from clusters")
    projects.add_argument("--min-evidence", type=int, default=3)



def register_graph(sub) -> None:
    # graph
    graph = sub.add_parser("graph", help="Graph operations")
    graph_sub = graph.add_subparsers(dest="graph_cmd", required=True)
    graph_export = graph_sub.add_parser("export", help="Export knowledge graph")
    graph_export.add_argument("--out", "-o", type=Path, default=Path("exports/graph.json"))



def run(args, store, db_path) -> int:
    if args.cmd == "analyze" or args.cmd == "classify":
        if args.cmd == "classify":
            args.stage = "classify"
            args.provider = "local-hash"
            args.changed_only = False
        _print_analysis_result(_run_analysis(args, store))
        return 0

    if args.cmd == "entities":
        from ..entities import extract_entities
        count = 0
        for row in store.list_bookmarks():
            bookmark_id = int(row["id"])
            links = [r["url"] for r in store.get_bookmark_links(bookmark_id)]
            text = row["tweet_text"] or ""
            entity_tuples = extract_entities(text, links)
            for name, etype, source in entity_tuples:
                entity_id = store.upsert_entity(name, etype, source)
                if entity_id:
                    store.add_bookmark_entity(bookmark_id, entity_id)
            count += 1
        print(f"processed={count}")
        return 0

    if args.cmd == "embed":
        from ..embeddings import embed_text
        count = 0
        for row in store.list_bookmarks():
            bookmark_id = int(row["id"])
            text = row["tweet_text"] or ""
            vector, provider, model = embed_text(text, provider=args.provider)
            store.set_embedding(bookmark_id, vector, provider, model, row["content_hash"])
            count += 1
        print(f"embedded={count} provider={args.provider}")
        return 0

    if args.cmd == "cluster":
        from ..clusters import generate_clusters
        result = generate_clusters(store, min_size=args.min_size, min_confidence=args.min_confidence)
        print(f"clusters_created={result['clusters_created']} bookmarks_clustered={result['bookmarks_clustered']}")
        return 0

    if args.cmd == "projects":
        from ..projects import generate_projects
        result = generate_projects(store, min_evidence=args.min_evidence)
        print(f"projects_created={result['projects_created']} evidence_added={result['evidence_added']}")
        return 0

    if args.cmd == "graph":
        if args.graph_cmd == "export":
            export_graph_json(store, args.out)
            print(f"graph exported to {args.out}")
        return 0
    return 0
