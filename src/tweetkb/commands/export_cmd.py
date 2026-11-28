"""Export commands: export, analyze-export, media-export."""
from __future__ import annotations

from pathlib import Path

from ..exporters import ADAPTERS
from ..exporters.csv import export_csv
from ..exporters.jsonl import export_jsonl
from ..exporters.logseq import export_logseq
from ..exporters.markdown import export_markdown
from ..exporters.obsidian import export_obsidian
from ..exporters.spec import export_spec
from ._common import _parse_csv_set, _print_analysis_result, _run_analysis


def register_export(sub) -> None:
    # export
    export = sub.add_parser("export", help="Export bookmarks to a knowledge tool")
    export.add_argument("--adapter", "-a", default="obsidian",
                        choices=list(ADAPTERS.keys()))
    export.add_argument("--vault", "--out", "-o", type=Path, required=False)
    export.add_argument("--exclude-category", default="")
    export.add_argument("--include-category", default="")
    export.add_argument("--exclude-review", action="store_true")
    export.add_argument("--min-confidence", type=float, default=0.0)
    export.add_argument("--include-projects", action="store_true", default=True)
    export.add_argument("--include-clusters", action="store_true", default=False)
    export.add_argument("--include-inactive", action="store_true", help="Include inactive rows from the preserved archive")



def register_media_export(sub) -> None:
    media_export = sub.add_parser("media-export", help="Export captured tweet images for manual AI review")
    media_export.add_argument("--out", "-o", type=Path, default=Path("exports/media-review"))
    media_export.add_argument("--limit", type=int, default=None)
    media_export.add_argument("--manifest-only", action="store_true", help="Write manifest and prompt without downloading images")



def _cmd_export(args, store) -> int:
    vault_path = args.vault or Path(".")

    exclude_cats = _parse_csv_set(args.exclude_category)
    include_cats = _parse_csv_set(args.include_category) or None

    adapter = args.adapter

    if adapter == "obsidian":
        exported, skipped = export_obsidian(
            store, vault_path,
            include_categories=include_cats,
            exclude_categories=exclude_cats,
            exclude_review=args.exclude_review,
            min_confidence=args.min_confidence,
            include_projects=args.include_projects,
            include_clusters=args.include_clusters,
            include_inactive=bool(getattr(args, "include_inactive", False)),
        )
    elif adapter == "logseq":
        exported, skipped = export_logseq(
            store, vault_path,
            include_categories=include_cats,
            exclude_categories=exclude_cats,
            exclude_review=args.exclude_review,
            min_confidence=args.min_confidence,
            include_inactive=bool(getattr(args, "include_inactive", False)),
        )
    elif adapter == "markdown":
        exported, skipped = export_markdown(
            store, vault_path,
            include_categories=include_cats,
            exclude_categories=exclude_cats,
            exclude_review=args.exclude_review,
            min_confidence=args.min_confidence,
            include_inactive=bool(getattr(args, "include_inactive", False)),
        )
    elif adapter == "spec":
        exported, skipped = export_spec(
            store, vault_path,
            include_categories=include_cats,
            exclude_categories=exclude_cats,
            exclude_review=args.exclude_review,
            min_confidence=args.min_confidence,
            include_projects=args.include_projects,
            include_clusters=args.include_clusters,
            include_inactive=bool(getattr(args, "include_inactive", False)),
        )
    elif adapter == "jsonl":
        exported, skipped = export_jsonl(
            store, vault_path,
            include_categories=include_cats,
            exclude_categories=exclude_cats,
            exclude_review=args.exclude_review,
            min_confidence=args.min_confidence,
            include_inactive=bool(getattr(args, "include_inactive", False)),
        )
    elif adapter == "csv":
        exported, skipped = export_csv(
            store, vault_path,
            include_categories=include_cats,
            exclude_categories=exclude_cats,
            exclude_review=args.exclude_review,
            min_confidence=args.min_confidence,
            include_inactive=bool(getattr(args, "include_inactive", False)),
        )
    else:
        print(f"Unknown adapter: {adapter}")
        return 1

    store.log_export_run(adapter, str(vault_path), exported, skipped)
    print(f"exported={exported} skipped={skipped} adapter={adapter}")
    return 0


def run(args, store, db_path) -> int:
    if args.cmd == "export":
        return _cmd_export(args, store)

    if args.cmd == "analyze-export":
        _print_analysis_result(_run_analysis(args, store))
        export_code = _cmd_export(args, store)
        if export_code == 0:
            print(f"analysis export folder={args.vault or Path('.')}")
        return export_code

    if args.cmd == "media-export":
        from ..media_export import export_media_bundle

        result = export_media_bundle(
            store,
            args.out,
            limit=args.limit,
            download=not args.manifest_only,
        )
        print(
            f"tweets={result.tweets} images={result.images} downloaded={result.downloaded} "
            f"failed={result.failed} out={result.out_dir}"
        )
        return 0
    return 0
