"""Langfuse tracing: off by default, no text unless opted in, never raises."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from refsentinel import tracing

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
RESULT = {"status": "ok", "label": "SUPPORTS", "trusted": False, "problems": ["quote 'x'"]}


def _events() -> list[dict[str, object]]:
    return tracing.judge_events(
        model="m", started=T0, ended=T0 + timedelta(seconds=2), result=RESULT,
        prompt_tokens=100, completion_tokens=20, claim="SECRET CLAIM", evidence=["SECRET EV"],
    )  # fmt: skip


def test_no_text_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGFUSE_LOG_CONTENT", raising=False)
    ev = _events()
    assert [e["type"] for e in ev] == ["trace-create", "generation-create"]
    gen = ev[1]["body"]
    assert isinstance(gen, dict)
    assert gen["usage"] == {"input": 100, "output": 20, "unit": "TOKENS"}
    assert gen["metadata"] == {"guardrail_problems": 1, "trusted": False}
    assert "SECRET" not in str(ev) and "quote" not in str(ev)


def test_text_only_when_opted_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGFUSE_LOG_CONTENT", "1")
    assert "SECRET CLAIM" in str(_events())


async def test_disabled_without_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert tracing.enabled() is False
    assert await tracing.send(_events()) is False


@respx.mock
async def test_send_posts_batch_and_swallows_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk")
    monkeypatch.setenv("LANGFUSE_HOST", "https://lf.example")
    route = respx.post("https://lf.example/api/public/ingestion").mock(
        return_value=httpx.Response(207, json={"successes": [], "errors": []})
    )
    assert await tracing.send(_events()) is True
    assert route.calls[0].request.headers["authorization"].startswith("Basic ")
    route.mock(side_effect=httpx.ConnectError("down"))
    assert await tracing.send(_events()) is False
