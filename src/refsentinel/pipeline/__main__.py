"""refsentinel-pipeline: run the daily lake build, inspect it, or look up an identifier.

python -m refsentinel.pipeline run --pubmed-files 3
python -m refsentinel.pipeline status
python -m refsentinel.pipeline lookup 10.1016/s0140-6736(97)11096-0
python -m refsentinel.pipeline install-index      # copy the index to ~/.cache for the checker
python -m refsentinel.pipeline fetch-index        # or download the one the daily job publishes

Only `fetch-index` and `lookup` work without the `pipeline` extra (duckdb, pyarrow).
"""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
from pathlib import Path

from ..retractions import RetractionIndex
from .lake import Lake

INDEX_URL = "https://github.com/SunnyKK007/refsentinel/releases/download/retraction-index/retractions.sqlite"
CACHE = Path.home() / ".cache/refsentinel/retractions.sqlite"


def fetch_index(url: str = INDEX_URL, dest: Path = CACHE) -> Path:
    """Download the published index, check it opens, then swap it in atomically."""
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".download")
    with httpx.stream("GET", url, follow_redirects=True, timeout=120) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    meta = RetractionIndex(tmp).meta()  # raises if the file is not a valid index
    if not meta.get("counts"):
        raise ValueError("downloaded index has no build metadata")
    tmp.replace(dest)
    return dest


def _positive(v: str) -> int:
    n = int(v)
    if n < 1:  # 0 would slice [-0:], i.e. every update file PubMed has
        raise argparse.ArgumentTypeError("must be 1 or more")
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="refsentinel-pipeline",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument(
        "--lake", type=Path, help="lake root (default $REFSENTINEL_LAKE or ./data/lake)"
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="download, parse, build gold, check quality")
    r.add_argument(
        "--pubmed-files", type=_positive, default=1, help="newest N daily update files (1 or more)"
    )
    r.add_argument("--file", action="append", dest="names", help="specific update file name(s)")
    r.add_argument("--no-download", action="store_true", help="reuse files already in bronze")
    sub.add_parser("status", help="summary of the last run")
    lk = sub.add_parser("lookup", help="editorial status of a DOI or PMID")
    lk.add_argument("ident")
    sub.add_parser("install-index", help="copy the local gold index to ~/.cache/refsentinel")
    sub.add_parser("fetch-index", help="download the index the daily job publishes")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if a.cmd == "fetch-index":
        dest = fetch_index()
        print(f"installed {dest}: {RetractionIndex(dest).meta()['counts']}")
        return 0
    lake = Lake.at(a.lake)
    if a.cmd in ("run", "status"):
        from .run import QualityGateError, run, summary  # needs duckdb and pyarrow
    if a.cmd == "run":
        try:
            rec = run(lake, a.pubmed_files, download=not a.no_download, names=a.names)
        except QualityGateError as e:
            print(f"quality gate failed: {e}", file=sys.stderr)
            return 1
        print(f"ok in {rec['seconds']}s: {rec['counts']}")
        return 0
    if a.cmd == "status":
        print(summary(lake))
        return 0
    if not lake.index_db.exists():
        print("no index yet: run `python -m refsentinel.pipeline run` first", file=sys.stderr)
        return 1
    if a.cmd == "install-index":
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lake.index_db, CACHE)
        print(f"installed {CACHE}")
        return 0
    idx = RetractionIndex(lake.index_db)
    ident = a.ident.strip()
    st = idx.lookup(pmid=ident) if ident.isdigit() else idx.lookup(doi=ident)
    print(st if st else "no notices on record")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
