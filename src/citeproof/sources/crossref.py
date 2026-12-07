"""Crossref REST API: DOI lookup and bibliographic search on the raw reference string."""

from __future__ import annotations

import os
from typing import Any

from ..http import HttpClient
from ..models import PaperRecord

BASE = "https://api.crossref.org/works"
NAME = "crossref"


def _params(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    p: dict[str, Any] = dict(extra or {})
    if mailto := os.getenv("CITEPROOF_MAILTO"):
        p["mailto"] = mailto  # polite pool
    return p


def to_record(item: dict[str, Any]) -> PaperRecord | None:
    titles = item.get("title") or []
    if not titles:
        return None
    date = (item.get("issued") or item.get("published") or {}).get("date-parts") or [[None]]
    year = date[0][0] if date and date[0] else None
    updated_by = item.get("updated-by") or []
    retracted = any(u.get("type") in {"retraction", "removal"} for u in updated_by)
    page = (item.get("page") or "").split("-")[0] or None
    doi = (item.get("DOI") or "").lower() or None
    return PaperRecord(
        source=NAME,
        title=titles[0],
        authors=[a.get("family", "") for a in item.get("author", []) if a.get("family")],
        year=year,
        journal=(item.get("container-title") or [None])[0],
        volume=item.get("volume"),
        first_page=page,
        doi=doi,
        is_retracted=retracted,
        url=f"https://doi.org/{doi}" if doi else None,
    )


async def by_doi(http: HttpClient, doi: str) -> PaperRecord | None:
    body = await http.get_json(f"{BASE}/{doi}", _params())
    return to_record(body["message"]) if body else None


async def search(http: HttpClient, raw: str, rows: int = 5) -> list[PaperRecord]:
    body = await http.get_json(BASE, _params({"query.bibliographic": raw[:500], "rows": rows}))
    items = (body or {}).get("message", {}).get("items", [])
    return [r for r in (to_record(i) for i in items) if r]
