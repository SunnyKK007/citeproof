"""Generate the Kaggle training notebook from the package source, so the notebook always
trains exactly the code in this repository.

    python kaggle/build_notebook.py                     # BM25 evidence (the first model)
    python kaggle/build_notebook.py --retrieval hybrid  # hybrid evidence, separate notebook
"""

import argparse
import json
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--retrieval", choices=["bm25", "hybrid"], default="bm25")
RETRIEVAL = ap.parse_args().retrieval
HYBRID = RETRIEVAL == "hybrid"
NAME = "claim-verifier-hybrid" if HYBRID else "claim-verifier"

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "citeproof" / "claims"
FILES = ["__init__.py", "bm25.py", "datasets.py", "model.py", "train.py"]
if HYBRID:
    FILES.append("retrieve.py")


def md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": text.strip().splitlines(True)}


def code(text: str) -> dict:
    return {
        "cell_type": "code",
        "metadata": {},
        "execution_count": None,
        "outputs": [],
        "source": text.strip().splitlines(True),
    }


HYBRID_NOTE = (
    """
**This run: hybrid evidence.** Evidence sentences are chosen by hybrid search (BM25 keyword +
bge-small embeddings, reciprocal rank fusion) instead of BM25 alone. Hybrid finds a gold
evidence sentence in the top 8 for 64.9% of Citation-Integrity test claims vs 54.2% for BM25,
but the BM25-trained model did not benefit (it never saw hybrid evidence in training). This
run trains on hybrid evidence so the two match. Embeddings run on the GPU (bge-small, MIT,
pinned revision, about 5-10 extra minutes). Output: `claim-verifier-hybrid.zip`.
"""
    if HYBRID
    else ""
)

cells = [
    md(
        """
# CiteProof: train the claim-support verifier

Fine-tunes BioLinkBERT-base to decide whether a cited paper **supports**, **misrepresents**
or is **unrelated** to a claim. Trains on SciFact + Citation-Integrity, picks the best epoch
and fits temperature scaling on Citation-Integrity dev, then reports SciFact dev and the
Citation-Integrity test split (published best: 0.59 micro-F1, Sarol et al. 2024), plus
"oracle" scores with the gold evidence supplied, to separate retrieval from classification.

**Before running:** Settings, Accelerator: **GPU T4 x2** (not P100: current PyTorch no longer
supports it); Internet: **On**. Then use **Save Version > Save & Run All (Commit)** so the run
survives a closed tab. It takes about 30-50 minutes. Open the saved version and download
`ZIPNAME` from its **Output** tab.

Data licences: SciFact CC BY-NC 2.0, Citation-Integrity MIT. BioLinkBERT: Apache-2.0.
"""
        + HYBRID_NOTE
    ),
    code("""
!nvidia-smi --query-gpu=name,memory.total --format=csv
import torch, transformers
print("torch", torch.__version__, "| transformers", transformers.__version__)
print("cuda", torch.cuda.is_available())
assert torch.cuda.is_available(), "Turn on a GPU: Settings > Accelerator > GPU T4 x2"
cap = torch.cuda.get_device_capability()
assert cap[0] >= 7, f"GPU compute capability {cap} unsupported; choose GPU T4 x2, not P100"
"""),
    code("""
%%bash
set -e
mkdir -p /kaggle/working/data/raw/scifact /kaggle/working/data/raw/citint
cd /kaggle/working/data/raw
SCIFACT=https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz
curl -fsSL --retry 3 -o scifact/data.tar.gz "$SCIFACT"
tar -xzf scifact/data.tar.gz -C scifact
# Citation-Integrity (MIT), pinned commit; only the four files the loader reads
CI=https://raw.githubusercontent.com/ScienceNLP-Lab/Citation-Integrity/e9823957bb263db9ae402351b76d88ff1a723712/Data/multivers-format
D=citint/Citation-Integrity-main/Data/multivers-format
mkdir -p $D
for f in claims-train.jsonl claims-dev.jsonl claims-test.jsonl corpus.jsonl; do
  curl -fsSL --retry 3 -o $D/$f "$CI/$f"
done
ls -l scifact/data $D
"""),
    code("""
import os
os.makedirs("/kaggle/working/src/citeproof/claims", exist_ok=True)
open("/kaggle/working/src/citeproof/__init__.py", "w").close()
"""),
]
for name in FILES:
    body = (SRC / name).read_text()
    cells.append(code(f"%%writefile /kaggle/working/src/citeproof/claims/{name}\n{body}"))
