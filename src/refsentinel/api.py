"""FastAPI surface. Run with: uvicorn refsentinel.api:app --reload

Every caller shares the same upstream rate limits, so the API bounds the work any one
request can cause: a body-size limit, a reference cap, a global cap on references in
flight, and an overall deadline.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import __version__
from .extract import UnsupportedFile, file_text, references_section
from .http import HttpClient
from .metrics import METRICS
from .models import CitationResult
from .parse import split_references
from .resolve import check_reference

log = logging.getLogger("refsentinel.api")

MAX_REFERENCES = 100
MAX_BODY_BYTES = 256 * 1024
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # /v1/extract takes a whole paper
REQUEST_DEADLINE = 180.0  # seconds
GLOBAL_IN_FLIGHT = 16  # references being checked at once, across all requests
CLAIMS_IN_FLIGHT = 2  # claim checks run the model on CPU and may call the paid LLM reviewer

state: dict[str, object] = {}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    http = HttpClient()
    state["http"] = http
    state["slots"] = asyncio.Semaphore(GLOBAL_IN_FLIGHT)
    state["claim_slots"] = asyncio.Semaphore(CLAIMS_IN_FLIGHT)
    try:  # share one client (cache, rate limits) with the claim checker
        from . import mcp_server

        mcp_server.state["http"] = http
    except ImportError:
        pass
    yield
    await http.aclose()


app = FastAPI(title="RefSentinel", version=__version__, lifespan=lifespan)

if origins := [o for o in os.getenv("REFSENTINEL_CORS_ORIGINS", "").split(",") if o]:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["content-type"],
    )


SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


@app.middleware("http")
async def limit_body(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    t0 = time.monotonic()
    length = request.headers.get("content-length")
    if request.method == "POST" and not (length and length.isdigit()):
        # a chunked body has no length to check, so it could be any size
        response: Response = JSONResponse({"detail": "Content-Length required."}, status_code=411)
    elif (
        length
        and length.isdigit()
        and int(length)
        > (MAX_UPLOAD_BYTES if request.url.path == "/v1/extract" else MAX_BODY_BYTES)
    ):
        response = JSONResponse({"detail": "Request body too large."}, status_code=413)
    else:
        response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    seconds = time.monotonic() - t0
    # the matched route, not the raw path, so unknown /v1/... URLs cannot grow the metrics
    matched = getattr(request.scope.get("route"), "path", "")
    route = matched if matched.startswith("/v1/") else "other"
    METRICS.request(route, response.status_code, seconds)
    if route != "other":  # one structured line per API call; no request content is logged
        log.info(
            json.dumps(
                {"route": route, "status": response.status_code, "seconds": round(seconds, 3)}
            )
        )
    return response


class CheckRequest(BaseModel):
    text: str = Field(min_length=10, max_length=200_000, description="Pasted reference list")


WEB = resources.files("refsentinel").joinpath("web")
_STATIC = {
    "app.js": "text/javascript",
    "theme.js": "text/javascript",
    "app.css": "text/css",
    "outfit-600.woff2": "font/woff2",
    "outfit-700.woff2": "font/woff2",
    "outfit-800.woff2": "font/woff2",
    "source-sans-3.woff2": "font/woff2",
}


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def index() -> HTMLResponse:
    return HTMLResponse(WEB.joinpath("index.html").read_text())


@app.get("/static/{name}", include_in_schema=False)
async def static(name: str) -> Response:
    if name not in _STATIC:  # fixed allow-list: no path from the request reaches the disk
        raise HTTPException(404)
    media = _STATIC[name]
    if media.startswith("font/"):  # fonts never change between releases
        return Response(
            WEB.joinpath(name).read_bytes(),
            media_type=media,
            headers={"cache-control": "public, max-age=604800"},
        )
    return Response(WEB.joinpath(name).read_text(), media_type=media)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.post("/v1/check", response_model=list[CitationResult])
async def check(req: CheckRequest) -> list[CitationResult]:
    refs = split_references(req.text)
    if not refs:
        raise HTTPException(422, "No references found in the text.")
    if len(refs) > MAX_REFERENCES:
        raise HTTPException(413, f"At most {MAX_REFERENCES} references per request.")
    http = state["http"]
    slots = state["slots"]
    assert isinstance(http, HttpClient) and isinstance(slots, asyncio.Semaphore)

    async def one(raw: str) -> CitationResult:
        async with slots:
            return await check_reference(http, raw)

    try:
        async with asyncio.timeout(REQUEST_DEADLINE):
            results = list(await asyncio.gather(*(one(r) for r in refs)))
    except TimeoutError:
        raise HTTPException(504, "Checking took too long; try fewer references.") from None
    METRICS.references(results)
    return results


@app.post("/v1/extract")
async def extract(request: Request) -> dict[str, Any]:
    """Find the reference list in an uploaded paper (the raw file is the request body)."""
    data = await request.body()
    try:
        # shortcut: a timed-out parse keeps its worker thread until it ends; the page cap bounds it
        async with asyncio.timeout(60):
            text = await asyncio.to_thread(file_text, data)
    except UnsupportedFile as e:
        raise HTTPException(415, str(e)) from None
    except TimeoutError:
        raise HTTPException(504, "Reading this file took too long.") from None
    refs = [" ".join(r.split()) for r in split_references(references_section(text))]
    if not refs:
        raise HTTPException(422, "No reference list found in this file.")
    return {"references": len(refs), "text": "\n".join(f"{i}. {r}" for i, r in enumerate(refs, 1))}


class ClaimRequest(BaseModel):
    claim: str = Field(min_length=3, max_length=2_000)
    pmid: str | None = Field(default=None, max_length=20)
    reference: str | None = Field(default=None, max_length=2_000)
    abstract: str | None = Field(default=None, max_length=20_000)
    source: Literal["abstract", "full_text"] = "abstract"
    review: bool = True


def _verifier_dir() -> Path | None:
    try:
        from .mcp_server import _model_dir
    except ImportError:  # the mcp extra is not installed
        return None
    path = _model_dir()
    return path if (path / "config.json").exists() else None


@app.post("/v1/claim")
async def claim(req: ClaimRequest) -> dict[str, Any]:
    """Does the cited paper support the sentence? Same logic as the MCP check_claim tool."""
    if _verifier_dir() is None:
        raise HTTPException(503, "The claim verifier is not installed on this server.")
    from mcp.server.mcpserver.exceptions import ToolError

    from .mcp_server import check_claim

    slots = state["claim_slots"]
    assert isinstance(slots, asyncio.Semaphore)
    try:
        async with asyncio.timeout(REQUEST_DEADLINE), slots:
            out = await check_claim(
                req.claim, req.reference, req.pmid, req.abstract, req.review, None, req.source
            )
    except ToolError as e:
        raise HTTPException(422, str(e)) from None
    except TimeoutError:
        raise HTTPException(504, "Checking took too long.") from None
    METRICS.claim(out)
    return out


@app.get("/v1/status")
async def status() -> dict[str, Any]:
    """What this server can do right now (shown in the web page footer)."""
    from .claims.judge import Config, JudgeError
    from .retractions import default_index

    idx = default_index()
    meta = idx.meta() if idx else None
    try:
        Config.from_env()
        llm = True
    except JudgeError:
        llm = False
    return {
        "version": __version__,
        "retraction_index": (
            {
                "built_at": meta.get("built_at"),
                "retraction_watch_snapshot": meta.get("retraction_watch_snapshot"),
            }
            if meta
            else None
        ),
        "claim_verifier": _verifier_dir() is not None,
        "llm_review": llm,
    }


@app.get("/v1/metrics")
async def metrics() -> dict[str, Any]:
    """Counters since start: requests, latency, verdicts and upstream failures."""
    return METRICS.snapshot()
