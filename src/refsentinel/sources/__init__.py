def doi_path(doi: str) -> str | None:
    """A DOI encoded for use as a URL path, or None if it cannot be a DOI.

    '/' stays literal (as the APIs expect), so a '.' or '..' segment would be collapsed by
    the URL library and move the request off /works/ (10.1/../../members/x becomes
    /members/x). Real DOIs never have such segments, so those are refused.
    """
    from urllib.parse import quote

    doi = doi.strip()
    if not doi.startswith("10.") or any(seg in {"", ".", ".."} for seg in doi.split("/")[1:]):
        return None
    return quote(doi, safe="/:;()")
