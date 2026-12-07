"""FastAPI surface. Run with: uvicorn citeproof.api:app --reload"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import __version__
from .http import HttpClient
from .models import CitationResult
from .parse import split_references
from .resolve import check_text

MAX_REFERENCES = 200
state: dict[str, HttpClient] = {}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    state["http"] = HttpClient()
    yield
    await state["http"].aclose()


app = FastAPI(title="CiteProof", version=__version__, lifespan=lifespan)


class CheckRequest(BaseModel):
    text: str = Field(min_length=10, max_length=200_000, description="Pasted reference list")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.post("/v1/check", response_model=list[CitationResult])
async def check(req: CheckRequest) -> list[CitationResult]:
    if len(split_references(req.text)) > MAX_REFERENCES:
        raise HTTPException(413, f"At most {MAX_REFERENCES} references per request.")
    return await check_text(req.text, http=state["http"])
