"""Load SciFact and Citation-Integrity into one format: (claim, evidence sentences, label).

Label mapping
- SciFact: SUPPORT -> SUPPORTS, CONTRADICT -> MISREPRESENTS, no evidence -> UNRELATED
- Citation-Integrity (Sarol et al., Bioinformatics 2024): ACCURATE -> SUPPORTS; every
  error type (CONTRADICT, NOT_SUBSTANTIATE, OVERSIMPLIFY, MISQUOTE, INDIRECT, ETIQUETTE)
  -> MISREPRESENTS, matching the paper's NOT_ACCURATE class; no evidence -> UNRELATED
  (the paper's IRRELEVANT class).

Evidence for every example, including UNRELATED, is the top-k BM25 sentences from the
cited text, so the model cannot learn the "empty evidence means NEI" shortcut that
inflates SciFact NEI scores. Gold rationale sentences are always included in training
(and in "oracle" evaluation, which isolates classifier error from retrieval error).
Citation-Integrity cites whole full texts (hundreds of sentences), so BM25 recall of a
gold sentence is limited: on CI test, 43% at k=5, 54% at k=8, 59% at k=10. K=8.

RETRIEVAL picks the strategy that fills the evidence (REFSENTINEL_RETRIEVAL or train.py
--retrieval): "bm25" (the original model) or "hybrid" (BM25 + embeddings, reciprocal rank
fusion; 64.9% gold hit@8 on CI test, see bench/results/claims-retrieval.md). A verifier must
be evaluated and served with the strategy it was trained on.

HealthVer (Sarrouti et al., Findings of EMNLP 2021; evaluation, and training only with
train.py --healthver, which uses the train split alone): Supports ->
SUPPORTS, Refutes -> MISREPRESENTS, Neutral -> UNRELATED. HealthVer's Neutral means the
on-topic passage neither supports nor refutes the claim, which is close to, but not the same
as, a citation to an irrelevant paper.

Licences: SciFact is CC BY-NC 2.0, Citation-Integrity is MIT, HealthVer is CC BY 4.0.
None is redistributed in this repository; `data/raw/` is git-ignored.
"""

from __future__ import annotations

import ast
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import bm25

# REFSENTINEL_DATA lets the Kaggle notebook point at its own working directory
RAW = Path(os.getenv("REFSENTINEL_DATA") or Path(__file__).resolve().parents[3] / "data" / "raw")
SCIFACT = RAW / "scifact" / "data"
CITINT = RAW / "citint" / "Citation-Integrity-main" / "Data" / "multivers-format"
HEALTHVER = RAW / "healthver"  # healthver_{train,dev,test}.csv from github.com/sarrouti/HealthVer
K = 8
RETRIEVAL = os.getenv("REFSENTINEL_RETRIEVAL") or "bm25"


@dataclass
class Example:
    id: str
    claim: str
    evidence: list[str]
    label: str
    source: str
    has_gold: bool = False  # the dataset marks rationale sentences for this example
    gold_retrieved: bool = False  # retrieval top-k (without injection) contains one of them
    gold_pos: tuple[int, ...] = ()  # 0-based positions of gold sentences within `evidence`


_REFNUM = r"[\d\s,;–-]*"


def _clean_claim(c: str) -> str:
    c = re.sub(r"<\|[^|]*\|>", " ", c)
    c = re.sub(r"<CITATION_MARKER>.*?</CITATION_MARKER>", " ", c)
    # bracketed reference numbers or brackets emptied by marker removal: [3], [ , 6, 24–30], ( )
    c = re.sub(rf"[\[(]\s*{_REFNUM}\s*[\])]", " ", c)
    c = re.sub(rf"[\[(]\s*{_REFNUM}$", "", c)  # an unclosed trailing list: "... [ ,7"
    c = re.sub(r"\s+([,.;:])", r"\1", c)
    return re.sub(r"\s+", " ", c).strip()


def _evidence(
    claim: str, sents: list[str], gold: list[int], train: bool, k: int = K
) -> tuple[list[str], bool, tuple[int, ...]]:
    if RETRIEVAL == "bm25":
        order = bm25.rank(claim, sents)
    else:
        from . import retrieve

        order = retrieve.rank(claim, sents, RETRIEVAL)
    gold = [i for i in gold if i < len(sents)]
    # training: gold sentences first, then retrieval fill; evaluation: retrieval only. Capped
    # at k, then put back in document order. (With bm25, unchanged from the first model.)
    picked = sorted(list(dict.fromkeys((gold if train else []) + order))[:k])
    gold_set = set(gold)
    pos = tuple(j for j, i in enumerate(picked) if i in gold_set)
    return [sents[i] for i in picked], bool(set(order[:k]) & set(gold)), pos


