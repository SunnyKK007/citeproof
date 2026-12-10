"""Lake layout and the run manifest."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def default_root() -> Path:
    return Path(os.getenv("CITEPROOF_LAKE") or Path.cwd() / "data" / "lake")


@dataclass(frozen=True)
class Lake:
    root: Path

    @classmethod
    def at(cls, root: Path | str | None = None) -> Lake:
        lake = cls(Path(root) if root else default_root())
        for p in (
            lake.bronze_pubmed,
            lake.bronze_rw,
            lake.silver_pubmed,
            lake.silver_rw,
            lake.gold,
        ):
            p.mkdir(parents=True, exist_ok=True)
        return lake

    @property
    def bronze_pubmed(self) -> Path:
        return self.root / "bronze" / "pubmed"

    @property
    def bronze_rw(self) -> Path:
        return self.root / "bronze" / "retraction_watch"

    @property
    def silver_pubmed(self) -> Path:
        return self.root / "silver" / "pubmed"

    @property
    def silver_rw(self) -> Path:
        return self.root / "silver" / "retraction_watch"

    @property
    def gold(self) -> Path:
        return self.root / "gold"

    @property
    def index_db(self) -> Path:
        return self.gold / "retractions.sqlite"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    def manifest(self) -> dict[str, Any]:
        if self.manifest_path.exists():
            data: dict[str, Any] = json.loads(self.manifest_path.read_text())
            return data
        return {"bronze": {}, "runs": []}

    def save_manifest(self, m: dict[str, Any]) -> None:
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(m, indent=1, sort_keys=True))
        tmp.replace(self.manifest_path)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def md5(path: Path) -> str:
    h = hashlib.md5()  # NCBI publishes MD5 sums; used for integrity, not security
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
