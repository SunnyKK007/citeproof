"""Gather independent evidence for the chatbot-benchmark labelling sample.

Looks each sampled reference up in OpenAlex (not one of RefSentinel's sources): any DOI or PMID
written in the reference, plus a search by quoted title and by the cleaned reference text.
When OpenAlex refuses searches (its free daily budget), searches fall back to Crossref.
Re-running resumes after the last item already written.
Writes one JSON line per sample item for a reviewer to label. It never reads sample-key.csv,
so the reviewer stays blind to RefSentinel's verdicts.

    python bench/scripts/ai_label_evidence.py SAMPLE_CSV OUT_JSONL
"""

import csv
import json
import re
import sys
import time

import requests

API = "https://api.openalex.org/works"
UA = {"User-Agent": "refsentinel-benchmark-audit"}
DOI = re.compile(r"\b10\.\d{4,9}/[^\s\"'<>,;\]]+", re.I)
CROSSREF = "https://api.crossref.org/works"
PMID = re.compile(r"\bPMID\W{0,6}(\d{5,9})\b", re.I)  # also "Pmid: [123]", "**PMID:** 123"
QUOTED = re.compile(r"[\"“”']([^\"“”]{25,300})[\"“”']")
LABELLED = re.compile(r"\btitle\W{0,6}:\W{0,6}([^;\n]{25,300})", re.I)  # "**Title:** ..."
ITALIC = re.compile(r"(?<![*_])[*_]([^*_\n]{25,300})[*_](?![*_])")  # "*Title*", not "**bold**"


def titles_in(ref: str) -> list[str]:
    """Candidate titles: quoted, labelled ("Title: ...") or in Markdown italics."""
    found = [m.strip(" *_.") for rx in (LABELLED, QUOTED, ITALIC) for m in rx.findall(ref)]
    return list(dict.fromkeys(t for t in found if len(t) >= 25))


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[*_`#>|]", " ", text)).strip()


def brief(w: dict) -> dict:
    src = (w.get("primary_location") or {}).get("source") or {}
    authors = [a["author"]["display_name"] for a in (w.get("authorships") or [])[:3]]
    return {
        "title": w.get("title"),
        "year": w.get("publication_year"),
        "journal": src.get("display_name"),
        "authors": authors,
        "doi": w.get("doi"),
        "pmid": (w.get("ids") or {}).get("pmid"),
        "retracted": w.get("is_retracted"),
        "type": w.get("type"),
    }


def get(url: str, **params) -> dict | None:
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=30)
            if r.status_code == 404:
                return None
            if r.status_code == 429:  # budget used up: retrying will not help
                return {"error": "rate limited"}
            if r.ok:
                return r.json()
        except requests.RequestException:
            pass
        time.sleep(2 * (attempt + 1))
    return {"error": "lookup failed"}


def doi_of(match: str) -> str:
    doi = match.rstrip(".*")
    while doi.endswith(")") and doi.count(")") > doi.count("("):  # keeps S0140-6736(04)17018-9
        doi = doi[:-1]
    return doi.rstrip(".*")


def search(q: str) -> list[dict]:
    d = get(API, search=q[:300], **{"per-page": 5})
    if d and "error" not in d:
        return [brief(w) for w in d.get("results", [])]
    c = get(CROSSREF, **{"query.bibliographic": q[:300], "rows": 5})
    items = (c or {}).get("message", {}).get("items", []) if c and "error" not in c else []
    return [
        {
            "title": (h.get("title") or [None])[0],
            "journal": (h.get("container-title") or [None])[0],
            "year": ((h.get("issued") or {}).get("date-parts") or [[None]])[0][0],
            "authors": [a.get("family") for a in (h.get("author") or [])[:3]],
            "doi": h.get("DOI"),
            "pmid": None,
            "retracted": None,
            "type": "crossref",
        }
        for h in items
    ]


def evidence(ref: str) -> dict:
    text = clean(ref)
    out: dict = {"by_doi": [], "by_pmid": [], "by_title": [], "by_text": []}
    for doi in dict.fromkeys(doi_of(m) for m in DOI.findall(ref)):
        w = get(f"{API}/doi:{doi}")
        out["by_doi"].append({"doi": doi, "record": brief(w) if w and "error" not in w else w})
    for pmid in dict.fromkeys(PMID.findall(ref)):
        w = get(f"{API}/pmid:{pmid}")
        out["by_pmid"].append({"pmid": pmid, "record": brief(w) if w and "error" not in w else w})
    titles = titles_in(ref)
    if titles:
        out["by_title"] = search(titles[0])
    out["by_text"] = search(text)
    return out


def main(sample_csv: str, out_path: str) -> None:
    with open(sample_csv, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    try:
        with open(out_path, encoding="utf-8") as fh:
            done = {json.loads(line)["sample_id"] for line in fh if line.strip()}
    except FileNotFoundError:
        done = set()
    with open(out_path, "a", encoding="utf-8") as out:
        for i, r in enumerate(rows, 1):
            if r["sample_id"] in done:
                continue
            out.write(
                json.dumps(
                    {
                        "sample_id": r["sample_id"],
                        "reference": r["reference"],
                        **evidence(r["reference"]),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            out.flush()
            if i % 25 == 0:
                print(f"{i}/{len(rows)}", flush=True)
            time.sleep(0.2)


if __name__ == "__main__":
    main(*sys.argv[1:3])
