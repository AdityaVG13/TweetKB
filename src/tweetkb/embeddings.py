from __future__ import annotations

import hashlib
import math
import os
import re

WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9_+-]{1,}")


def _token_index(word: str, dims: int) -> int:
    digest = hashlib.blake2s(word.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "little") % dims


def embed_text_local_hash(text: str, dims: int = 64) -> list[float]:
    """Deterministic hash-based embedding. Not semantic but fast and local."""
    vector = [0.0] * dims
    for word in WORD_RE.findall(text.lower()):
        vector[_token_index(word, dims)] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [round(v / norm, 6) for v in vector]


def embed_text_ollama(text: str, model: str = "nomic-embed-text") -> list[float] | None:
    """Embed using local Ollama server. Returns None if unavailable."""
    try:
        import json
        import urllib.request

        req = urllib.request.Request(
            "http://localhost:11434/api/embeddings",
            data=json.dumps({"model": model, "prompt": text}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("embedding")
    except Exception:
        return None


def embed_text_openai(text: str, model: str = "text-embedding-3-small") -> list[float] | None:
    """Embed using OpenAI API. Returns None if unavailable or no API key."""
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return None
    try:
        import json
        import urllib.request

        req = urllib.request.Request(
            "https://api.openai.com/v1/embeddings",
            data=json.dumps({"model": model, "input": text[:8192]}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("data", [{}])[0].get("embedding")
    except Exception:
        return None


PROVIDERS = {
    "local-hash": embed_text_local_hash,
    "ollama": embed_text_ollama,
    "openai": embed_text_openai,
}


def embed_text(
    text: str,
    provider: str = "local-hash",
    model: str = "hash-v1",
    dims: int = 64,
) -> tuple[list[float], str, str]:
    """Embed text using specified provider. Returns (vector, provider, model)."""
    if provider not in PROVIDERS:
        provider = "local-hash"

    if provider == "local-hash":
        return embed_text_local_hash(text, dims), "local-hash", "hash-v1"

    if provider == "ollama":
        result = embed_text_ollama(text, model)
        if result:
            return result, "ollama", model

    if provider == "openai":
        result = embed_text_openai(text, model)
        if result:
            return result, "openai", model

    # Fallback
    return embed_text_local_hash(text, dims), "local-hash", "hash-v1"
