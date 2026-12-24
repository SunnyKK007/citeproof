"""CiteProof as an MCP server, so an AI assistant can check its own citations before answering.

Run over stdio (what Claude Desktop, Claude Code and most MCP clients expect):

    citeproof-mcp                      # installed entry point
    python -m citeproof.mcp_server     # same thing from a checkout

Tools (all read-only; they only query public literature APIs and a local model):
- check_reference   one free-text reference -> does the paper exist, are the details right,
                    has it been retracted or corrected
- check_references  a pasted reference list -> one result per reference plus a summary
- check_claim       a citing sentence + the paper it cites -> does the abstract support it

check_claim uses the fine-tuned verifier in models/claim-verifier (override with
CITEPROOF_VERIFIER). If an LLM key is configured (see citeproof.claims.judge) the LLM acts
as a guardrailed reviewer on claims the small model is unsure about: its verdict never
replaces the small model's label, it only flags disagreements for a human, because on the
dev set the LLM alone was too lenient (more false SUPPORTS than the small model).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__
from .http import HttpClient, UpstreamError
from .models import Verdict
from .parse import split_references
from .resolve import check_reference as _check_reference
from .resolve import check_references as _check_references
from .sources import europepmc, fulltext

log = logging.getLogger(__name__)

MAX_REFERENCES = 50
MAX_TEXT = 100_000  # characters of pasted reference list
MAX_CLAIM = 2_000
MAX_ABSTRACT = 20_000
SOURCES = ("abstract", "full_text")
EVIDENCE_K = 8  # what the verifier was trained with
REVIEW_TAU = 0.5  # route to the LLM reviewer below this confidence (chosen on dev)
STRATEGIES = ("bm25", "dense", "hybrid", "rerank")  # mirrors claims.retrieve, no torch import
DEFAULT_RETRIEVAL = "bm25"
DEFAULT_MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "claim-verifier"

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)

state: dict[str, Any] = {}
_verifier_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(_: MCPServer) -> AsyncIterator[None]:
    http = HttpClient()
    state["http"] = http
    try:
        yield
    finally:
        state.pop("http", None)
        await http.aclose()


server = MCPServer(
    name="citeproof",
    title="CiteProof citation checker",
    instructions=(
        "Use these tools to check biomedical citations before presenting them. "
        "check_reference / check_references tell you whether a cited paper exists in "
        "PubMed, Crossref or Europe PMC, whether its details are right, and whether it was "
        "retracted. check_claim tells you whether a sentence is supported by the abstract "
        "of the paper it cites. Treat 'not_found' and 'needs_review' as reasons to tell "
        "the user, not to drop the citation silently."
    ),
    version=__version__,
    lifespan=lifespan,
)


def _http() -> HttpClient:
    http = state.get("http")
    if http is None:  # called outside the lifespan, e.g. directly in a script
        http = state["http"] = HttpClient()
    return http


def _bounded(name: str, value: str, limit: int) -> str:
    value = (value or "").strip()
    if not value:
        raise ToolError(f"{name} is empty")
    if len(value) > limit:
        raise ToolError(f"{name} is {len(value)} characters; the limit is {limit}")
    return value


@server.tool(title="Check one reference", annotations=READ_ONLY)
async def check_reference(reference: str) -> dict[str, Any]:
    """Check one free-text citation, e.g. 'Smith J, et al. Title. Journal. 2020;12:34-56.'

    Returns verdict (verified, wrong_metadata, not_found, retracted, needs_review),
    confidence, the matched record, field-by-field differences and an explanation.
    """
    ref = _bounded("reference", reference, MAX_CLAIM)
    result = await _check_reference(_http(), ref)
    return result.model_dump(mode="json")


@server.tool(title="Check a reference list", annotations=READ_ONLY)
async def check_references(text: str) -> dict[str, Any]:
    """Check every reference in a pasted reference list or bibliography.

    References are split on numbering and blank lines. At most 50 are checked per call.
    Returns one result per reference, in order, and counts per verdict.
    """
    refs = split_references(_bounded("text", text, MAX_TEXT))
    if not refs:
        raise ToolError("no references found in text")
    if len(refs) > MAX_REFERENCES:
        raise ToolError(f"{len(refs)} references; the limit is {MAX_REFERENCES} per call")
    results = await _check_references(refs, _http())
    counts = Counter(r.verdict.value for r in results)
    return {
        "summary": {"total": len(results), **{v.value: counts.get(v.value, 0) for v in Verdict}},
        "results": [r.model_dump(mode="json") for r in results],
    }


def _model_dir() -> Path:
    return Path(os.environ.get("CITEPROOF_VERIFIER") or DEFAULT_MODEL_DIR)


async def _verifier() -> Any:
    """Load the verifier once, on first use (torch import and weights take a few seconds)."""
    async with _verifier_lock:
        if "verifier" not in state:
            path = _model_dir()
            if not (path / "config.json").exists():
                raise ToolError(
                    f"claim verifier not found at {path}; train it (kaggle/) or set "
                    "CITEPROOF_VERIFIER to a checkpoint directory"
                )

            def load() -> Any:
                import torch

                from .claims.model import Verifier

                torch.set_num_threads(min(2, os.cpu_count() or 1))  # stay light on laptops
                return Verifier(path)

            state["verifier"] = await asyncio.to_thread(load)
        return state["verifier"]


def select_evidence(
    claim: str, text: str, k: int = EVIDENCE_K, strategy: str = "bm25"
) -> list[str]:
    """Top-k abstract sentences for the claim, kept in document order.

    strategy: bm25 (keyword), dense (semantic), hybrid (RRF of both) or rerank (hybrid then
    a cross-encoder). See citeproof.claims.retrieve and bench/results/claims-retrieval.md.
    """
    from .claims.bm25 import split_sentences

    sentences = split_sentences(text)
    return [sentences[i] for i in _select(claim, sentences, k, strategy)]


def _select(claim: str, sentences: list[str], k: int, strategy: str) -> list[int]:
    from .claims.retrieve import select

    return select(claim, sentences, k, strategy)


def full_text_sentences(ft: fulltext.FullText) -> tuple[list[str], list[str]]:
    """(sentences, section of each sentence) of an article's full text."""
    from .claims.bm25 import split_sentences

    sentences: list[str] = []
    sections: list[str] = []
    for passage in ft.passages:
        for sentence in split_sentences(passage.text):
            sentences.append(sentence)
            sections.append(passage.section)
    return sentences, sections


