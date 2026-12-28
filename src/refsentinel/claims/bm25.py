"""Small, dependency-free BM25 (Okapi) for ranking a paper's sentences against a claim."""

from __future__ import annotations

import math
import re
from collections import Counter

_TOKEN = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*")  # Unicode-aware: keeps TNF-α, IL-1β
STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "these",
        "this",
        "those",
        "to",
        "was",
        "were",
        "which",
        "with",
        "we",
        "our",
        "not",
        "no",
        "than",
        "also",
        "may",
        "can",
    ]
)


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOP]


def rank(query: str, sentences: list[str], k1: float = 1.2, b: float = 0.75) -> list[int]:
    """Sentence indexes, best first."""
    docs = [tokens(s) for s in sentences]
    if not docs:
        return []
    n = len(docs)
    avg = sum(map(len, docs)) / n or 1.0
    df: Counter[str] = Counter(t for d in docs for t in set(d))
    q = tokens(query)
    scores = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for t in q:
            if t in tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(d) / avg))
        scores.append(s)
    return sorted(range(n), key=lambda i: -scores[i])


def split_sentences(text: str) -> list[str]:
    """Split abstract or full text into sentences (good enough for ranking)."""
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z(\[])", text)
    return [p.strip() for p in parts if len(p.strip()) > 20]