def _jsonl(path: Path) -> list[dict]:  # type: ignore[type-arg]
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", s.lower()).strip()


def scifact(split: str, train: bool | None = None) -> list[Example]:
    train = split == "train" if train is None else train
    corpus = {str(d["doc_id"]): d["abstract"] for d in _jsonl(SCIFACT / "corpus.jsonl")}
    # upstream SciFact repeats a few (claim, doc) pairs across train and dev: drop them from dev
    seen = set()
    if split != "train":
        seen = {
            (_norm(c["claim"]), str(d))
            for c in _jsonl(SCIFACT / "claims_train.jsonl")
            for d in c.get("cited_doc_ids") or []
        }
    out = []
    for c in _jsonl(SCIFACT / f"claims_{split}.jsonl"):
        ev = c.get("evidence") or {}
        for doc in c.get("cited_doc_ids") or []:
            if (_norm(c["claim"]), str(doc)) in seen:
                continue
            sents = corpus.get(str(doc))
            if not sents:
                continue
            rats = ev.get(str(doc)) or []
            gold = [i for r in rats for i in r["sentences"]]
            label = {"SUPPORT": "SUPPORTS", "CONTRADICT": "MISREPRESENTS"}.get(
                rats[0]["label"] if rats else "", "UNRELATED"
            )
            evidence, hit, pos = _evidence(c["claim"], sents, gold, train)
            out.append(
                Example(
                    f"sf-{split}-{c['id']}-{doc}",
                    c["claim"],
                    evidence,
                    label,
                    "scifact",
                    bool(gold),
                    hit,
                    pos,
                )
            )
    return out


def _ci_sentences(doc: dict) -> list[str]:  # type: ignore[type-arg]
    a = doc.get("abstract")
    if isinstance(a, str):
        try:
            a = ast.literal_eval(a)
        except (ValueError, SyntaxError):
            a = [a]
    return [s for s in (a or []) if isinstance(s, str) and s.strip()]


@dataclass
class Pool:
    """A claim with every sentence of its cited abstracts, before any retrieval."""

    id: str
    claim: str
    sentences: list[str]
    gold: list[int]  # indexes into `sentences` of the annotated rationale sentences
    label: str


def citation_integrity_pools(split: str) -> list[Pool]:
    corpus = {str(d["doc_id"]): _ci_sentences(d) for d in _jsonl(CITINT / "corpus.jsonl")}
    out = []
    for c in _jsonl(CITINT / f"claims-{split}.jsonl"):
        ev = c.get("evidence") or {}
        sents: list[str] = []
        gold: list[int] = []
        for doc in c.get("cited_doc_ids") or []:
            base = len(sents)
            ds = corpus.get(str(doc), [])
            sents += ds
            for r in ev.get(str(doc)) or []:
                gold += [base + i for i in r["sentences"]]
        labels = {r["label"] for rs in ev.values() for r in rs}
        if not labels or labels <= {"IRRELEVANT"}:
            label = "UNRELATED"
        elif labels == {"ACCURATE"}:
            label = "SUPPORTS"
        else:
            label = "MISREPRESENTS"
        if sents:
            gold = [i for i in gold if i < len(sents)]
            out.append(Pool(f"ci-{split}-{c['id']}", _clean_claim(c["claim"]), sents, gold, label))
    return out


def citation_integrity(split: str, train: bool | None = None) -> list[Example]:
    train = split == "train" if train is None else train
    out = []
    for p in citation_integrity_pools(split):
        evidence, hit, pos = _evidence(p.claim, p.sentences, p.gold, train)
        out.append(Example(p.id, p.claim, evidence, p.label, "citint", bool(p.gold), hit, pos))
    return out


def healthver(split: str) -> list[Example]:
    """HealthVer claims against their evidence passage (train only with train.py --healthver)."""
    import csv

    mapping = {"supports": "SUPPORTS", "refutes": "MISREPRESENTS", "neutral": "UNRELATED"}
    out = []
    with open(HEALTHVER / f"healthver_{split}.csv", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            label = mapping.get((row.get("label") or "").strip().lower())
            sents = bm25.split_sentences(row.get("evidence") or "")
            if not label or not sents or not (row.get("claim") or "").strip():
                continue
            evidence, _, _ = _evidence(row["claim"], sents, [], train=False)
            out.append(
                Example(
                    f"hv-{split}-{row['id']}", row["claim"].strip(), evidence, label, "healthver"
                )
            )
    return out
