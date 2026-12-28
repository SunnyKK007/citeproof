"""Bronze layer: download raw files and verify them before anything reads them.

PubMed update files are checked against the MD5 that NCBI publishes next to each file.
Retraction Watch has no published checksum, so each daily snapshot gets a SHA-256 in the
manifest; an unchanged file is detected and not stored twice.
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .lake import Lake, md5, now, sha256

PUBMED_UPDATES = "https://ftp.ncbi.nlm.nih.gov/pubmed/updatefiles/"
RW_CSV = "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv"
_FILE_RE = re.compile(r'href="(pubmed\d+n(\d+)\.xml\.gz)"')
_UPDATE_NAME = re.compile(r"pubmed\d+n\d+\.xml\.gz")
_MD5_RE = re.compile(r"=\s*([0-9a-f]{32})")


class IntegrityError(RuntimeError):
    """A downloaded file does not match its published checksum."""


def _client(client: httpx.Client | None) -> httpx.Client:
    if client:
        return client
    mailto = os.getenv("REFSENTINEL_MAILTO", "").strip()
    ua = "RefSentinel-pipeline/0.1 (https://github.com/SunnyKK007/refsentinel"
    ua += f"; mailto:{mailto})" if mailto else ")"
    return httpx.Client(
        timeout=httpx.Timeout(120.0, connect=10.0),
        headers={"User-Agent": ua},
        follow_redirects=True,
    )


def list_update_files(client: httpx.Client) -> list[str]:
    """Update file names, oldest first (the sequence number orders them)."""
    r = client.get(PUBMED_UPDATES)
    r.raise_for_status()
    found = {m.group(1): int(m.group(2)) for m in _FILE_RE.finditer(r.text)}
    return sorted(found, key=found.__getitem__)


def _download(client: httpx.Client, url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with client.stream("GET", url) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    tmp.replace(dest)


def fetch_pubmed(
    lake: Lake,
    n_latest: int = 1,
    client: httpx.Client | None = None,
    names: list[str] | None = None,
) -> list[Path]:
    """Download the newest `n_latest` update files (or the given `names`) that are not
    already in bronze. Returns every verified file this run should process."""
    c = _client(client)
    m = lake.manifest()
    try:
        wanted = names or list_update_files(c)[-n_latest:]
        bad = [n for n in wanted if not _UPDATE_NAME.fullmatch(n)]
        if bad:
            raise ValueError(f"not a PubMed update file name: {bad[0]!r}")
        out = []
        for name in wanted:
            dest = lake.bronze_pubmed / name
            entry = m["bronze"].get(name)
            if dest.exists() and entry and entry.get("md5") == md5(dest):
                out.append(dest)
                continue
            r = c.get(PUBMED_UPDATES + name + ".md5")
            r.raise_for_status()
            hit = _MD5_RE.search(r.text)
            if not hit:
                raise IntegrityError(f"unreadable checksum file for {name}: {r.text[:80]!r}")
            _download(c, PUBMED_UPDATES + name, dest)
            got = md5(dest)
            if got != hit.group(1):
                dest.unlink()
                raise IntegrityError(f"{name}: MD5 {got} != published {hit.group(1)}")
            m["bronze"][name] = {
                "source": "pubmed",
                "md5": got,
                "bytes": dest.stat().st_size,
                "fetched_at": now(),
            }
            out.append(dest)
        lake.save_manifest(m)
        return out
    finally:
        if client is None:
            c.close()


def fetch_retraction_watch(lake: Lake, client: httpx.Client | None = None, keep: int = 7) -> Path:
    """Today's Retraction Watch snapshot. Keeps the newest `keep` distinct snapshots."""
    c = _client(client)
    m = lake.manifest()
    try:
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        dest = lake.bronze_rw / f"retraction_watch_{day}.csv"
        _download(c, RW_CSV, dest)
    finally:
        if client is None:
            c.close()
    digest = sha256(dest)
    snaps: dict[str, Any] = {
        k: v for k, v in m["bronze"].items() if v.get("source") == "retraction_watch"
    }
    for name, v in snaps.items():
        if v["sha256"] == digest and name != dest.name and (lake.bronze_rw / name).exists():
            dest.unlink()  # unchanged since an earlier snapshot
            return lake.bronze_rw / name
    m["bronze"][dest.name] = {
        "source": "retraction_watch",
        "sha256": digest,
        "bytes": dest.stat().st_size,
        "fetched_at": now(),
    }
    for old in sorted(lake.bronze_rw.glob("retraction_watch_*.csv"))[:-keep]:
        old.unlink()
        m["bronze"].pop(old.name, None)
    lake.save_manifest(m)
    return dest


def latest_rw(lake: Lake) -> Path | None:
    snaps = sorted(lake.bronze_rw.glob("retraction_watch_*.csv"))
    return snaps[-1] if snaps else None
