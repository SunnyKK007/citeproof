"""LLM provider presets (Groq, Ollama Cloud, a local vLLM server): request shapes, keys,
JSON-mode fallback, and parallel synthetic generation. Offline: HTTP is mocked with respx."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from refsentinel.claims import judge as J
from refsentinel.claims import synth as S

from .test_synth import EVIDENCE, check_reply, is_rewrite, limiter, rewrite_reply, rows

NO_ENV_FILE = Path("/nonexistent/.env")


def cfg_for(provider: str, monkeypatch: pytest.MonkeyPatch, **env: str) -> J.Config:
    for k in [
        "REFSENTINEL_LLM_API_KEY",
        "GROQ_API_KEY",
        "OLLAMA_API_KEY",
        "REFSENTINEL_LLM_BASE_URL",
        "REFSENTINEL_LLM_MODEL",
        "REFSENTINEL_LOCAL_BASE_URL",
        "REFSENTINEL_LOCAL_MODEL",
    ]:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return J.Config.from_env(NO_ENV_FILE, provider=provider)


def test_default_groq_request_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = cfg_for("groq", monkeypatch, GROQ_API_KEY="gsk-test")
    assert cfg.variant() == ""
    body = J.chat_body(cfg, "sys", "user", "claim_judgement", {"type": "object"})
    assert body["max_completion_tokens"] == J.MAX_TOKENS
    assert body["response_format"]["type"] == "json_schema"
    assert body["reasoning_effort"] == "low"
    assert "chat_template_kwargs" not in body
    # The shipped judge's cache key must not move when providers are added.
    assert J.prompt_hash(cfg.model, cfg.variant()) == J.prompt_hash(cfg.model)


def test_ollama_uses_its_own_key_never_the_groq_key(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(J.JudgeError, match="OLLAMA_API_KEY"):
        cfg_for("ollama", monkeypatch, GROQ_API_KEY="gsk-test")
    cfg = cfg_for("ollama", monkeypatch, OLLAMA_API_KEY="ol-test", GROQ_API_KEY="gsk-test")
    assert cfg.api_key == "ol-test" and cfg.base_url == "https://ollama.com/v1"
    assert cfg.model == "nemotron-3-ultra"
    body = J.chat_body(cfg, "s", "u", "n", {})
    assert body["response_format"] == {"type": "json_object"} and body["max_tokens"] == 8192
    assert "ol-test" not in repr(cfg)


def test_local_needs_no_key_and_turns_thinking_off(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = cfg_for("local", monkeypatch, REFSENTINEL_LOCAL_BASE_URL="http://gpu:9000/v1")
    assert cfg.base_url == "http://gpu:9000/v1" and cfg.model == "Qwen/Qwen3-14B-AWQ"
    body = J.chat_body(cfg, "s", "u", "n", {"type": "object"})
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["type"] == "json_schema" and body["max_tokens"] == 2048
    assert "reasoning_effort" not in body
    # A different request shape gets a different cache key, so sets never mix.
    assert cfg.variant() and J.prompt_hash(cfg.model, cfg.variant()) != J.prompt_hash(cfg.model)
    assert S.prompt_hash(cfg.model, cfg.variant()) != S.prompt_hash(cfg.model)


def test_unknown_provider_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(J.JudgeError, match="unknown provider"):
        cfg_for("nope", monkeypatch)


async def test_judge_drops_json_mode_when_the_provider_rejects_it() -> None:
    cfg = J.Config("k", "https://llm.test/v1", "m", json_mode="object", token_field="max_tokens")
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format not supported"})
        return check_reply("MISREPRESENTS")

    with respx.mock() as mock:
        mock.post("https://llm.test/v1/chat/completions").mock(side_effect=handler)
        async with httpx.AsyncClient() as client:
            j = await J.judge(client, cfg, "A claim about metformin.", EVIDENCE)
    assert j.label == "MISREPRESENTS"
    assert ["response_format" in b for b in bodies] == [True, False]


async def test_parallel_generation_writes_every_item_once(tmp_path: Path) -> None:
    cfg = J.Config(
        "none",
        "http://localhost:8000/v1",
        "Qwen/Qwen3-14B-AWQ",
        token_field="max_tokens",
        extra={"chat_template_kwargs": {"enable_thinking": False}},
    )
    sources = [
        S.Source(
            f"ci-train-{i}",
            "Metformin users had a lower colorectal cancer risk.",
            EVIDENCE,
            "citint",
        )
        for i in range(12)
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        assert json.loads(req.content)["chat_template_kwargs"] == {"enable_thinking": False}
        return rewrite_reply() if is_rewrite(req) else check_reply("MISREPRESENTS")

    out = tmp_path / "hn.jsonl"
    with respx.mock() as mock:
        mock.post("http://localhost:8000/v1/chat/completions").mock(side_effect=handler)
        async with httpx.AsyncClient() as client:
            stats = await S.generate(
                sources, cfg, out, 13, limiter(), client, log=lambda _: None, concurrency=4
            )
    assert stats["kept"] == 12 and stats["errors"] == 0
    final = {r["id"]: r for r in rows(out)}
    assert len(final) == 12 and {r["status"] for r in final.values()} == {"kept"}
    assert {r["prompt_hash"] for r in final.values()} == {S.prompt_hash(cfg.model, cfg.variant())}