async def _review(claim: str, evidence: list[str]) -> dict[str, Any]:
    """Ask the guardrailed LLM judge for a second opinion. Never raises."""
    from datetime import UTC, datetime

    import httpx

    from . import tracing
    from .claims.judge import Config, JudgeError, judge

    try:
        cfg = Config.from_env()
    except JudgeError:
        return {"status": "not_configured"}
    started = datetime.now(UTC)
    tokens = (0, 0)
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            j = await judge(client, cfg, claim, evidence)
        tokens = (j.prompt_tokens, j.completion_tokens)
        out: dict[str, Any] = {
            "status": "ok",
            "label": j.label,
            "trusted": j.trusted,
            "problems": j.problems,
            "evidence": j.evidence,
            "quotes": j.quotes,
            "reason": j.reason,
            "model": j.model,
        }
    except JudgeError as e:
        # the provider's message can carry account details: log it, do not return it
        log.warning("LLM reviewer failed (%s): %s", e.kind, e)
        out = {"status": "error", "kind": e.kind}
    if tracing.enabled():
        events = tracing.judge_events(
            model=cfg.model,
            started=started,
            ended=datetime.now(UTC),
            result=out,
            prompt_tokens=tokens[0],
            completion_tokens=tokens[1],
            claim=claim,
            evidence=evidence,
        )
        await tracing.send(events)
    return out


async def _resolve_pmid(
    reference: str | None, pmid: str | None
) -> tuple[str | None, dict[str, Any] | None]:
    """(pmid, citation check) for whichever of reference / pmid was given."""
    citation = None
    if not pmid and reference:
        result = await _check_reference(_http(), _bounded("reference", reference, MAX_CLAIM))
        citation = {
            "verdict": result.verdict.value,
            "explanation": result.explanation,
            "match": result.match.model_dump(mode="json") if result.match else None,
        }
        pmid = result.match.pmid if result.match else None
    if not pmid:
        return None, citation
    pmid = pmid.strip().upper().removeprefix("PMID:").strip()
    if not pmid.isdigit() or len(pmid) > 9:
        raise ToolError(f"not a PubMed ID: {pmid!r}")
    return pmid, citation


async def _abstract(pmid: str) -> str | None:
    try:
        return await europepmc.abstract(_http(), pmid)
    except UpstreamError as e:
        raise ToolError(f"could not fetch the abstract: {e}") from e


async def _full_text(pmid: str) -> fulltext.FullText | None:
    """Open-access full text, or None if Europe PMC does not hold it (or is down)."""
    try:
        ft = await fulltext.for_pmid(_http(), pmid)
    except (UpstreamError, ValueError) as e:
        log.warning("full text unavailable for PMID %s: %s", pmid, e)
        return None
    return ft if ft and ft.passages else None


