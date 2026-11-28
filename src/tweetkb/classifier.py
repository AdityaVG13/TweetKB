from __future__ import annotations

import re
from collections import Counter
from typing import Any

from .conversation import looks_like_question
from .util import NOISE_LINK_HOSTS, link_domain

CATEGORIES = (
    "ai-agents",
    "coding",
    "evals",
    "models",
    "product-ideas",
    "design",
    "infra",
    "papers",
    "workflows",
    "tools",
    "prompts",
    "business",
    "security",
    "data",
    "robotics",
    "voice-audio",
    "vision",
    "browser-automation",
    "local-first",
    "open-source",
    "misc",
)

CATEGORY_LABELS = {
    "ai-agents": "AI Agents",
    "coding": "Coding",
    "evals": "Evals",
    "models": "Models",
    "product-ideas": "Product Ideas",
    "design": "Design",
    "infra": "Infra",
    "papers": "Papers",
    "workflows": "Workflows",
    "tools": "Tools",
    "prompts": "Prompts",
    "business": "Business",
    "security": "Security",
    "data": "Data",
    "robotics": "Robotics",
    "voice-audio": "Voice/Audio",
    "vision": "Vision",
    "browser-automation": "Browser Automation",
    "local-first": "Local-First",
    "open-source": "Open Source",
    "misc": "Misc",
}

KEYWORDS = {
    "ai-agents": (
        "agent", "agents", "browser agent", "computer use", "automation", "tool use", "mcp",
        "autonomous", "agentic", "multi-agent", "agent loop", "plan and execute",
        "browser-harness", "playwright", "selenium", "puppeteer",
    ),
    "coding": (
        "code", "coding", "repo", "github", "typescript", "python", "rust", "debug", "test",
        "compiler", "linter", "formatter", "ide", "vscode", "neovim", "debugger",
        "algorithm", "data structure", "api", "library", "package", "npm", "pip", "cargo",
    ),
    "evals": (
        "eval", "evaluation", "benchmark", "score", "leaderboard", "swe-bench", "accuracy",
        "metric", "humaneval", "mmlu", "truthfulqa", "arc", "big bench", "helicopter",
        "measurement", "testing llm", "red teaming", "adversarial",
    ),
    "models": (
        "model", "llm", "gpt", "claude", "gemini", "llama", "qwen", "mistral", "inference",
        "gpt-4", "gpt-4o", "claude-3", "gemini-pro", "mixtral", "phi", "yi", "deepseek",
        "model release", "model card", "weights", "quantization", "fine-tune", "rag",
    ),
    "product-ideas": (
        "idea", "startup", "product", "saas", "build", "ship", "workflow", "pain point",
        "mvp", "launch", "bootstrapped", "side project", "indie hacker", "pricing",
        "go-to-market", "gtm", "customer development",
    ),
    "design": (
        "design", "ux", "ui", "interface", "figma", "visual", "layout", "brand", "typography",
        "color", "icon", "illustration", "css", "tailwind", "component library", "design system",
        "user experience", "accessibility", "a11y",
    ),
    "infra": (
        "infra", "server", "database", "sqlite", "postgres", "mysql", "redis", "queue",
        "deploy", "kubernetes", "k8s", "docker", "container", "microservice", "api gateway",
        "load balancer", "cdn", "cloud", "aws", "gcp", "azure", "vercel", "netlify",
        "latency", "throughput", "scalability", "reliability",
    ),
    "papers": (
        "paper", "arxiv", "research", "study", "publication", "abstract", "method",
        "submission", "conference", "journal", " preprint", "arxiv.org", "iclr", "neurips",
        "icml", " ACL", "EMNLP", "findings", "novel",
    ),
    "workflows": (
        "workflow", "process", "ops", "checklist", "playbook", "system", "habit",
        "automation", "zapier", "make", "n8n", "cron", "schedule", "pipeline",
        "ci/cd", "github actions", "gitlab ci", "deployment",
    ),
    "tools": (
        "tool", "library", "framework", "app", "extension", "cli", "sdk", "api",
        "utility", "software", "platform", "saas tool", "open source tool", "dev tool",
        "productivity", "boilerplate", "starter", "template",
    ),
    "prompts": (
        "prompt", "prompting", "system prompt", "instructions", "context", "few-shot",
        "chain of thought", "cot", "zero-shot", "one-shot", "multi-shot", "prompt engineering",
        "prompt tuning", "soft prompt",
    ),
    "business": (
        "business", "sales", "marketing", "pricing", "gtm", "customer", "revenue", "market",
        "b2b", "b2c", "saas", "arr", "mrr", "churn", "ltv", "cac", "growth",
        "strategy", "competition", "moat", "differentiation",
    ),
    "security": (
        "security", "cve", "vulnerability", "exploit", "breach", "attack", "pentest",
        "bug bounty", "owasp", "xss", "sql injection", "authentication", "authorization",
        "encryption", "zero-day", "patch",
    ),
    "data": (
        "dataset", "data engineering", "analytics", "analytics", "etl", "pipeline",
        "data warehouse", "snowflake", "bigquery", "databricks", "spark", "hadoop",
        "data lake", "data mesh", "data quality", "data governance",
    ),
    "robotics": (
        "robot", "robotics", "hardware", "actuator", "sensor", "lidar", "radar",
        "autonomous vehicle", "drone", "manipulator", "control", "planner",
        "reinforcement learning", "sim-to-real",
    ),
    "voice-audio": (
        "speech", "tts", "stt", "voice", "audio", "asr", "text to speech",
        "speech recognition", "music generation", "sound", "whisper", "elevenlabs",
    ),
    "vision": (
        "vision", "image", "video", "ocr", "detection", "segmentation",
        "diffusion", "stable diffusion", "midjourney", "dall-e", "generative image",
        "video generation", "sora", "runway", "computer vision",
    ),
    "browser-automation": (
        "browser automation", "web scraping", "dom", "crawl", "scraper", "selenium",
        "playwright", "puppeteer", "crawling", "scraping", "html parsing",
    ),
    "local-first": (
        "local-first", "offline", "sync", "conflict-free", "crdt", "operational transform",
        "local storage", "p2p", "peer-to-peer", "distributed",
    ),
    "open-source": (
        "open source", "oss", "github", "license", "mit license", "apache", "gpl",
        "contributor", "maintainer", "community", "fork", "star", "pull request",
    ),
}

