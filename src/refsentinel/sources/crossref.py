"""Crossref REST API: DOI lookup and bibliographic search on the raw reference string.

Crossref carries the Retraction Watch database (since 2025-01) as `updated-by` entries on
the retracted work, so a single lookup tells us about retractions, withdrawals, expressions
of concern and corrections. `update-to` marks a record that is itself such a notice.
"""

from __future__ import annotations

import os
import re
from typing import Any

from ..http import HttpClient
from ..models import PaperRecord
from . import doi_path

BASE = "https://api.crossref.org/works"
NAME = "crossref"
DOI_TTL = 2 * 86400  # retraction status can change; keep it fresh
# `select` shrinks a query response from ~40 KB to ~2 KB (lists only; not /works/{doi})
SELECT = "DOI,title,author,issued,published,container-title,volume,page,updated-by,update-to,type"
RETRACTION_TYPES = {"retraction", "partial_retraction", "withdrawal", "removal"}
_DASH = re.compile(r"[-‐-―−]")


def _params(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    p: dict[str, Any] = dict(extra or {})
    if mailto := os.getenv("REFSENTINEL_MAILTO"):
        p["mailto"] = mailto  # polite pool
    return p


def _year(item: dict[str, Any]) -> int | None:
    for field in ("issued", "published", "published-print", "published-online"):
        parts = (item.get(field) or {}).get("date-parts") or []
        if parts and parts[0] and parts[0][0]:
            try:
                return int(parts[0][0])
            except (TypeError, ValueError):
                continue
    return None


def _kind(update: dict[str, Any]) -> str:
    return str(update.get("type") or "").lower().replace("-", "_").replace(" ", "_")


def to_record(item: dict[str, Any]) -> PaperRecord | None:
    if not isinstance(item, dict):
        return None
    titles = item.get("title") or []
    if not titles or not str(titles[0]).strip():
        return None
    kinds = {_kind(u) for u in (item.get("updated-by") or []) if isinstance(u, dict)}
    page = _DASH.split(str(item.get("page") or ""))[0].strip() or None
    doi = str(item.get("DOI") or "").lower() or None
    return PaperRecord(
        source=NAME,
        title=re.sub(r"<[^>]+>", "", str(titles[0])).strip(),
        authors=[
            str(a["family"])
            for a in (item.get("author") or [])
            if isinstance(a, dict) and a.get("family")
        ],
        year=_year(item),
        journal=(item.get("container-title") or [None])[0],
        volume=item.get("volume"),
        first_page=page,
        doi=doi,
        is_retracted=bool(kinds & RETRACTION_TYPES),
        notices=sorted(k for k in kinds - RETRACTION_TYPES if k),
        is_notice=bool(item.get("update-to")),
        is_preprint=item.get("type") == "posted-content",
        url=f"https://doi.org/{doi}" if doi else None,
    )


async def by_doi(http: HttpClient, doi: str) -> PaperRecord | None:
    # Encode the DOI: old Wiley SICI DOIs contain '#', '<' and '>', and '?' is legal too
    path = doi_path(doi)
    if path is None:
        return None
    body = await http.get_json(f"{BASE}/{path}", _params(), ttl=DOI_TTL)
    return to_record(body.get("message") or {}) if isinstance(body, dict) else None


async def search(http: HttpClient, raw: str, rows: int = 5) -> list[PaperRecord]:
    body = await http.get_json(
        BASE, _params({"query.bibliographic": raw[:500], "rows": rows, "select": SELECT})
    )
    items = ((body or {}).get("message") or {}).get("items") or []
    return [r for r in (to_record(i) for i in items) if r]