cells += [
    code("""
%%bash
cd /kaggle/working
export PYTHONPATH=/kaggle/working/src CITEPROOF_DATA=/kaggle/working/data/raw
export TOKENIZERS_PARALLELISM=false HF_HUB_DISABLE_TELEMETRY=1
python - <<'PY'
from collections import Counter
from citeproof.claims import datasets as D
jobs = [(D.scifact, ["train", "dev"]), (D.citation_integrity, ["train", "dev", "test"])]
for f, splits in jobs:
    for s in splits:
        ex = f(s)
        print(f.__name__, s, len(ex), dict(Counter(e.label for e in ex)))
PY
"""),
    code("""
%%bash
cd /kaggle/working
export PYTHONPATH=/kaggle/working/src CITEPROOF_DATA=/kaggle/working/data/raw
export TOKENIZERS_PARALLELISM=false HF_HUB_DISABLE_TELEMETRY=1
export PYTHONWARNINGS=ignore TRANSFORMERS_VERBOSITY=error HF_HUB_VERBOSITY=error
export CITEPROOF_EMBED_CACHE=2000000
python -u -m citeproof.claims.train --out /kaggle/working/NAME --epochs 3 --retrieval RETRIEVAL_VALUE
"""),
    code("""
%%bash
cd /kaggle/working
zip -q -r NAME.zip NAME
ls -lh NAME.zip NAME
"""),
    code("""
import json
with open("/kaggle/working/NAME/results.json") as fh:
    r = json.load(fh)
print("retrieval", r.get("retrieval"), "| temperature", r["temperature"],
      "| train seconds", r["train_seconds"])
print("epochs", r["history"])
splits = ["citint_test", "scifact_dev", "citint_dev", "citint_test_oracle", "citint_dev_oracle"]
for split in splits:
    m = r.get(split, {"error": "missing"})
    if "error" in m:
        print(split, "ERROR", m["error"])
        continue
    print(f"{split:19s} n={m['n']:4d}  macro-F1 {m['macro_f1']:.3f}  micro-F1 {m['micro_f1']:.3f}  "
          f"ECE {m['ece_before']:.3f} -> {m['ece_after']:.3f}  "
          f"gold recall@8 {m['gold_recall_at_k']:.2f}")
    for lab in ["SUPPORTS", "MISREPRESENTS", "UNRELATED"]:
        c = m["per_class"][lab]
        print(f"    {lab:14s} P {c['precision']:.2f}  R {c['recall']:.2f}  F1 {c['f1-score']:.2f}")
"""),
    md("""
**Done.** Download `ZIPNAME` from the Output panel (right side), then unzip it into
`~/citeproof/models/` so the folder is `~/citeproof/models/NAME/`.
Also copy `results.json` from it; those are the numbers for the README.
"""),
]
nb = {
    "cells": cells,
    "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python"},
    },
    "nbformat": 4,
    "nbformat_minor": 5,
}
text = json.dumps(nb, indent=1)
text = text.replace("ZIPNAME", f"{NAME}.zip").replace("RETRIEVAL_VALUE", RETRIEVAL)
text = text.replace("/kaggle/working/NAME", f"/kaggle/working/{NAME}")
text = text.replace("NAME.zip NAME", f"{NAME}.zip {NAME}").replace(
    "models/NAME/", f"models/{NAME}/"
)
suffix = "_hybrid" if HYBRID else ""
out = ROOT / "kaggle" / f"citeproof_claim_verifier{suffix}.ipynb"
out.write_text(text)
print("wrote", out)
