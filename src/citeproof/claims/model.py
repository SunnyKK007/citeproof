"""The claim-support classifier: a biomedical encoder fine-tuned as a cross-encoder.

Needs the optional ML dependencies: pip install "citeproof-bio[claims]".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import LABELS

BASE_MODEL = "michiyasunaga/BioLinkBERT-base"  # Apache-2.0
# Hub PR #2 of BASE_MODEL adds model.safetensors (main ships only pytorch_model.bin, which
# transformers refuses to torch.load on torch < 2.6). Pinned so the run is reproducible.
BASE_REVISION = "a9e582bc5b87540b88661479ccdc4a96868f9c20"
MAX_LEN = 512  # BERT's limit; fits 8 evidence sentences


def device() -> Any:
    import torch

    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def encode(tok: Any, claims: list[str], evidence: list[list[str]]) -> Any:
    # longest_first, not only_second: some Citation-Integrity claims alone exceed MAX_LEN,
    # and only_second raises on them. For normal short claims only the evidence is cut.
    return tok(
        claims,
        [" ".join(e) for e in evidence],
        truncation="longest_first",
        max_length=MAX_LEN,
        padding=True,
        return_tensors="pt",
    )


def load_base(**kwargs: Any) -> tuple[Any, Any]:
    """Tokenizer and classification model for BASE_MODEL, preferring the safetensors revision."""
    import os

    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    smoke = os.getenv("CITEPROOF_SMOKE_MODEL")  # tiny stand-in model for an end-to-end dry run
    if smoke:
        return (
            AutoTokenizer.from_pretrained(smoke),
            AutoModelForSequenceClassification.from_pretrained(smoke, **kwargs),
        )
    try:
        opts: dict[str, Any] = {"revision": BASE_REVISION, "use_safetensors": True}
        tok = AutoTokenizer.from_pretrained(BASE_MODEL, **opts)
        model = AutoModelForSequenceClassification.from_pretrained(BASE_MODEL, **opts, **kwargs)
    except Exception as e:  # revision gone: fall back to main (fine on torch >= 2.6)
        print(f"safetensors revision unavailable ({e!r}); loading main", flush=True)
        tok = AutoTokenizer.from_pretrained(BASE_MODEL)
        model = AutoModelForSequenceClassification.from_pretrained(BASE_MODEL, **kwargs)
    return tok, model


@dataclass
class Prediction:
    label: str
    probs: dict[str, float]


def trained_retrieval(path: str | Path) -> str:
    """Evidence strategy a checkpoint was trained on (results.json); it must be served the
    same way. Checkpoints from before the option existed were trained on bm25."""
    res = Path(path) / "results.json"
    data = json.loads(res.read_text()) if res.exists() else {}
    return str(data.get("retrieval") or "bm25")


class Verifier:
    """Load a fine-tuned checkpoint directory and classify (claim, evidence) pairs."""

    def __init__(self, path: str | Path) -> None:
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.path = Path(path)
        self.tok = AutoTokenizer.from_pretrained(self.path)
        self.model = AutoModelForSequenceClassification.from_pretrained(self.path).eval()
        meta = self.path / "calibration.json"
        self.temperature = json.loads(meta.read_text())["temperature"] if meta.exists() else 1.0
        self.retrieval = trained_retrieval(self.path)

    def logits(self, claims: list[str], evidence: list[list[str]], batch: int = 16) -> Any:
        import torch

        out = []
        with torch.no_grad():
            for i in range(0, len(claims), batch):
                enc = encode(self.tok, claims[i : i + batch], evidence[i : i + batch])
                out.append(self.model(**enc).logits.float())
        return torch.cat(out) if out else torch.zeros((0, len(LABELS)))

    def predict(self, claims: list[str], evidence: list[list[str]]) -> list[Prediction]:
        import torch

        probs = torch.softmax(self.logits(claims, evidence) / self.temperature, dim=-1)
        return [
            Prediction(
                LABELS[int(p.argmax())],
                {lab: round(float(p[j]), 4) for j, lab in enumerate(LABELS)},
            )
            for p in probs
        ]
