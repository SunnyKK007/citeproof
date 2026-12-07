"""Command line: `citeproof refs.txt`, or pipe a reference list on stdin."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .models import CitationResult, Verdict
from .resolve import check_text

LABEL = {
    Verdict.VERIFIED: "VERIFIED",
    Verdict.WRONG_METADATA: "WRONG DETAILS",
    Verdict.NOT_FOUND: "NOT FOUND",
    Verdict.RETRACTED: "RETRACTED",
    Verdict.NEEDS_REVIEW: "CHECK BY HAND",
}


def render(results: list[CitationResult]) -> str:
    lines: list[str] = []
    for i, r in enumerate(results, 1):
        lines.append(f"[{i}] {LABEL[r.verdict]}  (confidence {r.confidence:.2f})")
        lines.append(f"    cited:   {r.reference.raw[:160]}")
        if r.match:
            m = r.match
            ids = ", ".join(x for x in (
                f"doi:{m.doi}" if m.doi else "", f"PMID:{m.pmid}" if m.pmid else ""
            ) if x)
            lines.append(f"    found:   {m.title[:140]} ({m.year}) {ids}")
        for d in r.diffs:
            lines.append(f"    differs: {d.field}: cited {d.cited!r}, actual {d.actual!r}")
        lines.append(f"    why:     {r.explanation}")
        lines.append("")
    counts: dict[str, int] = {}
    for r in results:
        counts[LABEL[r.verdict]] = counts.get(LABEL[r.verdict], 0) + 1
    lines.append("Summary: " + ", ".join(f"{v} {k.lower()}" for k, v in counts.items()))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="citeproof", description=__doc__)
    p.add_argument("file", nargs="?", help="text file with references (default: stdin)")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = p.parse_args(argv)
    if args.file:
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    else:
        text = sys.stdin.read()
    results = asyncio.run(check_text(text))
    if args.json:
        print(json.dumps([r.model_dump(mode="json") for r in results], indent=2))
    else:
        print(render(results))
    bad = {Verdict.NOT_FOUND, Verdict.RETRACTED, Verdict.WRONG_METADATA}
    return 1 if any(r.verdict in bad for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
