"""Shared data models. The API, CLI and (later) MCP server all speak these types."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class Verdict(StrEnum):
    VERIFIED = "verified"
    WRONG_METADATA = "wrong_metadata"
    NOT_FOUND = "not_found"
    RETRACTED = "retracted"
    NEEDS_REVIEW = "needs_review"


class ParsedReference(BaseModel):
    """What we could pull out of one free-text reference string."""

    raw: str
    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    title: str | None = None
    year: int | None = None
    first_author: str | None = None
    journal: str | None = None
    volume: str | None = None
    first_page: str | None = None


class PaperRecord(BaseModel):
    """A real record returned by an upstream source."""

    source: str
    title: str
    authors: list[str] = Field(default_factory=list)  # surnames, in order
    year: int | None = None
    journal: str | None = None
    volume: str | None = None
    first_page: str | None = None
    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    is_retracted: bool = False
    url: str | None = None


class FieldDiff(BaseModel):
    field: str
    cited: str | None
    actual: str | None


class CitationResult(BaseModel):
    reference: ParsedReference
    verdict: Verdict
    confidence: float = Field(ge=0.0, le=1.0)
    match: PaperRecord | None = None
    diffs: list[FieldDiff] = Field(default_factory=list)
    sources_checked: list[str] = Field(default_factory=list)
    explanation: str
