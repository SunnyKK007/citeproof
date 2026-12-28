"""Is a DOI registered at all? Asks the Handle System proxy, which covers every DOI
registration agency (Crossref, DataCite for arXiv and Zenodo, mEDRA, ...), not just Crossref.
Answers {"responseCode": 1} when the DOI exists and HTTP 404 with responseCode 100 when not.
doi.org's own copy of this API sits behind a bot wall that refuses API clients.

https://www.handle.net/proxy_servlet.html
"""

from __future__ import annotations

from ..http import HttpClient
from . import doi_path

BASE = "https://hdl.handle.net/api/handles"
TTL = 30 * 86400.0  # registrations are permanent; a 404 is cached for a day by HttpClient


async def registered(http: HttpClient, doi: str) -> bool | None:
    """True if registered, False if not, None if the handle server could not be asked."""
    path = doi_path(doi)
    if path is None:
        return False  # not a well-formed DOI, so nothing can be registered under it
    try:
        body = await http.get_json(f"{BASE}/{path}", {"type": "URL"}, ttl=TTL)
    except Exception:
        return None
    if body is None:  # HTTP 404: responseCode 100, handle not found
        return False
    return isinstance(body, dict) and body.get("responseCode") == 1