@server.tool(title="Check a claim against its source", annotations=READ_ONLY)
async def check_claim(
    claim: str,
    reference: str | None = None,
    pmid: str | None = None,
    abstract: str | None = None,
    review: bool = True,
    retrieval: str | None = None,
    source: str = "abstract",
) -> dict[str, Any]:
    """Does the cited paper support this sentence? Give the citing sentence and one of:
    abstract (the source text itself), pmid, or reference (a free-text citation, which is
    resolved to a PubMed record first).

    Returns label SUPPORTS, MISREPRESENTS or UNRELATED from the fine-tuned verifier, its
    calibrated probabilities, the sentences it read, and needs_review. With review=true and
    an LLM key configured, uncertain or MISREPRESENTS verdicts get a second opinion that
    must quote the evidence verbatim; disagreement sets needs_review instead of overriding
    the verifier.

    source: "abstract" (default) or "full_text". full_text reads the whole open-access
    article from Europe PMC when it is available (and falls back to the abstract when it
    is not); evidence sentences then carry their section. Text from articles without an
    open licence is used for scoring but withheld from the output. The verifier was trained
    on abstracts, so full-text verdicts are less tested than abstract ones.

    retrieval picks the evidence sentences: bm25, dense, hybrid or rerank. Leave it unset to
    use the strategy the loaded model was trained on (recommended).
    """
    claim = _bounded("claim", claim, MAX_CLAIM)
    if source not in SOURCES:
        raise ToolError(f"source must be one of {', '.join(SOURCES)}")
    if retrieval is not None and retrieval not in STRATEGIES:
        raise ToolError(f"retrieval must be one of {', '.join(STRATEGIES)}")
    citation = None
    ft: fulltext.FullText | None = None
    text: str | None = None
    if abstract:
        if source == "full_text":
            raise ToolError("source=full_text needs pmid or reference, not abstract text")
        text = _bounded("abstract", abstract, MAX_ABSTRACT)
    elif pmid or reference:
        pmid, citation = await _resolve_pmid(reference, pmid)
        if pmid and source == "full_text":
            ft = await _full_text(pmid)
        if pmid and ft is None:
            text = await _abstract(pmid)
    else:
        raise ToolError("give one of abstract, pmid or reference")

    out: dict[str, Any] = {"claim": claim, "pmid": pmid, "citation": citation}
    if ft is None and not text:
        why = "the cited paper was not found" if pmid is None else "the record has no abstract"
        return {**out, "status": "no_source_text", "explanation": why, "needs_review": True}

    verifier = await _verifier()
    trained_on = getattr(verifier, "retrieval", DEFAULT_RETRIEVAL)
    retrieval = retrieval or trained_on  # default: what the model was trained on
    sections: list[str] | None = None
    if ft is not None:
        sentences, all_sections = full_text_sentences(ft)
        picked = await asyncio.to_thread(_select, claim, sentences, EVIDENCE_K, retrieval)
        evidence = [sentences[i] for i in picked]
        sections = [all_sections[i] for i in picked]
    else:
        assert text is not None
        evidence = await asyncio.to_thread(select_evidence, claim, text, EVIDENCE_K, retrieval)
    if not evidence:
        return {
            **out,
            "status": "no_source_text",
            "explanation": "source text too short",
            "needs_review": True,
        }

    from .claims import LABELS
    from .claims.cascade import routed

    pred = (await asyncio.to_thread(verifier.predict, [claim], [evidence]))[0]
    confidence = pred.probs[pred.label]
    unsure = routed([pred.probs[x] for x in LABELS], REVIEW_TAU)  # the benchmarked rule

    reviewer = await _review(claim, evidence) if review and unsure else None
    if reviewer is None:
        needs_review = unsure
    else:
        needs_review = not (
            reviewer["status"] == "ok" and reviewer["trusted"] and reviewer["label"] == pred.label
        )
    result: dict[str, Any] = {
        **out,
        "status": "ok",
        "label": pred.label,
        "confidence": confidence,
        "probabilities": pred.probs,
        "evidence": evidence,
        "needs_review": needs_review,
        "reviewer": reviewer,
        "scope": "abstract only",
        "retrieval": retrieval,
        "model_trained_on": trained_on,
    }
    if source == "full_text" and ft is None:
        result["scope"] = "abstract only (no open-access full text in Europe PMC)"
    if ft is not None:
        result.update(
            scope="full text",
            evidence_sections=sections,
            full_text={"pmcid": ft.pmcid, "licence": ft.licence, "url": ft.url},
        )
        if not ft.open_licence:  # used for scoring, not redistributed
            result["evidence"] = [fulltext.WITHHELD] * len(evidence)
            if reviewer:
                # problems and error messages can quote the text; keep only safe fields
                keep = ("status", "kind", "label", "trusted", "model")
                safe = {k: reviewer[k] for k in keep if k in reviewer}
                if reviewer.get("problems"):
                    safe["problems"] = [f"{len(reviewer['problems'])} grounding problem(s)"]
                result["reviewer"] = safe
    return result


def main() -> None:
    # httpx logs every request URL at INFO, query string included (NCBI api_key, email);
    # keep that out of client logs. stdout stays reserved for the MCP protocol.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    server.run("stdio")


if __name__ == "__main__":
    main()
