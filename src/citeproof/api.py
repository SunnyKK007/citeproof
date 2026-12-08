"""FastAPI surface. Run with: uvicorn citeproof.api:app --reload

Every caller shares the same upstream rate limits, so the API bounds the work any one
request can cause: a body-size limit, a reference cap, a global cap on references in
flight, and an overall deadline.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import __version__
from .http import HttpClient
from .models import CitationResult
from .parse import split_references
from .resolve import check_reference

MAX_REFERENCES = 100
MAX_BODY_BYTES = 256 * 1024
REQUEST_DEADLINE = 180.0  # seconds
GLOBAL_IN_FLIGHT = 16  # references being checked at once, across all requests

state: dict[str, object] = {}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    http = HttpClient()
    state["http"] = http
    state["slots"] = asyncio.Semaphore(GLOBAL_IN_FLIGHT)
    yield
    await http.aclose()


app = FastAPI(title="CiteProof", version=__version__, lifespan=lifespan)

if origins := [o for o in os.getenv("CITEPROOF_CORS_ORIGINS", "").split(",") if o]:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["content-type"],
    )


@app.middleware("http")
async def limit_body(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
        return JSONResponse({"detail": "Request body too large."}, status_code=413)
    return await call_next(request)


class CheckRequest(BaseModel):
    text: str = Field(min_length=10, max_length=200_000, description="Pasted reference list")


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
            return list(await asyncio.gather(*(one(r) for r in refs)))
    except TimeoutError:
        raise HTTPException(504, "Checking took too long; try fewer references.") from None
