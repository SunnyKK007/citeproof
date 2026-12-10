"""Optional Langfuse tracing of LLM judge calls, through Langfuse's public ingestion API.

Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set (LANGFUSE_HOST defaults to
https://cloud.langfuse.com). Each judge call becomes one trace with one generation: model,
token counts, latency, the verdict, whether it was trusted, and which guardrails fired.
Claim and evidence text are not sent unless LANGFUSE_LOG_CONTENT=1, because users may paste
unpublished work. Sending never raises and never delays the answer by more than a short
timeout; a failed send is logged at debug level and dropped.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

log = logging.getLogger(__name__)
DEFAULT_HOST = "https://cloud.langfuse.com"


def enabled() -> bool:
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).isoformat().replace("+00:00", "Z")


def judge_events(
    *,
    model: str,
    started: datetime,
    ended: datetime,
    result: dict[str, Any],
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    claim: str | None = None,
    evidence: list[str] | None = None,
) -> list[dict[str, Any]]:
    """The ingestion batch for one judge call (pure function, so it can be tested)."""
    trace_id, gen_id = str(uuid.uuid4()), str(uuid.uuid4())
    content = os.getenv("LANGFUSE_LOG_CONTENT") == "1"
    summary = {k: result.get(k) for k in ("status", "kind", "label", "trusted") if k in result}
    problems = result.get("problems") or []
    metadata = {"guardrail_problems": len(problems), "trusted": result.get("trusted")}
    gen: dict[str, Any] = {
        "id": gen_id,
        "traceId": trace_id,
        "name": "claim-judge",
        "startTime": _iso(started),
        "endTime": _iso(ended),
        "model": model,
        "output": {**summary, "problems": problems} if content else summary,
        "usage": {"input": prompt_tokens, "output": completion_tokens, "unit": "TOKENS"},
        "metadata": metadata,
        "level": "DEFAULT" if result.get("status") == "ok" else "WARNING",
    }
    if content:
        gen["input"] = {"claim": claim, "evidence": evidence}
    now = _iso(ended)
    return [
        {
            "id": str(uuid.uuid4()),
            "timestamp": now,
            "type": "trace-create",
            "body": {"id": trace_id, "name": "check_claim", "timestamp": _iso(started)},
        },
        {"id": str(uuid.uuid4()), "timestamp": now, "type": "generation-create", "body": gen},
    ]


async def send(events: list[dict[str, Any]], client: httpx.AsyncClient | None = None) -> bool:
    if not enabled():
        return False
    host = (os.getenv("LANGFUSE_HOST") or DEFAULT_HOST).rstrip("/")
    auth = (os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"])
    own = client is None
    c = client or httpx.AsyncClient(timeout=3.0)
    try:
        r = await c.post(f"{host}/api/public/ingestion", json={"batch": events}, auth=auth)
        ok = r.status_code in (200, 201, 207)
        if not ok:
            log.debug("langfuse ingestion returned HTTP %d", r.status_code)
        return ok
    except httpx.HTTPError as e:
        log.debug("langfuse ingestion failed: %s", type(e).__name__)
        return False
    finally:
        if own:
            await c.aclose()
