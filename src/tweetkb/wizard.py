"""Numbered interactive menu: builds argv for a chosen command via prompts."""
from __future__ import annotations

import shlex

from .exporters import ADAPTERS


def _interactive_menu(run) -> int:
    print("TweetKB")
    print("Local bookmark knowledge base — offline, no LLM")
    while True:
        print(
            "\n".join(
                [
                    "",
                    "1. Collect bookmarks",
                    "2. Search",
                    "3. Analyze (offline)",
                    "4. Stats",
                    "5. Export",
                    "0. Quit",
                ]
            )
        )
        choice = input("Select: ").strip().lower()
        if choice in {"0", "q", "quit", "exit"}:
            return 0
        command = _interactive_command_for_choice(choice)
        if command is None:
            print("Unknown selection.")
            continue
        if not command:
            continue
        print(f"$ tweetkb {' '.join(shlex.quote(part) for part in command)}")
        code = run(command)
        if code == 130:
            return 130
        if code:
            print(f"Command exited with status {code}.")


def _interactive_command_for_choice(choice: str, input_fn=input) -> list[str] | None:
    if choice == "1":
        command = ["collect"]
        mode = _prompt_choice(
            "Collection mode",
            ["apple-events", "normal-chrome", "browser-harness"],
            default="apple-events",
            input_fn=input_fn,
        )
        if mode == "normal-chrome":
            command.extend(["--normal-chrome", "--existing-tab"])
        elif mode == "apple-events":
            command.append("--apple-events")
        if _prompt_bool("Collect all bookmarks?", default=False, input_fn=input_fn):
            command.append("--all")
        else:
            command.extend(["--limit", str(_prompt_int("Limit", 100, input_fn))])
        command.extend(["--batch-size", str(_prompt_int("Batch size", 20, input_fn))])
        command.extend(["--wait", str(_prompt_float("Wait seconds", 1.5, input_fn))])
        return command
    if choice in {"2", "12", "search"}:
        query = _prompt_text("Search query", "", input_fn)
        command = ["search", query] if query else ["search"]
        command.extend(["--limit", str(_prompt_int("Limit", 50, input_fn))])
        return command
    if choice == "enrich":
        command = ["enrich", "--apple-events"]
        _append_optional_arg(command, "--category", _prompt_text("Category", "", input_fn))
        _append_optional_arg(command, "--since", _prompt_text("Since YYYY-MM-DD", "", input_fn))
        command.extend(["--limit", str(_prompt_int("Limit", 25, input_fn))])
        command.extend(["--wait", str(_prompt_float("Wait seconds", 2.0, input_fn))])
        conversation = _prompt_choice(
            "Thread/reply context",
            ["auto", "always", "never"],
            "auto",
            input_fn,
        )
        command.extend(["--include-conversation", conversation])
        if conversation != "never":
            command.extend(["--max-conversation-items", str(_prompt_int("Max thread/reply items", 12, input_fn))])
        if _prompt_bool("Include outbound links?", default=False, input_fn=input_fn):
            command.append("--include-links")
            command.extend(["--max-links", str(_prompt_int("Max links", 3, input_fn))])
        if _prompt_bool("Analyze media images?", default=False, input_fn=input_fn):
            command.append("--include-media")
            provider = _prompt_choice("Vision provider", ["openai", "ollama", "metadata"], "openai", input_fn)
            command.extend(["--vision-provider", provider])
            _append_optional_arg(command, "--vision-model", _prompt_text("Vision model", "", input_fn))
            command.extend(["--max-media", str(_prompt_int("Max images", 4, input_fn))])
        if _prompt_bool("Re-enrich existing rows?", default=False, input_fn=input_fn):
            command.append("--all")
        return command
    if choice in {"3", "analyze"}:
        command = ["analyze"]
        _append_interactive_analysis_args(command, input_fn)
        return command
    if choice in {"5a", "5e", "4a", "4e", "ae", "analyze-export"}:
        command = ["analyze-export"]
        _append_interactive_analysis_args(command, input_fn, default_stage="all")
        _append_interactive_export_args(command, input_fn, default_adapter="spec")
        return command
    if choice in {"5", "6"}:
        command = ["export"]
        _append_interactive_export_args(command, input_fn)
        return command
    if choice == "7":
        action = _prompt_choice("Review action", ["list", "junk", "open-junk", "approve", "exclude", "tag"], "list", input_fn)
        command = ["review", action]
        if action in {"list", "junk", "open-junk"}:
            if action == "list":
                _append_optional_arg(command, "--category", _prompt_text("Category", "", input_fn))
            command.extend(["--limit", str(_prompt_int("Limit", 50 if action != "open-junk" else 10, input_fn))])
        elif action in {"approve", "exclude"}:
            command.append(_prompt_text("Status ID", "", input_fn))
        elif action == "tag":
            command.append(_prompt_text("Status ID", "", input_fn))
            command.append(_prompt_text("Tag", "", input_fn))
        return command
    if choice in {"4", "8"}:
        return ["stats"]
    if choice == "9":
        return [
            "cluster",
            "--min-size",
            str(_prompt_int("Min size", 3, input_fn)),
            "--min-confidence",
            str(_prompt_float("Min confidence", 0.4, input_fn)),
        ]
    if choice == "10":
        return ["projects", "--min-evidence", str(_prompt_int("Min evidence", 3, input_fn))]
    if choice == "11":
        return ["graph", "export", "--out", _prompt_text("Output path", "exports/graph.json", input_fn)]
    if choice == "12":
        query = _prompt_text("Search query", "", input_fn)
        command = ["search", query] if query else ["search"]
        command.extend(["--limit", str(_prompt_int("Limit", 50, input_fn))])
        return command
    if choice == "13":
        return [
            "serve",
            "--host",
            _prompt_text("Host", "127.0.0.1", input_fn),
            "--port",
            str(_prompt_int("Port", 8765, input_fn)),
        ]
    if choice == "14":
        return ["doctor"]
    if choice == "15":
        command = ["release-audit"]
        if _prompt_bool("Strict worktree scan?", default=False, input_fn=input_fn):
            command.append("--strict-worktree")
        return command
    if choice == "16":
        raw = _prompt_text("Command after `tweetkb`", "", input_fn)
        return shlex.split(raw) if raw else []
    if choice == "17":
        command = ["media-export", "--out", _prompt_text("Output folder", "exports/media-review", input_fn)]
        limit = _prompt_text("Limit", "", input_fn)
        if limit:
            command.extend(["--limit", limit])
        if _prompt_bool("Manifest only?", default=False, input_fn=input_fn):
            command.append("--manifest-only")
        return command
    return None


