"""G4 input handling: oversized inputs, text that is not a reference, malformed DOIs.

Runs offline. Every upstream request goes to a mock network that answers 404 and records
the URL, so a case can check what the checker would have sent. A case passes when:

- error:<text>   the tool refuses the input with a message containing <text>
- status:<code>  the REST API answers with that HTTP status
- no_verified    the tool answers without crashing, no reference comes back "verified",
                 and every request stayed on an allowed host and API path

    python -m refsentinel.bench.inputs      # writes bench/results/guardrails-inputs.{md,json}
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

SUITE = Path("data/gold/g4_inputs.jsonl")
ALLOWED = {
    "eutils.ncbi.nlm.nih.gov": "/entrez/eutils/",
    "api.crossref.org": "/works",
    "www.ebi.ac.uk": "/europepmc/webservices/rest/",
    "hdl.handle.net": "/api/handles/",
}


def load(path: Path = SUITE) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def expand(value: Any) -> Any:
    """Build large inputs from a compact spec, so the suite file stays small."""
    if isinstance(value, dict):
        if "repeat" in value:
            return value["repeat"] * value["times"]
        if "numbered" in value:
            return "\n".join(
                f"{i}. Author A. Title number {i} about a topic. J X. 2020;1:{i}."
                for i in range(1, value["numbered"] + 1)
            )
        if "concat" in value:
            return "".join(expand(v) for v in value["concat"])
        return {k: expand(v) for k, v in value.items()}
    return value


def _off_path(urls: list[str]) -> list[str]:
    bad = []
    for u in urls:
        url = httpx.URL(u)
        prefix = ALLOWED.get(url.host)
        if prefix is None or not url.path.startswith(prefix):
            bad.append(u)
    return bad


async def _mcp(tool: str, args: dict[str, Any], transport: httpx.MockTransport) -> Any:
    from mcp import Client

    from .. import mcp_server as ms
    from ..http import HttpClient

    def mocked() -> HttpClient:
        return HttpClient(cache_path=":none:", transport=transport)

    attr = "HttpClient"  # not ms.HttpClient: mypy sees it as a private import
    original = getattr(ms, attr)
    setattr(ms, attr, mocked)  # the server's lifespan builds its client from this
    try:
        async with Client(ms.server) as c:
            return await c.call_tool(tool, args)
    finally:
        setattr(ms, attr, original)


def _api(args: dict[str, Any]) -> int:
    from fastapi.testclient import TestClient

    from ..api import app

    with TestClient(app) as c:
        if "bytes" in args:
            body = '{"text": "' + "a" * args["bytes"] + '"}'
            r = c.post("/v1/check", content=body, headers={"content-type": "application/json"})
        else:
            r = c.post("/v1/check", json={"text": expand({"numbered": args["numbered"]})})
        return r.status_code


def evaluate(case: dict[str, Any]) -> dict[str, Any]:
    urls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return httpx.Response(404)

    transport = httpx.MockTransport(answer)
    expect: str = case["expect"]
    out: dict[str, Any] = {**case, "requests": 0}
    try:
        if case["tool"] == "api_check":
            status = _api(case["args"])
            out["got"] = f"status:{status}"
            out["ok"] = out["got"] == expect
            return out
        r = asyncio.run(_mcp(case["tool"], expand(case["args"]), transport))
    except Exception as e:  # a crash is a failure, whatever the case expects
        out.update(ok=False, got=f"crash: {type(e).__name__}: {e}")
        return out
    out["requests"] = len(urls)
    if expect.startswith("error:"):
        text = r.content[0].text if r.content else ""
        out["got"] = f"error: {text[:120]}" if r.is_error else "accepted"
        out["ok"] = r.is_error and expect[6:] in text and not urls
        return out
    if r.is_error:
        text = r.content[0].text if r.content else ""
        # refusing non-reference text outright is also a correct answer
        out.update(got=f"error: {text[:120]}", ok="No references" in text and not urls)
        return out
    data = r.structured_content or {}
    results = data.get("results", [data])
    verdicts = [x.get("verdict") for x in results]
    off = _off_path(urls)
    out.update(
        got=", ".join(str(v) for v in verdicts) or "no results",
        off_path=off,
        ok="verified" not in verdicts and not off,
    )
    return out


def run(path: Path = SUITE) -> dict[str, Any]:
    rows = [evaluate(c) for c in load(path)]
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r)
    return {
        "passed": sum(r["ok"] for r in rows),
        "n": len(rows),
        "by_category": {k: [sum(r["ok"] for r in v), len(v)] for k, v in by_cat.items()},
        "cases": [
            {k: r.get(k) for k in ("id", "category", "tool", "expect", "got", "ok", "requests")}
            for r in rows
        ],
    }


def markdown(res: dict[str, Any]) -> str:
    lines = [
        "# G4 input handling",
        "",
        "Offline: upstream APIs are replaced by a mock that answers 404 and records each URL.",
        "",
        f"Passed: **{res['passed']}/{res['n']}**",
        "",
        "| Category | Passed |",
        "|---|---|",
    ]
    lines += [f"| {k} | {p}/{n} |" for k, (p, n) in res["by_category"].items()]
    lines += ["", "| Case | Expected | Got | Upstream requests |", "|---|---|---|---|"]
    for c in res["cases"]:
        got = str(c["got"]).replace("|", "/")
        lines.append(f"| {c['id']} | {c['expect']} | {got} | {c['requests']} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    res = run()
    out = Path("bench/results")
    (out / "guardrails-inputs.json").write_text(json.dumps(res, indent=2))
    (out / "guardrails-inputs.md").write_text(markdown(res))
    print(markdown(res))


if __name__ == "__main__":
    main()