DOMAIN_CATEGORY_BOOSTS = {
    "github.com": {"coding": 3, "tools": 2, "open-source": 2},
    "arxiv.org": {"papers": 4, "models": 2, "evals": 1},
    "huggingface.co": {"models": 3, "tools": 2, "papers": 1},
    "github.com/transformers": {"models": 2, "coding": 1},
    "github.com/llama": {"models": 2},
    "github.com/gpt": {"models": 2},
    "youtube.com": {"video": 1},
}

WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_+-]{1,}")


def default_rules() -> list[dict[str, Any]]:
    """The built-in category rule set, derived from the module constants."""
    domain_boosts: dict[str, dict[str, float]] = {}
    for domain, boosts in DOMAIN_CATEGORY_BOOSTS.items():
        for cat, weight in boosts.items():
            domain_boosts.setdefault(cat, {})[domain] = float(weight)
    return [
        {
            "slug": cat,
            "label": CATEGORY_LABELS.get(cat, cat),
            "keywords": KEYWORDS.get(cat, ()),
            "domains": domain_boosts.get(cat, {}),
        }
        for cat in CATEGORIES
    ]


def _normalize_rules(rules: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if rules is None:
        return default_rules()
    normalized = []
    for rule in rules:
        slug = str(rule.get("slug") or "").strip()
        if not slug:
            continue
        keywords = rule.get("keywords") or ()
        domains = rule.get("domains") or {}
        normalized.append(
            {
                "slug": slug,
                "label": str(rule.get("label") or slug),
                "keywords": tuple(keywords),
                "domains": dict(domains),
            }
        )
    return normalized


def _levenshtein(a: str, b: str, limit: int = 2) -> int:
    """Bounded edit distance; returns limit + 1 when over budget."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        row_min = i
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            value = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            current.append(value)
            row_min = min(row_min, value)
        if row_min > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _deletion_variants(token: str, max_distance: int = 2) -> set[str]:
    """All strings formed by deleting 1..max_distance chars.

    SymSpell-style delete index: two strings within edit distance d share a
    deletion variant when both sides generate deletes up to d, so a dict
    lookup replaces the pairwise scan. Candidates still verify with the
    bounded Levenshtein above, keeping verdicts identical.
    """
    variants = set()
    fringe = {token}
    for _ in range(max_distance):
        grown = set()
        for current in fringe:
            for i in range(len(current)):
                grown.add(current[:i] + current[i + 1 :])
        grown -= variants
        variants |= grown
        fringe = grown
    return variants


class CompiledRules:
    """Rule set compiled once per analysis run.

    The rules are static while the text varies per row, so everything
    derived from the rules alone is precomputed here: exact scan list,
    phrase parts, fuzzy delete index, and the merged domain map. Matching
    rows against this object allocates nothing rule-derived per row.
    """

    __slots__ = ("slugs", "labels", "exact", "phrases", "singles", "domains", "fuzzy_index")

    def __init__(self, rules: list[dict[str, Any]]) -> None:
        self.slugs = tuple(rule["slug"] for rule in rules)
        self.labels = {rule["slug"]: rule["label"] for rule in rules}
        exact: list[tuple[str, str, float]] = []
        phrases: list[tuple[str, str, tuple[str, ...]]] = []
        singles: list[tuple[str, str, str]] = []
        custom_boosts: dict[str, dict[str, float]] = {}
        for rule in rules:
            slug = rule["slug"]
            for word in rule["keywords"]:
                phrase = str(word)
                if not phrase:
                    continue
                exact.append((slug, phrase, 2.0 if " " in phrase else 1.0))
                parts = tuple(part for part in WORD_RE.findall(phrase) if len(part) > 2)
                if len(parts) >= 2:
                    phrases.append((slug, phrase, parts))
                elif len(parts) == 1 and len(parts[0]) >= 5:
                    singles.append((slug, phrase, parts[0].lower()))
            for domain, weight in rule["domains"].items():
                custom_boosts.setdefault(domain, {})[slug] = float(weight)
        self.exact = tuple(exact)
        self.phrases = tuple(phrases)
        self.singles = tuple(singles)
        slug_set = set(self.slugs)
        domains: dict[str, tuple[tuple[str, float], ...]] = {}
        for domain in set(DOMAIN_CATEGORY_BOOSTS) | set(custom_boosts):
            boosts: dict[str, float] = {}
            for cat, weight in DOMAIN_CATEGORY_BOOSTS.get(domain, {}).items():
                if cat in slug_set:
                    boosts[cat] = boosts.get(cat, 0.0) + float(weight)
            for cat, weight in custom_boosts.get(domain, {}).items():
                if cat in slug_set:
                    boosts[cat] = boosts.get(cat, 0.0) + float(weight)
            if boosts:
                domains[domain] = tuple(boosts.items())
        self.domains = domains
        index: dict[str, list[tuple[str, str, str]]] = {}
        for slug, word, target in self.singles:
            for variant in _deletion_variants(target):
                index.setdefault(variant, []).append((slug, word, target))
        self.fuzzy_index = index


def compile_rules(rules: list[dict[str, Any]] | None) -> CompiledRules:
    """Compile a rule set once; match many rows against the result."""
    return CompiledRules(_normalize_rules(rules))


def _word_tokens(text: str) -> set[str]:
    return {w.lower() for w in WORD_RE.findall(text) if len(w) > 2}


def classify_text(
    text: str,
    links: list[str] | tuple[str, ...] = (),
    rules: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return classify_compiled(text, links, compile_rules(rules))


def classify_compiled(
    text: str,
    links: list[str] | tuple[str, ...],
    compiled: CompiledRules,
) -> dict[str, Any]:
    """Match one row against precompiled rules. Scores identical to classify_text."""
    frozen_links = tuple(links)
    lower = text.lower()
    tokens = _word_tokens(lower)
    hits = (
        *_exact_hits(lower, compiled),
        *_overlap_and_fuzzy_hits(lower, tokens, compiled),
        *_compiled_domain_hits(frozen_links, compiled),
        *_structure_hits(frozen_links),
    )
    scores: dict[str, float] = {slug: 0.0 for slug in compiled.slugs}
    signals: dict[str, list[str]] = {slug: [] for slug in compiled.slugs}
    for cat, weight, signal in hits:
        if cat not in scores:
            continue
        scores[cat] += weight
        signals[cat].append(signal)
    fallback = "misc" if "misc" in scores else next(iter(scores), "misc")
    return _classification_from_scores(text, frozen_links, scores, signals, fallback)


def _exact_hits(lower: str, compiled: CompiledRules) -> tuple[tuple[str, float, str], ...]:
    return tuple(
        (slug, weight, f"keyword:{word}") for slug, word, weight in compiled.exact if word in lower
    )


def _overlap_and_fuzzy_hits(
    lower: str, tokens: set[str], compiled: CompiledRules
) -> tuple[tuple[str, float, str], ...]:
    """Token overlap for phrases plus bounded near-miss for single tokens.

    Offline and deliberately conservative: phrases need at least half their
    tokens present, and near-miss only applies to tokens of 5+ characters
    within an edit distance of 2.
    """
    if not tokens:
        return ()
    hits: list[tuple[str, float, str]] = []
    for slug, word, parts in compiled.phrases:
        if word.lower() in lower:
            continue
        overlap = sum(1 for part in parts if part.lower() in tokens)
        ratio = overlap / len(parts)
        if ratio >= 0.5:
            hits.append((slug, round(1.5 * ratio, 3), f"overlap:{word}"))
    verified = _verified_fuzzy_pairs(tokens, compiled)
    if verified:
        for slug, word, target in compiled.singles:
            if word.lower() in lower or target in tokens:
                continue
            for token in tokens:
                if len(token) >= 5 and abs(len(token) - len(target)) <= 2:
                    if (target, token) in verified:
                        hits.append((slug, 0.75, f"near-miss:{word}~{token}"))
                        break
    return tuple(hits)


def _verified_fuzzy_pairs(
    tokens: set[str], compiled: CompiledRules
) -> set[tuple[str, str]]:
    """Text (target, token) pairs whose edit distance is at most 2.

    The delete index proposes candidates with shared deletion variants;
    each candidate verifies with the bounded Levenshtein, so verdicts match
    the old pairwise scan exactly while the scan itself becomes dict lookups.
    """
    pairs: set[tuple[str, str]] = set()
    for token in tokens:
        if len(token) < 5:
            continue
        for variant in _deletion_variants(token):
            for _slug, _word, target in compiled.fuzzy_index.get(variant, ()):
                if abs(len(token) - len(target)) <= 2 and (target, token) not in pairs:
                    if _levenshtein(token, target) <= 2:
                        pairs.add((target, token))
    return pairs


def _compiled_domain_hits(
    links: tuple[str, ...], compiled: CompiledRules
) -> tuple[tuple[str, float, str], ...]:
    # X/Twitter links captured in a bookmark are almost always navigation or the
    # saved post's own media. They are not topical evidence, so they must neither
    # boost nor penalize a category.
    out: list[tuple[str, float, str]] = []
    for url in links:
        domain = link_domain(url)
        if domain in NOISE_LINK_HOSTS:
            continue
        boosts = compiled.domains.get(domain)
        if not boosts:
            continue
        out.extend((cat, float(boost), f"domain:{domain}") for cat, boost in boosts)
    return tuple(out)


def _structure_hits(links: tuple[str, ...]) -> tuple[tuple[str, float, str], ...]:
    blob = str(links)
    hits: list[tuple[str, float, str]] = []
    if "/repo/" in blob or re.search(r"github\.com/[\w-]+/[\w.-]+", blob):
        hits.append(("coding", 2.0, "github-repo"))
        hits.append(("open-source", 1.5, "github-repo"))
    if "arxiv.org" in blob:
        hits.append(("papers", 3.0, "arxiv-link"))
    repo_match = re.search(r"github\.com/([\w-]+)/([\w.-]+)", blob)
    if repo_match:
        hits.append(("coding", 1.0, f"repo:{repo_match.group(2)}"))
    return tuple(hits)


def _classification_from_scores(
    text: str,
    links: tuple[str, ...],
    scores: dict[str, float],
    signals: dict[str, list[str]],
    fallback: str = "misc",
) -> dict[str, Any]:
    sorted_cats = sorted(scores.items(), key=lambda x: -x[1])
    top_cats = [(cat, score) for cat, score in sorted_cats if score > 0]
    categories = []
    total_signal = sum(s for _, s in top_cats) or 1
    for cat, score in top_cats[:5]:
        rationales = signals.get(cat, [])
        confidence = min(0.95, 0.3 + (score / total_signal) * 0.65)
        categories.append({
            "slug": cat,
            "confidence": round(confidence, 3),
            "method": "keyword+url",
            "rationale": "; ".join(rationales[:3]) if rationales else "matched category keywords",
        })
    primary = categories[0]["slug"] if categories else fallback
    primary_conf = categories[0]["confidence"] if categories else 0.1
    if not any(item["slug"] == primary for item in categories):
        categories.append(
            {
                "slug": primary,
                "confidence": primary_conf,
                "method": "keyword+url",
                "rationale": "no category keyword match",
            }
        )
    extra_tags = {"question"} if looks_like_question(text) else set()
    tags = sorted({primary, *top_terms(text), *domain_tags(links), *extra_tags})
    needs_review = (
        primary == fallback
        or primary_conf < 0.45
        or len([c for c in categories if c["confidence"] > 0.4]) == 0
    )
    return {
        "primary": primary,
        "categories": categories,
        "confidence": primary_conf,
        "tags": tags[:12],
        "needs_review": needs_review,
        "summary": summarize(text),
        "why_it_matters": why_it_matters(text, primary, links),
    }


def summarize(text: str, max_len: int = 220) -> str:
    compact = " ".join(text.split())
    if not compact:
        return "No visible tweet text captured."
    first = re.split(r"(?<=[.!?])\s+", compact)[0]
    if len(first) <= max_len:
        return first
    return first[: max_len - 1].rstrip() + "."


def why_it_matters(text: str, category: str, links: list[str] | tuple[str, ...]) -> str:
    if looks_like_question(text):
        return "This bookmark asks a question, so captured thread and reply context can turn the discussion into reusable knowledge."
    if category == "misc":
        return "Potentially useful bookmark, but it needs manual review before it becomes durable knowledge."
    domains = sorted({link_domain(u) for u in links if link_domain(u)})
    suffix = f" Links out to {', '.join(domains[:3])}." if domains else ""
    return f"Useful for the {category.replace('-', ' ')} knowledge area because it captures a reusable idea, tool, or reference.{suffix}"


def use_cases(category: str) -> list[str]:
    defaults = {
        "ai-agents": ["Agent workflow ideas", "Browser automation patterns", "Tool-use references"],
        "coding": ["Implementation reference", "Debugging pattern", "Library evaluation"],
        "evals": ["Benchmark tracking", "Model comparison", "Quality gates"],
        "models": ["Model selection", "Inference experiments", "Capability notes"],
        "product-ideas": ["Prototype backlog", "Market research", "Feature discovery"],
        "design": ["UI inspiration", "Interaction patterns", "Design critique"],
        "infra": ["Architecture notes", "Deployment patterns", "Performance ideas"],
        "papers": ["Research reading list", "Method extraction", "Citation backlog"],
        "workflows": ["Internal playbooks", "Automation opportunities", "Process design"],
        "tools": ["Tool inventory", "Build-vs-buy comparison", "Integration ideas"],
        "prompts": ["Prompt library", "Instruction design", "Agent behavior tuning"],
        "business": ["Go-to-market notes", "Pricing ideas", "Customer research"],
        "misc": ["Manual triage"],
    }
    return defaults.get(category, defaults["misc"])


def top_terms(text: str, limit: int = 5) -> list[str]:
    stop = {
        "the", "and", "for", "that", "this", "with", "from", "have", "your",
        "you", "are", "was", "will", "can", "not", "but", "its", "has",
        "all", "were", "been", "being", "what", "when", "where",
        "which", "who", "how", "only", "also", "just", "more", "than",
        "into", "out", "over", "under", "after", "before", "between",
        "https", "http", "www", "here", "there", "com", "org",
    }
    words = [w.lower() for w in WORD_RE.findall(text) if len(w) > 3 and w.lower() not in stop]
    return [word for word, _ in Counter(words).most_common(limit)]


def domain_tags(links: list[str] | tuple[str, ...]) -> list[str]:
    tags: list[str] = []
    for url in links:
        domain = link_domain(url)
        if not domain or domain in NOISE_LINK_HOSTS:
            continue
        head = domain.split(".")[0]
        if head in {"www", "x"}:
            continue
        tags.append(head)
    return tags
