"""Command line: `refsentinel refs.txt`, or pipe a reference list on stdin.

Exit codes: 0 all references verified or merely need a look, 1 at least one reference is
not found, retracted or has wrong details, 2 usage or input error, 3 nothing wrong found
but a source could not be reached, so the check is incomplete.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .models import CitationResult, Verdict
from .parse import split_references
from .resolve import check_references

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
            ids = ", ".join(
                x
                for x in (f"doi:{m.doi}" if m.doi else "", f"PMID:{m.pmid}" if m.pmid else "")
                if x
            )
            lines.append(f"    found:   {m.title[:140]} ({m.year}) {ids}")
        for d in r.diffs:
            lines.append(f"    differs: {d.field}: cited {d.cited!r}, actual {d.actual!r}")
        if r.flags:
            lines.append(f"    flags:   {', '.join(r.flags)}")
        lines.append(f"    why:     {r.explanation}")
        lines.append("")
    counts: dict[str, int] = {}
    for r in results:
        counts[LABEL[r.verdict]] = counts.get(LABEL[r.verdict], 0) + 1
    lines.append("Summary: " + ", ".join(f"{v} {k.lower()}" for k, v in counts.items()))
    return "\n".join(lines)


def _read(path: str | None) -> str:
    if path:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    if sys.stdin.isatty():
        raise SystemExit("refsentinel: give a file, or pipe references on stdin (see --help)")
    data = sys.stdin.buffer.read()
    return data.decode("utf-8-sig", errors="replace")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="refsentinel",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("file", nargs="?", help="text or .bib file with references (default: stdin)")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = p.parse_args(argv)
    try:
        text = _read(args.file)
    except OSError as exc:
        print(f"refsentinel: cannot read {args.file}: {exc.strerror}", file=sys.stderr)
        return 2
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 2
    refs = split_references(text)
    if not refs:
        print("refsentinel: no references found in the input", file=sys.stderr)
        return 2
    results = asyncio.run(check_references(refs))
    if args.json:
        print(json.dumps([r.model_dump(mode="json") for r in results], indent=2))
    else:
        print(render(results))
    bad = {Verdict.NOT_FOUND, Verdict.RETRACTED, Verdict.WRONG_METADATA}
    if any(r.verdict in bad for r in results):
        return 1
    return 3 if any(r.sources_failed for r in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