def _append_interactive_analysis_args(command: list[str], input_fn=input, default_stage: str = "classify") -> None:
    stage = _prompt_choice("Stage", ["classify", "all", "entities", "embed"], default=default_stage, input_fn=input_fn)
    command.extend(["--stage", stage])
    if stage in {"all", "embed"}:
        provider = _prompt_choice("Embedding provider", ["local-hash", "ollama", "openai"], "local-hash", input_fn)
        command.extend(["--provider", provider])
    if not _prompt_bool("Changed only?", default=True, input_fn=input_fn):
        command.append("--no-changed-only")
    _append_optional_arg(command, "--include-category", _prompt_text("Include categories CSV", "", input_fn))
    _append_optional_arg(command, "--exclude-category", _prompt_text("Exclude categories CSV", "", input_fn))
    review_filter = _prompt_choice("Review filter", ["any", "needs-review", "reviewed"], "any", input_fn)
    if review_filter == "needs-review":
        command.append("--needs-review")
    elif review_filter == "reviewed":
        command.append("--reviewed")
    _append_optional_arg(command, "--review-state", _prompt_text("Review state", "", input_fn))
    limit = _prompt_text("Limit", "", input_fn)
    if limit:
        command.extend(["--limit", limit])


def _append_interactive_export_args(command: list[str], input_fn=input, default_adapter: str = "obsidian") -> None:
    adapter = _prompt_choice("Adapter", sorted(ADAPTERS.keys()), default_adapter, input_fn)
    command.extend(["--adapter", adapter])
    default_out = "./obsidian-vault" if adapter == "obsidian" else f"./exports/{adapter}"
    command.extend(["--vault", _prompt_text("Output folder", default_out, input_fn)])
    if command[0] == "export":
        _append_optional_arg(command, "--include-category", _prompt_text("Include categories CSV", "", input_fn))
        _append_optional_arg(command, "--exclude-category", _prompt_text("Exclude categories CSV", "", input_fn))
    if _prompt_bool("Exclude needs-review rows?", default=False, input_fn=input_fn):
        command.append("--exclude-review")
    min_confidence = _prompt_text("Min confidence", "", input_fn)
    if min_confidence:
        command.extend(["--min-confidence", min_confidence])


def _prompt_text(prompt: str, default: str, input_fn=input) -> str:
    suffix = f" [{default}]" if default else ""
    value = input_fn(f"{prompt}{suffix}: ").strip()
    return value or default


def _prompt_int(prompt: str, default: int, input_fn=input) -> int:
    while True:
        value = _prompt_text(prompt, str(default), input_fn)
        try:
            return int(value)
        except ValueError:
            print("Enter a whole number.")


def _prompt_float(prompt: str, default: float, input_fn=input) -> float:
    while True:
        value = _prompt_text(prompt, str(default), input_fn)
        try:
            return float(value)
        except ValueError:
            print("Enter a number.")


def _prompt_bool(prompt: str, default: bool, input_fn=input) -> bool:
    default_text = "Y/n" if default else "y/N"
    while True:
        value = input_fn(f"{prompt} [{default_text}]: ").strip().lower()
        if not value:
            return default
        if value in {"y", "yes"}:
            return True
        if value in {"n", "no"}:
            return False
        print("Enter yes or no.")


def _prompt_choice(prompt: str, choices: list[str], default: str, input_fn=input) -> str:
    choice_text = "/".join(choices)
    while True:
        value = input_fn(f"{prompt} ({choice_text}) [{default}]: ").strip()
        value = value or default
        if value in choices:
            return value
        print(f"Choose one of: {choice_text}")


def _append_optional_arg(command: list[str], flag: str, value: str) -> None:
    if value:
        command.extend([flag, value])
