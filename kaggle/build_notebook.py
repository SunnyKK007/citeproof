"""Generate the Kaggle training notebook from the package source, so the notebook always
trains exactly the code in this repository.

    python kaggle/build_notebook.py                     # BM25 evidence (the first model)
    python kaggle/build_notebook.py --retrieval hybrid  # hybrid evidence, separate notebook
    python kaggle/build_notebook.py --v2                # v2: + HealthVer + synthetic negatives
    python kaggle/build_notebook.py --synth             # synthetic hard negatives on a GPU

--v2 writes only kaggle/refsentinel_claim_verifier_v2.ipynb and --synth only
kaggle/refsentinel_synth_hard_negatives.ipynb; neither touches the other notebooks.
"""

import argparse
import json
import sys
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--retrieval", choices=["bm25", "hybrid"], default="bm25")
ap.add_argument("--v2", action="store_true", help="emit only the v2 notebook")
ap.add_argument("--synth", action="store_true", help="emit only the synthetic-data notebook")
ARGS = ap.parse_args()
RETRIEVAL = ARGS.retrieval
HYBRID = RETRIEVAL == "hybrid"
NAME = "claim-verifier-hybrid" if HYBRID else "claim-verifier"

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "refsentinel" / "claims"
FILES = ["__init__.py", "bm25.py", "datasets.py", "model.py", "train.py"]
if HYBRID:
    FILES.append("retrieve.py")


def _lines(text: str) -> list[str]:
    """Split on newlines only: str.splitlines also breaks on U+2028 and similar characters,
    which Jupyter then treats as line ends inside a string literal."""
    parts = text.strip().split("\n")
    return [p + "\n" for p in parts[:-1]] + [parts[-1]]


def md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": _lines(text)}


def code(text: str) -> dict:
    return {
        "cell_type": "code",
        "metadata": {},
        "execution_count": None,
        "outputs": [],
        "source": _lines(text),
    }


