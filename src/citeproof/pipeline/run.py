"""Orchestrates one pipeline run: bronze -> checks -> silver -> checks -> gold -> checks."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from . import bronze, gold, quality, silver
from .lake import Lake, now

log = logging.getLogger("citeproof.pipeline")


class QualityGateError(RuntimeError):
    def __init__(self, checks: list[quality.Check]):
        super().__init__("; ".join(f"{c.name}: {c.detail}" for c in checks))
        self.checks = checks


def _gate(checks: list[quality.Check], all_checks: list[quality.Check]) -> None:
    all_checks.extend(checks)
    for c in checks:
        log.info(
            "%-5s %-6s %s: %s", "ok" if c.passed else c.level.upper(), c.layer, c.name, c.detail
        )
    bad = quality.failed(checks)
    if bad:
        raise QualityGateError(bad)


def run(
    lake: Lake,
    pubmed_files: int = 1,
    download: bool = True,
    names: list[str] | None = None,
    limits: quality.Limits | None = None,
) -> dict[str, Any]:
    lim = limits or quality.Limits()
    t0 = time.time()
    checks: list[quality.Check] = []
    record: dict[str, Any] = {"started_at": now(), "status": "failed"}
    m = lake.manifest()
    try:
        if download:
            files = bronze.fetch_pubmed(lake, pubmed_files, names=names)
            rw = bronze.fetch_retraction_watch(lake)
        else:
            files = sorted(lake.bronze_pubmed.glob("*.xml.gz"))[-pubmed_files:]
            found = bronze.latest_rw(lake)
            if not found:
                raise FileNotFoundError("no Retraction Watch snapshot in bronze; run with download")
            rw = found
        record["pubmed_files"] = [f.name for f in files]
        record["retraction_watch"] = rw.name

        done = set(m.get("silver", []))
        for f in files:
            out = lake.silver_pubmed / f"{f.name.split('.')[0]}.parquet"
            if f.name in done and out.exists():
                continue
            out, n, d = silver.pubmed_to_silver(f, lake.silver_pubmed)
            log.info("silver  %s: %d articles, %d deletions", f.name, n, d)
            try:
                _gate(quality.silver_pubmed(out, lim.pubmed_min_rows), checks)
            except QualityGateError:
                out.unlink(missing_ok=True)
                (lake.silver_pubmed.parent / "pubmed_deleted" / out.name).unlink(missing_ok=True)
                raise
            done.add(f.name)
        rw_out, n = silver.rw_to_silver(rw, lake.silver_rw)
        log.info("silver  %s: %d notices", rw.name, n)
        _gate(quality.silver_rw(rw_out, lim.rw_min_rows), checks)

        counts = gold.build(lake, export=False)
        log.info("gold    %s", counts)
        con = gold.connect(lake)
        try:
            _gate(quality.gold(con, lim.min_retracted), checks)
        finally:
            con.close()
        gold.publish_index(lake, counts)  # only after every gate has passed
        record.update(status="ok", counts=counts)
        m["silver"] = sorted(done)
        return record
    except QualityGateError as e:
        record["error"] = f"quality gate: {e}"
        raise
    except Exception as e:
        record["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        record["seconds"] = round(time.time() - t0, 1)
        record["checks"] = [c.as_dict() for c in checks]
        (lake.gold / "quality.json").write_text(json.dumps(record, indent=1, default=str))
        m = {**lake.manifest(), **({"silver": m["silver"]} if "silver" in m else {})}
        m.setdefault("runs", []).append({k: v for k, v in record.items() if k != "checks"})
        m["runs"] = m["runs"][-30:]
        lake.save_manifest(m)


def summary(lake: Lake) -> str:
    q = lake.gold / "quality.json"
    if not q.exists():
        return "no run yet"
    r = json.loads(q.read_text())
    lines = [f"last run {r['started_at']}: {r['status']} in {r['seconds']}s"]
    if r.get("counts"):
        lines.append("rows: " + ", ".join(f"{k} {v:,}" for k, v in r["counts"].items()))
    passed = sum(c["passed"] for c in r.get("checks", []))
    lines.append(f"checks: {passed}/{len(r.get('checks', []))} passed")
    lines += [
        f"  FAILED {c['name']}: {c['detail']}" for c in r.get("checks", []) if not c["passed"]
    ]
    return "\n".join(lines)
