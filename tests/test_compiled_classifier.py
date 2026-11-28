"""Compiled classifier parity: same scores as the direct path, compiled once.

The rules are static per analysis run while the text varies per row, so the
matcher compiles once and matches many rows. These tests pin identical
outputs; benchmarks in scratch measure the speedup.
"""

from tweetkb.classifier import CompiledRules, classify_compiled, classify_text, compile_rules

CORPUS = [
    ("my soil mix for tomato plants this spring", (), None),
    ("kubernates RBAC is confusing", (), None),
    ("the arxiv paper on diffusion models", (), None),
    ("agentic coding workflows with local models and evals", ("https://github.com/x/y",), None),
    ("a quiet afternoon note", ("https://gardenweb.com/thread/12",), None),
    ("zzzzqqqq unrelated static", (), None),
    ("is this prompt injection or a jailbreak?", (), None),
    ("our container platform runs the deployment", (), None),
    (
        "speech recognition with whisper and tts",
        ("https://arxiv.org/abs/2601.1",),
        [
            {"slug": "voice-audio", "label": "Voice", "keywords": ("speech", "whisper", "tts")},
            {"slug": "misc", "label": "Misc", "keywords": ()},
        ],
    ),
]


def test_compiled_matches_direct_on_corpus():
    for text, links, rules in CORPUS:
        direct = classify_text(text, links, rules=rules)
        compiled = classify_compiled(text, links, compile_rules(rules))
        assert compiled == direct


def test_compiled_reuses_across_rows():
    compiled_by_rules: dict[int, CompiledRules] = {}
    for text, links, rules in CORPUS:
        key = id(rules)
        if key not in compiled_by_rules:
            compiled_by_rules[key] = compile_rules(rules)
        compiled = compiled_by_rules[key]
        assert classify_compiled(text, links, compiled) == classify_text(text, links, rules=rules)