def build_v2() -> Path:
    """v2 notebook: SciFact + HealthVer + Citation-Integrity train + synthetic hard negatives,
    data supplied as a (private) Kaggle dataset; selection still on Citation-Integrity dev."""
    name = "claim-verifier-v2" + ("-hybrid" if HYBRID else "")
    files = ["__init__.py", "bm25.py", "datasets.py", "model.py", "train.py"]
    if HYBRID:
        files.append("retrieve.py")
    env = (
        "cd /kaggle/working\n"
        "export PYTHONPATH=/kaggle/working/src REFSENTINEL_DATA=/kaggle/working/data/raw\n"
        "export TOKENIZERS_PARALLELISM=false HF_HUB_DISABLE_TELEMETRY=1\n"
    )
    cells = [
        md(f"""
# RefSentinel: train the claim-support verifier, v2

Fine-tunes BioLinkBERT-base to decide whether a cited paper **supports**, **misrepresents**
or is **unrelated** to a claim. v2 trains on SciFact train + **HealthVer train** +
Citation-Integrity train + **synthetic hard negatives** (claims rewritten by an open LLM
with one named distortion, kept only when an independent second call did not judge them
supported; built from training examples only by `python -m refsentinel.claims.synth`, e.g. with
Qwen3-14B in `refsentinel_synth_hard_negatives.ipynb`; the model is recorded on every row). Model selection and temperature scaling stay on
Citation-Integrity dev. Reported, never used for selection: SciFact dev, Citation-Integrity
test, HealthVer dev (every epoch) and HealthVer test. Evidence retrieval: {RETRIEVAL}.

**Before running:**
1. Run `refsentinel_synth_hard_negatives.ipynb` first. Then here: **Add Input > Your Work >**
   that notebook, so its `hard_negatives.jsonl` output is an input.
2. The training data (SciFact, Citation-Integrity, HealthVer) is downloaded from the original
   sources at pinned versions if it is not attached; an attached copy is used instead.
3. Settings, Accelerator: **GPU T4 x2**; Internet: **On** (data and BioLinkBERT).
4. **Save Version > Save & Run All (Commit)**. The training set is several times larger
   than v1's, so expect a correspondingly longer run. Download `{name}.zip` from the
   saved version's **Output** tab.

Data licences: SciFact CC BY-NC 2.0, Citation-Integrity MIT, HealthVer CC BY 4.0.
BioLinkBERT: Apache-2.0.
"""),
        code("""
!nvidia-smi --query-gpu=name,memory.total --format=csv
import torch, transformers
print("torch", torch.__version__, "| transformers", transformers.__version__)
assert torch.cuda.is_available(), "Turn on a GPU: Settings > Accelerator > GPU T4 x2"
cap = torch.cuda.get_device_capability()
assert cap[0] >= 7, f"GPU compute capability {cap} unsupported; choose GPU T4 x2, not P100"
"""),
        code("""
# Find the uploaded files under /kaggle/input and link them into the layout the loaders read.
import json, os
from pathlib import Path

import zipfile

ROOTS = [Path("/kaggle/input")]

def _walk(root):
    for d, _, files in os.walk(root, followlinks=True):
        if "__MACOSX" in d:
            continue
        for f in files:
            yield Path(d) / f

# Kaggle normally unpacks an uploaded zip, but a zip inside the upload stays packed: unpack it.
for z in [p for p in _walk("/kaggle/input") if p.suffix == ".zip"]:
    dest = Path("/tmp/refsentinel/unzipped") / z.stem
    if not dest.exists():
        print("unpacking", z)
        zipfile.ZipFile(z).extractall(dest)
    ROOTS.append(dest)

def _show_inputs():
    print("Files under /kaggle/input (first 60):")
    for i, p in enumerate(_walk("/kaggle/input")):
        if i == 60:
            print("  ...")
            break
        print("  ", p)

import subprocess, tarfile

# If the data is not attached as an input, download it from the original sources (pinned).
SOURCES = {
    "scifact/data.tar.gz": "https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz",
    **{f"citint/Citation-Integrity-main/Data/multivers-format/{f}":
       "https://raw.githubusercontent.com/ScienceNLP-Lab/Citation-Integrity/"
       f"e9823957bb263db9ae402351b76d88ff1a723712/Data/multivers-format/{f}"
       for f in ["claims-train.jsonl", "claims-dev.jsonl", "claims-test.jsonl", "corpus.jsonl"]},
    **{f"healthver/healthver_{s}.csv":
       "https://raw.githubusercontent.com/sarrouti/HealthVer/"
       f"b5feab16b849e78164ef30ea4f41972ebebc42c8/data/healthver_{s}.csv"
       for s in ["train", "dev", "test"]},
}
_downloaded = []

def _download():
    if _downloaded:
        return
    base = Path("/tmp/refsentinel/download")
    print("data not found in the inputs: downloading from the original sources")
    for rel, url in SOURCES.items():
        dst = base / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(dst), url], check=True)
            print("  ", rel)
        if rel.endswith(".tar.gz"):
            tarfile.open(dst).extractall(dst.parent)
    ROOTS.append(base)
    _downloaded.append(True)

def find(name):
    hits = sorted(p for r in ROOTS for p in _walk(r) if p.name == name)
    if not hits and name != "hard_negatives.jsonl":
        _download()  # needs Internet On
        hits = sorted(p for r in ROOTS for p in _walk(r) if p.name == name)
    if not hits:
        _show_inputs()
    assert hits, (f"{name} not found. For hard_negatives.jsonl: Add Input > Your Work > the "
                  "synthetic-data notebook (its output), or upload the file as a dataset.")
    if len(hits) > 1:
        print("several", name, "found, using", hits[0])
    return hits[0]

raw = Path("/kaggle/working/data/raw")
links = {
    raw / "scifact" / "data": find("claims_train.jsonl").parent,
    raw / "citint" / "Citation-Integrity-main" / "Data" / "multivers-format":
        find("claims-train.jsonl").parent,
    raw / "healthver": find("healthver_train.csv").parent,
    Path("/kaggle/working/data/synthetic/hard_negatives.jsonl"): find("hard_negatives.jsonl"),
}
for dst, src in links.items():
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    dst.symlink_to(src)
    print(dst, "->", src)
need = [raw / "scifact/data/corpus.jsonl", raw / "scifact/data/claims_dev.jsonl",
        raw / "citint/Citation-Integrity-main/Data/multivers-format/corpus.jsonl",
        raw / "citint/Citation-Integrity-main/Data/multivers-format/claims-test.jsonl",
        raw / "healthver/healthver_dev.csv", raw / "healthver/healthver_test.csv"]
missing = [str(p) for p in need if not p.exists()]
assert not missing, f"missing files: {missing}"
rows = {}
for line in open("/kaggle/working/data/synthetic/hard_negatives.jsonl", encoding="utf-8"):
    if line.strip():
        r = json.loads(line)
        rows[r["id"]] = r
kept = [r for r in rows.values() if r.get("status") == "kept"]
print(f"synthetic: {len(rows)} items, {len(kept)} kept")
assert kept, "the synthetic file has no kept items"
"""),
        code("""
import os
os.makedirs("/kaggle/working/src/refsentinel/claims", exist_ok=True)
open("/kaggle/working/src/refsentinel/__init__.py", "w").close()
"""),
    ]
    for f in files:
        body = (SRC / f).read_text()
        cells.append(code(f"%%writefile /kaggle/working/src/refsentinel/claims/{f}\n{body}"))
    cells += [
        code(
            "%%bash\n"
            + env
            + """python - <<'PY'
from collections import Counter
from refsentinel.claims import datasets as D
from refsentinel.claims.train import load_synthetic
jobs = [(D.scifact, ["train", "dev"]), (D.citation_integrity, ["train", "dev", "test"]),
        (D.healthver, ["train", "dev", "test"])]
for f, splits in jobs:
    for s in splits:
        ex = f(s)
        print(f.__name__, s, len(ex), dict(Counter(e.label for e in ex)))
syn = load_synthetic("/kaggle/working/data/synthetic/hard_negatives.jsonl")
print("synthetic", len(syn), dict(Counter(e.label for e in syn)))
PY
"""
        ),
        code(
            "%%bash\n"
            + env
            + "export PYTHONWARNINGS=ignore TRANSFORMERS_VERBOSITY=error HF_HUB_VERBOSITY=error\n"
            + "export REFSENTINEL_EMBED_CACHE=2000000\n"
            + f"python -u -m refsentinel.claims.train --out /kaggle/working/{name} --epochs 3 "
            + f"--retrieval {RETRIEVAL} --healthver "
            + "--synthetic /kaggle/working/data/synthetic/hard_negatives.jsonl\n"
        ),
        code(f"""
%%bash
cd /kaggle/working
cp data/synthetic/hard_negatives.jsonl {name}/synthetic_used.jsonl
zip -q -r {name}.zip {name}
ls -lh {name}.zip {name}
"""),
        code(f"""
import json
with open("/kaggle/working/{name}/results.json") as fh:
    r = json.load(fh)
print("retrieval", r.get("retrieval"), "| temperature", r["temperature"],
      "| train seconds", r["train_seconds"], "| train examples", r["train_examples"])
print("train sources", r.get("train_sources"))
print("epochs", r["history"])
splits = ["citint_test", "healthver_test", "scifact_dev", "healthver_dev", "citint_dev",
          "citint_test_oracle", "citint_dev_oracle"]
for split in splits:
    m = r.get(split, {{"error": "missing"}})
    if "error" in m:
        print(split, "ERROR", m["error"])
        continue
    print(f"{{split:19s}} n={{m['n']:4d}}  macro-F1 {{m['macro_f1']:.3f}}  "
          f"micro-F1 {{m['micro_f1']:.3f}}  ECE {{m['ece_before']:.3f}} -> {{m['ece_after']:.3f}}")
    for lab in ["SUPPORTS", "MISREPRESENTS", "UNRELATED"]:
        c = m["per_class"][lab]
        print(f"    {{lab:14s}} P {{c['precision']:.2f}}  R {{c['recall']:.2f}}  F1 {{c['f1-score']:.2f}}")
"""),
        md(f"""
**Done.** Download `{name}.zip` from the Output panel, unzip it into `~/refsentinel/models/`
so the folder is `~/refsentinel/models/{name}/`, and keep `results.json` (the numbers to
compare with v1: Citation-Integrity test macro-F1 0.488, HealthVer test 0.284).
`synthetic_used.jsonl` records exactly which synthetic items this model saw.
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
    suffix = "_hybrid" if HYBRID else ""
    out = ROOT / "kaggle" / f"refsentinel_claim_verifier_v2{suffix}.ipynb"
    out.write_text(json.dumps(nb, indent=1))
    return out


SYNTH_MODEL = "Qwen/Qwen3-14B-AWQ"  # Apache-2.0; 4-bit, fits a 16 GB T4


def build_synth() -> Path:
    """Synthetic hard negatives with an open model served by vLLM on Kaggle's free GPUs:
    synth.py runs unchanged against the local OpenAI-compatible server (provider "local")."""
    files = ["__init__.py", "bm25.py", "datasets.py", "judge.py", "synth.py"]
    env = (
        "export PYTHONPATH=/kaggle/working/src REFSENTINEL_DATA=/tmp/refsentinel/raw\n"
        f"export REFSENTINEL_LOCAL_MODEL={SYNTH_MODEL}\n"
    )
    out = "/kaggle/working/hard_negatives.jsonl"
    cells = [
        md(f"""
# RefSentinel: synthetic hard negatives on a free Kaggle GPU

Runs `python -m refsentinel.claims.synth` (the code in this repository, embedded below) against
an open model served by [vLLM](https://docs.vllm.ai) inside this notebook, so no paid API is
used. Model: `{SYNTH_MODEL}` (Apache-2.0), thinking turned off, JSON-schema output.

For each SUPPORTS example from the **train** splits (SciFact, Citation-Integrity, HealthVer)
the model rewrites the claim with one named distortion; a second, independent call (the
unchanged judge prompt, which never sees the original claim or the distortion) must then not
call the new claim supported, or the pair is dropped. Kept pairs are labelled MISREPRESENTS.

**Before running:**
1. No dataset is needed: with Internet on, the training data (SciFact, Citation-Integrity,
   HealthVer) is downloaded from the original sources at pinned versions. To resume an
   earlier run, add that run's output (**Add Input > Your Work >** this notebook) as an input.
2. Settings, Accelerator: **GPU T4 x2**; Internet: **On** (data, vLLM and the model).
3. **Save Version > Save & Run All (Commit)**. The run is resumable: if the session ends
   first, add this notebook's output as an input and run again; finished
   items are skipped. `LIMIT` in the run cell caps the number of source examples (0 = all,
   about 5,460).
4. For training, open the v2 notebook and **Add Input > Your Work >** this notebook, so it
   reads `hard_negatives.jsonl` straight from this output (also download a copy into
   `~/refsentinel/data/synthetic/`).
"""),
        code("""
!nvidia-smi --query-gpu=name,memory.total --format=csv
import torch
assert torch.cuda.is_available(), "Turn on a GPU: Settings > Accelerator > GPU T4 x2"
cap = torch.cuda.get_device_capability()
assert cap >= (7, 5), f"vLLM needs compute capability 7.5+ (got {cap}); choose GPU T4 x2"
print("GPUs:", torch.cuda.device_count())
"""),
        code("""
%%bash
# Installs the latest vLLM; pin a version here (e.g. vllm==X.Y.Z) if a release breaks on T4.
pip install -q -U vllm 2>&1 | tail -3
python -c "import vllm; print('vllm', vllm.__version__)"
"""),
        code(f"""
# Link the uploaded training data into the layout the loaders read (outside /kaggle/working,
# so it is not copied into the notebook's output); copy a previous run's file to resume.
import os, shutil
from pathlib import Path

import zipfile

ROOTS = [Path("/kaggle/input")]

def _walk(root):
    for d, _, files in os.walk(root, followlinks=True):
        if "__MACOSX" in d:
            continue
        for f in files:
            yield Path(d) / f

# Kaggle normally unpacks an uploaded zip, but a zip inside the upload stays packed: unpack it.
for z in [p for p in _walk("/kaggle/input") if p.suffix == ".zip"]:
    dest = Path("/tmp/refsentinel/unzipped") / z.stem
    if not dest.exists():
        print("unpacking", z)
        zipfile.ZipFile(z).extractall(dest)
    ROOTS.append(dest)

def _show_inputs():
    print("Files under /kaggle/input (first 60):")
    for i, p in enumerate(_walk("/kaggle/input")):
        if i == 60:
            print("  ...")
            break
        print("  ", p)

import subprocess, tarfile

# If the data is not attached as an input, download it from the original sources (pinned).
SOURCES = {{
    "scifact/data.tar.gz": "https://scifact.s3-us-west-2.amazonaws.com/release/latest/data.tar.gz",
    **{{f"citint/Citation-Integrity-main/Data/multivers-format/{{f}}":
       "https://raw.githubusercontent.com/ScienceNLP-Lab/Citation-Integrity/"
       f"e9823957bb263db9ae402351b76d88ff1a723712/Data/multivers-format/{{f}}"
       for f in ["claims-train.jsonl", "claims-dev.jsonl", "claims-test.jsonl", "corpus.jsonl"]}},
    **{{f"healthver/healthver_{{s}}.csv":
       "https://raw.githubusercontent.com/sarrouti/HealthVer/"
       f"b5feab16b849e78164ef30ea4f41972ebebc42c8/data/healthver_{{s}}.csv"
       for s in ["train", "dev", "test"]}},
}}
_downloaded = []

def _download():
    if _downloaded:
        return
    base = Path("/tmp/refsentinel/download")
    print("data not found in the inputs: downloading from the original sources")
    for rel, url in SOURCES.items():
        dst = base / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists():
            subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(dst), url], check=True)
            print("  ", rel)
        if rel.endswith(".tar.gz"):
            tarfile.open(dst).extractall(dst.parent)
    ROOTS.append(base)
    _downloaded.append(True)

def find(name, required=True):
    hits = sorted(p for r in ROOTS for p in _walk(r) if p.name == name)
    if not hits and required:
        _download()  # needs Internet On
        hits = sorted(p for r in ROOTS for p in _walk(r) if p.name == name)
    if not hits and required:
        _show_inputs()
    assert hits or not required, (f"{{name}} not found under /kaggle/input. Check the Input "
                                  "panel lists your dataset (Add Input > Your Datasets).")
    return hits[0] if hits else None

raw = Path("/tmp/refsentinel/raw")
links = {{
    raw / "scifact" / "data": find("claims_train.jsonl").parent,
    raw / "citint" / "Citation-Integrity-main" / "Data" / "multivers-format":
        find("claims-train.jsonl").parent,
    raw / "healthver": find("healthver_train.csv").parent,
}}
for dst, src in links.items():
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    dst.symlink_to(src)
    print(dst, "->", src)
prev = find("hard_negatives.jsonl", required=False)
if prev and not Path("{out}").exists():
    shutil.copy(prev, "{out}")
    print("resuming from", prev)
"""),
        code("""
import os
os.makedirs("/kaggle/working/src/refsentinel/claims", exist_ok=True)
open("/kaggle/working/src/refsentinel/__init__.py", "w").close()
"""),
    ]
    for f in files:
        body = (SRC / f).read_text()
        cells.append(code(f"%%writefile /kaggle/working/src/refsentinel/claims/{f}\n{body}"))
    cells += [
        code(f"""
%%bash
# Start the OpenAI-compatible server in the background and wait until it answers.
# Both T4s via tensor parallelism; half precision (T4 has no bf16).
cd /tmp
nohup vllm serve {SYNTH_MODEL} --port 8000 --dtype half --tensor-parallel-size 2 \\
    --max-model-len 4096 --gpu-memory-utilization 0.90 > /tmp/vllm.log 2>&1 &
for i in $(seq 1 120); do
    if curl -sf localhost:8000/v1/models > /dev/null; then echo "server up after $((i*10)) s"; exit 0; fi
    sleep 10
done
tail -50 /tmp/vllm.log; echo "server did not start"; exit 1
"""),
        code(
            "%%bash\n"
            + env
            + "cd /kaggle/working\n"
            + "# Smoke test: 5 source examples, then look at the rows.\n"
            + "python -u -m refsentinel.claims.synth --provider local --limit 5 --concurrency 4 "
            + f"--out {out}\n"
            + f"tail -2 {out} | cut -c1-600\n"
        ),
        code(
            "%%bash\n"
            + env
            + "cd /kaggle/working\n"
            + "LIMIT=0  # source examples (0 = all); the sample is stable, so raising it extends it\n"
            + "python -u -m refsentinel.claims.synth --provider local --concurrency 16 "
            + f'--limit "$LIMIT" --out {out} 2>&1 | grep -v " done: " | tail -40\n'
        ),
        code(f"""
import json
from collections import Counter
rows = {{}}
for line in open("{out}", encoding="utf-8"):
    if line.strip():
        r = json.loads(line)
        rows[r["id"]] = r
final = list(rows.values())
print("items", len(final), dict(Counter(r["status"] for r in final)))
kept = [r for r in final if r["status"] == "kept"]
print("kept by source", dict(Counter(r["source"] for r in kept)))
print("kept by distortion", dict(Counter(r["distortion"] for r in kept)))
print("check label of kept", dict(Counter(r["check"]["label"] for r in kept)))
"""),
        md(f"""
**Done.** Download `hard_negatives.jsonl` from the Output tab. Model `{SYNTH_MODEL}` is
recorded on every row, and its prompt hash differs from the Groq pilot's, so the two sets
never mix in the cache. Every kept row keeps the check's label, so items the check called
UNRELATED rather than MISREPRESENTS can be filtered out before training if wanted.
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
    path = ROOT / "kaggle" / "refsentinel_synth_hard_negatives.ipynb"
    path.write_text(json.dumps(nb, indent=1))
    return path


if ARGS.synth:
    print("wrote", build_synth())
    sys.exit(0)


if ARGS.v2:
    print("wrote", build_v2())
    sys.exit(0)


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
# RefSentinel: train the claim-support verifier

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
os.makedirs("/kaggle/working/src/refsentinel/claims", exist_ok=True)
open("/kaggle/working/src/refsentinel/__init__.py", "w").close()
"""),
]
for name in FILES:
    body = (SRC / name).read_text()
    cells.append(code(f"%%writefile /kaggle/working/src/refsentinel/claims/{name}\n{body}"))
cells += [
    code("""
%%bash
cd /kaggle/working
export PYTHONPATH=/kaggle/working/src REFSENTINEL_DATA=/kaggle/working/data/raw
export TOKENIZERS_PARALLELISM=false HF_HUB_DISABLE_TELEMETRY=1
python - <<'PY'
from collections import Counter
from refsentinel.claims import datasets as D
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
export PYTHONPATH=/kaggle/working/src REFSENTINEL_DATA=/kaggle/working/data/raw
export TOKENIZERS_PARALLELISM=false HF_HUB_DISABLE_TELEMETRY=1
export PYTHONWARNINGS=ignore TRANSFORMERS_VERBOSITY=error HF_HUB_VERBOSITY=error
export REFSENTINEL_EMBED_CACHE=2000000
python -u -m refsentinel.claims.train --out /kaggle/working/NAME --epochs 3 --retrieval RETRIEVAL_VALUE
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
`~/refsentinel/models/` so the folder is `~/refsentinel/models/NAME/`.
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
out = ROOT / "kaggle" / f"refsentinel_claim_verifier{suffix}.ipynb"
out.write_text(text)
print("wrote", out)
