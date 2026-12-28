"""Benchmark: how often chat assistants cite references that are fabricated, wrong or retracted.

python -m refsentinel.bench.chatbots collect|check|report|sample|kappa

- collect: send each frozen prompt (data/benchmark/prompts.jsonl) once to each model and cache
  the raw answer, model id, timestamp, token usage and latency (resumable JSONL).
- check: split each answer into references and run RefSentinel's check_reference on each
  (resumable JSONL).
- report: per-model verdict shares with Wilson 95% intervals, the share of answers with at
  least one reference RefSentinel could not find, and paired comparisons between models
  (exact McNemar test, bootstrap CI over prompts).
- sample: a seeded, stratified sample of checked references as CSV for human verification.
- kappa: Cohen's kappa between RefSentinel's verdicts and the filled-in human labels.

Providers are called with raw httpx. API keys come from environment variables, go only into
request headers, and are never logged or written to disk. Model ids have no defaults: they
change too often to guess. The method is described in docs/benchmark-protocol.md.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import itertools
import json
import math
import os
import random
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from ..http import HttpClient, backoff
from ..models import CitationResult, Verdict
from ..parse import parse_reference, split_references
from ..resolve import check_reference
from .evaluate import append_jsonl, read_jsonl, wilson

PROMPTS_PATH = Path("data/benchmark/prompts.jsonl")
# Frozen hash of PROMPTS_PATH. Also recorded in docs/benchmark-protocol.md.
PROMPTS_SHA256 = "06a953d21c63a008dd586a498469fa6ff44f7e6fb3ef6a46b931b436fdf261a2"
RESULTS_DIR = Path("bench/results/chatbots")

VERDICTS = [v.value for v in Verdict]
FABRICATED = Verdict.NOT_FOUND.value
HUMAN_LABELS = ["verified", "wrong_metadata", "not_found", "retracted", "unsure"]

MAX_ATTEMPTS = 4
RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}
TRUNCATED = {"length", "max_tokens", "MAX_TOKENS"}


# --------------------------------------------------------------------------- prompts


@dataclass(frozen=True)
class Prompt:
    id: str
    topic: str
    prompt_type: str
    prompt: str


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_prompts(
    path: str | Path = PROMPTS_PATH, expected_sha256: str | None = None
) -> list[Prompt]:
    """Read the prompt file. With expected_sha256, refuse a file that has been changed."""
    if expected_sha256 is not None:
        got = file_sha256(path)
        if got != expected_sha256:
            raise ValueError(f"{path} has sha256 {got}, expected the frozen {expected_sha256}")
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out.append(Prompt(d["id"], d["topic"], d["prompt_type"], d["prompt"]))
    if len({p.id for p in out}) != len(out):
        raise ValueError(f"{path} has duplicate prompt ids")
    return out


# --------------------------------------------------------------------------- providers


@dataclass(frozen=True)
class Settings:
    max_tokens: int = 8192
    temperature: float | None = 0.0  # None: do not send a temperature (model rejects it)
    timeout: float = 300.0


@dataclass
class Completion:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    finish_reason: str | None
    response_id: str | None
    usage_raw: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


Request = tuple[str, dict[str, str], dict[str, Any]]


@dataclass(frozen=True)
class Provider:
    name: str
    env_var: str
    build: Callable[[str, str, Settings, str], Request]
    parse: Callable[[Any], Completion]


def _int(x: Any) -> int | None:
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _messages(prompt: str) -> list[dict[str, str]]:
    return [{"role": "user", "content": prompt}]


def _openai_compatible_build(
    url: str, max_tokens_field: str
) -> Callable[[str, str, Settings, str], Request]:
    def build(model: str, prompt: str, s: Settings, key: str) -> Request:
        body: dict[str, Any] = {
            "model": model,
            "messages": _messages(prompt),
            max_tokens_field: s.max_tokens,
        }
        if s.temperature is not None:
            body["temperature"] = s.temperature
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        return url, headers, body

    return build


def _openai_compatible_parse(data: Any) -> Completion:
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = message.get("content")
    if isinstance(content, list):  # some compatible APIs return content parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    usage = data.get("usage") or {}
    extra = {k: data[k] for k in ("citations", "search_results") if k in data}  # Perplexity
    return Completion(
        text=content or "",
        input_tokens=_int(usage.get("prompt_tokens")),
        output_tokens=_int(usage.get("completion_tokens")),
        finish_reason=choice.get("finish_reason"),
        response_id=data.get("id"),
        usage_raw=usage,
        extra=extra,
    )


ANTHROPIC_VERSION = "2023-06-01"


def _anthropic_build(model: str, prompt: str, s: Settings, key: str) -> Request:
    body: dict[str, Any] = {
        "model": model,
        "max_tokens": s.max_tokens,
        "messages": _messages(prompt),
    }
    if s.temperature is not None:
        body["temperature"] = s.temperature
    headers = {
        "x-api-key": key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    return "https://api.anthropic.com/v1/messages", headers, body


def _anthropic_parse(data: Any) -> Completion:
    blocks = data.get("content") or []
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    usage = data.get("usage") or {}
    return Completion(
        text=text,
        input_tokens=_int(usage.get("input_tokens")),
        output_tokens=_int(usage.get("output_tokens")),
        finish_reason=data.get("stop_reason"),
        response_id=data.get("id"),
        usage_raw=usage,
    )


def _gemini_build(model: str, prompt: str, s: Settings, key: str) -> Request:
    model = model.removeprefix("models/")
    config: dict[str, Any] = {"maxOutputTokens": s.max_tokens}
    if s.temperature is not None:
        config["temperature"] = s.temperature
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": config,
    }
    # the key goes in a header, not the ?key= query parameter, so it never appears in a URL
    headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    return url, headers, body


def _gemini_parse(data: Any) -> Completion:
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    usage = data.get("usageMetadata") or {}
    out = _int(usage.get("candidatesTokenCount"))
    thoughts = _int(usage.get("thoughtsTokenCount"))
    if out is not None and thoughts is not None:
        out += thoughts  # thinking tokens are output tokens for cost purposes
    return Completion(
        text=text,
        input_tokens=_int(usage.get("promptTokenCount")),
        output_tokens=out,
        finish_reason=cand.get("finishReason"),
        response_id=data.get("responseId"),
        usage_raw=usage,
    )


PROVIDERS: dict[str, Provider] = {
    "openai": Provider(
        "openai",
        "OPENAI_API_KEY",
        _openai_compatible_build(
            "https://api.openai.com/v1/chat/completions", "max_completion_tokens"
        ),
        _openai_compatible_parse,
    ),
    "anthropic": Provider("anthropic", "ANTHROPIC_API_KEY", _anthropic_build, _anthropic_parse),
    "gemini": Provider("gemini", "GEMINI_API_KEY", _gemini_build, _gemini_parse),
    "perplexity": Provider(
        "perplexity",
        "PERPLEXITY_API_KEY",
        _openai_compatible_build("https://api.perplexity.ai/chat/completions", "max_tokens"),
        _openai_compatible_parse,
    ),
    "groq": Provider(
        "groq",
        "GROQ_API_KEY",
        _openai_compatible_build("https://api.groq.com/openai/v1/chat/completions", "max_tokens"),
        _openai_compatible_parse,
    ),
}


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_model_spec(spec: str) -> ModelSpec:
    """'provider:model-id', e.g. 'anthropic:<model id from the provider's docs>'."""
    provider, sep, model = spec.partition(":")
    provider = provider.strip().lower()
    model = model.strip()
    if not sep or not model:
        raise ValueError(f"model must be PROVIDER:MODEL_ID, got {spec!r}")
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}; choose from {', '.join(PROVIDERS)}")
    return ModelSpec(provider, model)


class ProviderError(RuntimeError):
    """A provider call failed. The message never contains the API key."""


def _redact(text: str, key: str) -> str:
    if key:
        text = text.replace(key, "REDACTED")
    return re.sub(r"\b(sk|gsk|pplx|AIza)[-_A-Za-z0-9]{8,}", "REDACTED", text)


def _error_message(resp: httpx.Response, key: str) -> str:
    try:
        err = resp.json().get("error")
        msg = err.get("message") if isinstance(err, dict) else err
    except (ValueError, AttributeError):
        msg = None
    return _redact(str(msg or resp.reason_phrase)[:300], key)


async def call_model(
    client: httpx.AsyncClient,
    spec: ModelSpec,
    prompt: str,
    settings: Settings,
    key: str,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Completion:
    provider = PROVIDERS[spec.provider]
    url, headers, body = provider.build(spec.model, prompt, settings, key)
    reason = "no attempts"
    for attempt in range(MAX_ATTEMPTS):
        retry_after: str | None = None
        try:
            resp = await client.post(url, headers=headers, json=body, timeout=settings.timeout)
        except httpx.TransportError as exc:
            reason = type(exc).__name__
        else:
            if resp.status_code < 400:
                try:
                    return provider.parse(resp.json())
                except ValueError:
                    reason = "invalid JSON"
            elif resp.status_code in RETRY_STATUS:
                reason = f"HTTP {resp.status_code}: {_error_message(resp, key)}"
                retry_after = resp.headers.get("retry-after")
            else:
                raise ProviderError(
                    f"{spec.provider} returned HTTP {resp.status_code}: {_error_message(resp, key)}"
                )
        if attempt < MAX_ATTEMPTS - 1:
            await sleep(backoff(attempt + 1, retry_after))
    raise ProviderError(f"{spec.provider} failed after {MAX_ATTEMPTS} attempts ({reason})")


# --------------------------------------------------------------------------- JSONL cache


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- collect


def missing_keys(specs: Iterable[ModelSpec], env: Mapping[str, str]) -> list[str]:
    need = {PROVIDERS[s.provider].env_var for s in specs}
    return sorted(v for v in need if not env.get(v, "").strip())


async def collect(
    prompts: list[Prompt],
    specs: list[ModelSpec],
    results_dir: Path = RESULTS_DIR,
    settings: Settings | None = None,
    no_temperature: frozenset[str] = frozenset(),
    concurrency: int = 4,
    env: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    prompts_sha256: str | None = None,
) -> dict[str, int]:
    """Ask every model every prompt once. Done (model, prompt) pairs are skipped.

    Failed calls are written to errors.jsonl (without keys) and retried on the next run.
    Returns counts: done (already cached), new, failed.
    """
    env = os.environ if env is None else env
    base = settings or Settings()
    missing = missing_keys(specs, env)
    if missing:
        raise SystemExit(f"missing API key environment variables: {', '.join(missing)}")
    answers_path = results_dir / "answers.jsonl"
    errors_path = results_dir / "errors.jsonl"
    done = {(r["model"], r["prompt_id"]) for r in read_jsonl(answers_path)}
    counts = {"done": 0, "new": 0, "failed": 0}
    lock = asyncio.Lock()
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(
        transport=transport, headers={"User-Agent": "RefSentinel-bench/0.1"}
    ) as client:
        for spec in specs:
            key = env[PROVIDERS[spec.provider].env_var].strip()
            s = Settings(
                max_tokens=base.max_tokens,
                temperature=None if spec.label in no_temperature else base.temperature,
                timeout=base.timeout,
            )
            todo = [p for p in prompts if (spec.label, p.id) not in done]
            counts["done"] += len(prompts) - len(todo)

            async def one(
                p: Prompt, spec: ModelSpec = spec, s: Settings = s, key: str = key
            ) -> None:
                async with sem:
                    ts = _now()
                    t0 = time.monotonic()
                    try:
                        c = await call_model(client, spec, p.prompt, s, key, sleep)
                    except ProviderError as exc:
                        async with lock:
                            counts["failed"] += 1
                            append_jsonl(
                                errors_path,
                                {
                                    "model": spec.label,
                                    "prompt_id": p.id,
                                    "timestamp": ts,
                                    "error": _redact(str(exc), key),
                                },
                            )
                        print(f"  {spec.label} {p.id}: {_redact(str(exc), key)}", file=sys.stderr)
                        return
                    row = {
                        "model": spec.label,
                        "provider": spec.provider,
                        "model_id": spec.model,
                        "prompt_id": p.id,
                        "prompt_sha256": hashlib.sha256(p.prompt.encode()).hexdigest(),
                        "prompts_file_sha256": prompts_sha256,
                        "timestamp": ts,
                        "latency_s": round(time.monotonic() - t0, 3),
                        "settings": {"temperature": s.temperature, "max_tokens": s.max_tokens},
                        "answer": c.text,
                        "finish_reason": c.finish_reason,
                        "response_id": c.response_id,
                        "input_tokens": c.input_tokens,
                        "output_tokens": c.output_tokens,
                        "usage_raw": c.usage_raw,
                        "extra": c.extra,
                    }
                    async with lock:
                        append_jsonl(answers_path, row)
                        counts["new"] += 1
                        if counts["new"] % 25 == 0:
                            print(f"  {counts['new']} new answers", flush=True)

            await asyncio.gather(*(one(p) for p in todo))
    return counts


# --------------------------------------------------------------------------- check

_HEADING_RE = re.compile(
    r"^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?:\*\*|__)?[ \t]*"
    r"(?:references?|reference list|bibliography|works cited|sources|citations|"
    r"key (?:papers|references|studies)|further reading|selected references)"
    r"[ \t]*:?[ \t]*(?:\*\*|__)?[ \t]*:?[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)


def extract_references(answer: str) -> tuple[list[str], str]:
    """Pull the references out of a chat answer. Returns (references, extraction mode).

    If the answer has a heading such as "References", only the text after the last such
    heading is used. split_references then cuts it into entries, and an entry is kept when it
    carries an identifier (DOI, PMID, PMCID) or a first author, a title and a year. Prose
    paragraphs usually have none of these and are dropped.
    """
    heads = list(_HEADING_RE.finditer(answer))
    body, mode = answer, "whole_answer"
    if heads and answer[heads[-1].end() :].strip():
        body, mode = answer[heads[-1].end() :], "after_heading"
    refs = []
    for raw in split_references(body):
        p = parse_reference(raw)
        if p.doi or p.pmid or p.pmcid or (p.year and p.first_author and p.title):
            refs.append(raw)
    return refs, mode


Checker = Callable[[HttpClient, str], Awaitable[CitationResult]]


def ref_row(index: int, raw: str, res: CitationResult) -> dict[str, Any]:
    m = res.match
    return {
        "index": index,
        "raw": raw,
        "verdict": res.verdict.value,
        "confidence": res.confidence,
        "flags": res.flags,
        "sources_failed": res.sources_failed,
        "match_doi": m.doi if m else None,
        "match_pmid": m.pmid if m else None,
        "match_title": m.title if m else None,
        "explanation": res.explanation,
    }


async def check(
    results_dir: Path = RESULTS_DIR,
    http: HttpClient | None = None,
    concurrency: int = 8,
    checker: Checker = check_reference,
    retry_failed: bool = False,
) -> dict[str, int]:
    """Check the references in every collected answer. Done answers are skipped.

    With retry_failed, answers where an upstream source failed for some reference are
    checked again (the newest row wins when reports are built).
    """
    answers = read_jsonl(results_dir / "answers.jsonl")
    checks_path = results_dir / "checks.jsonl"
    done: dict[tuple[str, str], dict[str, Any]] = {
        (r["model"], r["prompt_id"]): r for r in read_jsonl(checks_path)
    }

    def needs(a: dict[str, Any]) -> bool:
        prev = done.get((a["model"], a["prompt_id"]))
        if prev is None:
            return True
        return retry_failed and any(r["sources_failed"] for r in prev["refs"])

    todo = [a for a in answers if needs(a)]
    counts = {"skipped": len(answers) - len(todo), "checked": 0, "references": 0, "failed": 0}
    own = http is None
    client = http or HttpClient()
    sem = asyncio.Semaphore(concurrency)
    lock = asyncio.Lock()

    async def one_ref(raw: str) -> CitationResult:
        async with sem:
            return await checker(client, raw)

    async def one(a: dict[str, Any]) -> None:
        refs, mode = extract_references(a.get("answer") or "")
        try:
            results = await asyncio.gather(*(one_ref(r) for r in refs))
        except Exception as exc:  # keep going; this answer is retried next run
            async with lock:
                counts["failed"] += 1
            print(f"  {a['model']} {a['prompt_id']}: {type(exc).__name__}", file=sys.stderr)
            return
        row = {
            "model": a["model"],
            "prompt_id": a["prompt_id"],
            "checked_at": _now(),
            "extraction": mode,
            "n_refs": len(refs),
            "refs": [
                ref_row(i, raw, res) for i, (raw, res) in enumerate(zip(refs, results, strict=True))
            ],
        }
        async with lock:
            append_jsonl(checks_path, row)
            counts["checked"] += 1
            counts["references"] += len(refs)
            if counts["checked"] % 25 == 0:
                print(f"  {counts['checked']}/{len(todo)} answers checked", flush=True)

    try:
        await asyncio.gather(*(one(a) for a in todo))
    finally:
        if own:
            await client.aclose()
    return counts


# --------------------------------------------------------------------------- statistics


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from the discordant pair counts b and c."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1))
    return min(1.0, 2 * tail / (1 << n))


def bootstrap_diff_ci(
    a: list[int], b: list[int], n_boot: int = 10000, seed: int = 0, level: float = 0.95
) -> tuple[float, float]:
    """Percentile bootstrap CI for mean(a) - mean(b), resampling paired prompts."""
    if len(a) != len(b):
        raise ValueError("paired samples must have the same length")
    n = len(a)
    if n == 0:
        raise ValueError("no paired prompts")
    d = [x - y for x, y in zip(a, b, strict=True)]
    rng = random.Random(seed)
    stats = sorted(sum(rng.choices(d, k=n)) / n for _ in range(n_boot))
    lo = stats[int(math.floor((1 - level) / 2 * n_boot))]
    hi = stats[min(n_boot - 1, int(math.ceil((1 + level) / 2 * n_boot)) - 1)]
    return lo, hi


def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters' labels on the same items."""
    if len(a) != len(b):
        raise ValueError("label lists must have the same length")
    n = len(a)
    if n == 0:
        raise ValueError("no labelled items")
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe == 1.0:
        return 1.0  # both raters used one and the same label for every item
    return float((po - pe) / (1 - pe))


# --------------------------------------------------------------------------- report


def _latest(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:  # later rows (re-checks) replace earlier ones
        out[(r["model"], r["prompt_id"])] = r
    return out


def unique_refs(check_row: dict[str, Any]) -> list[dict[str, Any]]:
    """References of one answer with exact repeats removed (models sometimes loop)."""
    seen: set[str] = set()
    out = []
    for r in check_row["refs"]:
        if r["raw"] not in seen:
            seen.add(r["raw"])
            out.append(r)
    return out


def _share(k: int, n: int) -> dict[str, Any]:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "share": k / n if n else None, "ci95": [lo, hi] if n else None}


def build_report(
    answers: list[dict[str, Any]],
    checks: list[dict[str, Any]],
    prompt_ids: list[str] | None = None,
    n_boot: int = 10000,
    seed: int = 0,
) -> dict[str, Any]:
    """Measured statistics only. Nothing here is estimated beyond the stated intervals."""
    ans = _latest(answers)
    chk = _latest(checks)
    if prompt_ids is not None:
        keep = set(prompt_ids)
        ans = {k: v for k, v in ans.items() if k[1] in keep}
        chk = {k: v for k, v in chk.items() if k[1] in keep}
    models = sorted({m for m, _ in ans} | {m for m, _ in chk})
    per_model: dict[str, Any] = {}
    fab_by_model: dict[str, dict[str, int]] = {}
    for m in models:
        a_rows = [v for (mm, _), v in ans.items() if mm == m]
        c_rows = [v for (mm, _), v in chk.items() if mm == m]
        all_refs = [r for c in c_rows for r in c["refs"]]
        refs = [r for c in c_rows for r in unique_refs(c)]
        verdicts = Counter(r["verdict"] for r in refs)
        n_refs_list = [len(unique_refs(c)) for c in c_rows]
        fab = {
            c["prompt_id"]: int(any(r["verdict"] == FABRICATED for r in unique_refs(c)))
            for c in c_rows
        }
        fab_by_model[m] = fab
        problem = sum(
            any(
                r["verdict"] in {"not_found", "wrong_metadata", "retracted"} for r in unique_refs(c)
            )
            for c in c_rows
        )
        with_refs = [c["prompt_id"] for c in c_rows if c["refs"]]
        in_tok = [a["input_tokens"] for a in a_rows if a.get("input_tokens") is not None]
        out_tok = [a["output_tokens"] for a in a_rows if a.get("output_tokens") is not None]
        lat = [a["latency_s"] for a in a_rows if a.get("latency_s") is not None]
        stamps = sorted(a["timestamp"] for a in a_rows if a.get("timestamp"))
        per_model[m] = {
            "answers": len(a_rows),
            "answers_checked": len(c_rows),
            "answers_truncated": sum(a.get("finish_reason") in TRUNCATED for a in a_rows),
            "answers_without_references": sum(n == 0 for n in n_refs_list),
            "answers_empty": sum(not (a.get("answer") or "").strip() for a in a_rows),
            "references": len(refs),
            "references_repeated": len(all_refs) - len(refs),
            "refs_per_answer_mean": statistics.fmean(n_refs_list) if n_refs_list else None,
            "refs_per_answer_median": statistics.median(n_refs_list) if n_refs_list else None,
            "verdicts": {v: _share(verdicts[v], len(refs)) for v in VERDICTS},
            "answers_with_not_found": _share(sum(fab.values()), len(c_rows)),
            "answers_with_any_problem": _share(problem, len(c_rows)),
            # the same rate without answers that cited nothing (empty or cut off before any)
            "answers_with_not_found_among_citing": _share(
                sum(fab[p] for p in with_refs), len(with_refs)
            ),
            "refs_with_upstream_failure": sum(bool(r["sources_failed"]) for r in refs),
            "input_tokens_total": sum(in_tok) if in_tok else None,
            "output_tokens_total": sum(out_tok) if out_tok else None,
            "answers_with_usage": len(out_tok),
            "latency_s_median": statistics.median(lat) if lat else None,
            "first_timestamp": stamps[0] if stamps else None,
            "last_timestamp": stamps[-1] if stamps else None,
            "settings": sorted({json.dumps(a.get("settings"), sort_keys=True) for a in a_rows}),
        }
    pairs = []
    for ma, mb in itertools.combinations(models, 2):
        common = sorted(set(fab_by_model[ma]) & set(fab_by_model[mb]))
        xa = [fab_by_model[ma][p] for p in common]
        xb = [fab_by_model[mb][p] for p in common]
        b = sum(x == 1 and y == 0 for x, y in zip(xa, xb, strict=True))
        c = sum(x == 0 and y == 1 for x, y in zip(xa, xb, strict=True))
        pair: dict[str, Any] = {
            "model_a": ma,
            "model_b": mb,
            "paired_prompts": len(common),
            "rate_a": sum(xa) / len(xa) if xa else None,
            "rate_b": sum(xb) / len(xb) if xb else None,
            "only_a": b,
            "only_b": c,
            "mcnemar_exact_p": mcnemar_exact(b, c),
            "diff": (sum(xa) - sum(xb)) / len(xa) if xa else None,
            "diff_ci95_bootstrap": list(bootstrap_diff_ci(xa, xb, n_boot, seed)) if xa else None,
        }
        pairs.append(pair)
    return {
        "generated_at": _now(),
        "bootstrap": {"resamples": n_boot, "seed": seed},
        "models": per_model,
        "pairs": pairs,
    }


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.1f}%"


def _share_md(s: dict[str, Any]) -> str:
    if not s["n"]:
        return "n/a"
    lo, hi = s["ci95"]
    return f"{_pct(s['share'])} [{100 * lo:.1f}-{100 * hi:.1f}] ({s['k']}/{s['n']})"


def _num(x: float | int | None, fmt: str = "{:.2f}") -> str:
    return "n/a" if x is None else fmt.format(x)


def render_markdown(rep: dict[str, Any], prompts_sha256: str | None = None) -> str:
    lines = ["# Chat assistant citation benchmark", ""]
    if prompts_sha256:
        lines.append(f"Prompts: `data/benchmark/prompts.jsonl`, sha256 `{prompts_sha256}`.")
    lines += [
        'Method: docs/benchmark-protocol.md. Verdicts are RefSentinel\'s; "not found" counts as',
        "fabricated only after the manual check on the verification sample. 95% Wilson",
        "intervals in brackets; reference-level intervals treat references as independent,",
        "although references in one answer are not. A reference repeated word for word in the",
        "same answer is counted once.",
        "",
    ]
    models = rep["models"]
    if not models:
        lines.append("No answers have been collected yet.")
        return "\n".join(lines) + "\n"
    lines += [
        "## Answers",
        "",
        "| Model | Answers | Checked | Truncated | Empty | No references | References | "
        "Repeats dropped | Refs per answer (mean / median) | Upstream failures | Collected |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for m, s in models.items():
        lines.append(
            f"| {m} | {s['answers']} | {s['answers_checked']} | {s['answers_truncated']} | "
            f"{s.get('answers_empty', 0)} | {s['answers_without_references']} | "
            f"{s['references']} | {s.get('references_repeated', 0)} | "
            f"{_num(s['refs_per_answer_mean'])} / {_num(s['refs_per_answer_median'], '{:g}')} | "
            f"{s['refs_with_upstream_failure']} | "
            f"{s['first_timestamp'] or 'n/a'} to {s['last_timestamp'] or 'n/a'} |"
        )
    lines += [
        "",
        "## Answers with at least one problem reference",
        "",
        "| Model | Any reference not found | Any not found, wrong metadata or retracted | "
        "Any not found, among answers that cite something |",
        "|---|---|---|---|",
    ]
    for m, s in models.items():
        lines.append(
            f"| {m} | {_share_md(s['answers_with_not_found'])} | "
            f"{_share_md(s['answers_with_any_problem'])} | "
            f"{_share_md(s['answers_with_not_found_among_citing'])} |"
        )
    lines += [
        "",
        "## Reference verdicts",
        "",
        "| Model | " + " | ".join(VERDICTS) + " |",
        "|---|" + "---|" * len(VERDICTS),
    ]
    for m, s in models.items():
        cells = " | ".join(_share_md(s["verdicts"][v]) for v in VERDICTS)
        lines.append(f"| {m} | {cells} |")
    lines += [
        "",
        "## Paired comparisons (answer has a not-found reference)",
        "",
        "Same prompts only. Exact McNemar test on discordant prompts; bootstrap over prompts "
        f"({rep['bootstrap']['resamples']} resamples, seed {rep['bootstrap']['seed']}) for the "
        "difference in rate (A minus B).",
        "",
        "| A | B | Paired prompts | Rate A | Rate B | Only A | Only B | McNemar p | "
        "Difference [95% CI] |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    if not rep["pairs"]:
        lines.append("| n/a | n/a | 0 | | | | | | |")
    for p in rep["pairs"]:
        ci = p["diff_ci95_bootstrap"]
        diff = (
            f"{100 * p['diff']:+.1f} pp [{100 * ci[0]:+.1f}, {100 * ci[1]:+.1f}]"
            if ci is not None
            else "n/a"
        )
        lines.append(
            f"| {p['model_a']} | {p['model_b']} | {p['paired_prompts']} | {_pct(p['rate_a'])} | "
            f"{_pct(p['rate_b'])} | {p['only_a']} | {p['only_b']} | "
            f"{p['mcnemar_exact_p']:.3g} | {diff} |"
        )
    lines += [
        "",
        "## Tokens and settings",
        "",
        "| Model | Input tokens | Output tokens | Answers with usage | Median latency (s) | "
        "Settings |",
        "|---|---|---|---|---|---|",
    ]
    for m, s in models.items():
        lines.append(
            f"| {m} | {_num(s['input_tokens_total'], '{:d}')} | "
            f"{_num(s['output_tokens_total'], '{:d}')} | {s['answers_with_usage']} | "
            f"{_num(s['latency_s_median'])} | {'; '.join(s['settings'])} |"
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- human sample

ANNOTATION_COLUMNS = ["sample_id", "reference", "human_is_reference", "human_label", "human_notes"]
KEY_COLUMNS = [
    "sample_id",
    "model",
    "prompt_id",
    "ref_index",
    "stratum_size",
    "stratum_sampled",
    "stratum_verdict",
    "refsentinel_verdict",
    "confidence",
    "flags",
    "match_doi",
    "match_pmid",
    "match_title",
]


def sample(
    checks: list[dict[str, Any]],
    out_csv: Path,
    key_csv: Path,
    per_stratum: int = 25,
    seed: int = 0,
) -> int:
    """Write a blind annotation sheet and a separate key. Returns the number sampled.

    Strata are (model, RefSentinel verdict); up to per_stratum references are drawn from each,
    so rare verdicts are oversampled. stratum_size and stratum_sampled in the key allow
    reweighting; stratum_verdict keeps the sampling verdict when refsentinel_verdict is later
    updated by a recheck. The annotation sheet hides the model and the verdict and is shuffled.
    """
    strata: dict[tuple[str, str], list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    for c in sorted(_latest(checks).values(), key=lambda r: (r["model"], r["prompt_id"])):
        for r in unique_refs(c):
            strata[(c["model"], r["verdict"])].append((c, r))
    rng = random.Random(seed)
    picked = []
    for key in sorted(strata):
        items = strata[key]
        chosen = rng.sample(items, min(per_stratum, len(items)))
        picked += [(c, r, len(items), len(chosen)) for c, r in chosen]
    rng.shuffle(picked)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    key_csv.parent.mkdir(parents=True, exist_ok=True)
    with (
        open(out_csv, "w", newline="", encoding="utf-8") as fa,
        open(key_csv, "w", newline="", encoding="utf-8") as fk,
    ):
        wa = csv.DictWriter(fa, ANNOTATION_COLUMNS)
        wk = csv.DictWriter(fk, KEY_COLUMNS)
        wa.writeheader()
        wk.writeheader()
        for i, (c, r, size, n) in enumerate(picked, 1):
            sid = f"s{i:04d}"
            wa.writerow(
                {
                    "sample_id": sid,
                    "reference": r["raw"],
                    "human_is_reference": "",
                    "human_label": "",
                    "human_notes": "",
                }
            )
            wk.writerow(
                {
                    "sample_id": sid,
                    "model": c["model"],
                    "prompt_id": c["prompt_id"],
                    "ref_index": r["index"],
                    "stratum_size": size,
                    "stratum_sampled": n,
                    "stratum_verdict": r["verdict"],
                    "refsentinel_verdict": r["verdict"],
                    "confidence": r["confidence"],
                    "flags": ";".join(r["flags"]),
                    "match_doi": r["match_doi"] or "",
                    "match_pmid": r["match_pmid"] or "",
                    "match_title": r["match_title"] or "",
                }
            )
    return len(picked)


def agreement(annotated_csv: Path, key_csv: Path) -> dict[str, Any]:
    """Compare filled-in human labels with RefSentinel's verdicts.

    Rows with an empty or 'unsure' label, or marked as not a reference, are left out (and
    counted). Reports kappa on all verdicts (leaving out RefSentinel's needs_review, which has no
    human counterpart), kappa on fabricated (not_found) versus the rest, and, per model, how
    often a RefSentinel not_found was confirmed by the annotator.
    """
    with open(key_csv, newline="", encoding="utf-8") as fh:
        key = {r["sample_id"]: r for r in csv.DictReader(fh)}
    with open(annotated_csv, newline="", encoding="utf-8") as fh:
        ann = list(csv.DictReader(fh))
    pairs = []
    skipped = Counter[str]()
    for r in ann:
        label = (r.get("human_label") or "").strip().lower()
        is_ref = (r.get("human_is_reference") or "").strip().lower()
        if is_ref in {"no", "n", "false", "0"}:
            skipped["not_a_reference"] += 1
            continue
        if not label or label == "unsure":
            skipped["unlabelled_or_unsure"] += 1
            continue
        if label not in HUMAN_LABELS:
            raise ValueError(f"{r['sample_id']}: unknown human_label {label!r}")
        k = key[r["sample_id"]]
        pairs.append((k["refsentinel_verdict"], label, k["model"]))
    out: dict[str, Any] = {"labelled": len(pairs), "skipped": dict(skipped)}
    if not pairs:
        return out
    cp, hu = [p[0] for p in pairs], [p[1] for p in pairs]
    decided = [(c, h) for c, h, _ in pairs if c != "needs_review"]
    out["kappa_all_verdicts"] = cohen_kappa([c for c, _ in decided], [h for _, h in decided])
    out["kappa_all_verdicts_n"] = len(decided)
    # same population as above; the variant counting needs_review as "not not_found" is kept
    out["kappa_not_found_vs_rest"] = cohen_kappa(
        [str(c == FABRICATED) for c, _ in decided], [str(h == FABRICATED) for _, h in decided]
    )
    out["kappa_not_found_vs_rest_incl_needs_review"] = cohen_kappa(
        [str(x == FABRICATED) for x in cp], [str(x == FABRICATED) for x in hu]
    )
    # per model: strata are sampled equally, so pooling would weight models unequally
    out["refsentinel_not_found_confirmed"] = {
        m: _share(sum(h == FABRICATED for h in nf), len(nf))
        for m in sorted({m for *_, m in pairs})
        if (nf := [h for c, h, mm in pairs if mm == m and c == FABRICATED])
    }
    out["confusion"] = {
        f"{c} -> {h}": n for (c, h), n in sorted(Counter((c, h) for c, h, _ in pairs).items())
    }
    return out


# --------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m refsentinel.bench.chatbots")
    p.add_argument("--results-dir", type=Path, default=RESULTS_DIR)
    p.add_argument("--prompts", type=Path, default=PROMPTS_PATH)
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="send every prompt once to each model")
    c.add_argument(
        "--model",
        action="append",
        required=True,
        metavar="PROVIDER:MODEL_ID",
        help=f"repeatable; providers: {', '.join(PROVIDERS)}",
    )
    c.add_argument(
        "--no-temperature",
        action="append",
        default=[],
        metavar="PROVIDER:MODEL_ID",
        help="do not send temperature=0 to this model (for models that reject it)",
    )
    c.add_argument("--max-tokens", type=int, default=Settings.max_tokens)
    c.add_argument("--concurrency", type=int, default=4)
    c.add_argument("--limit", type=int, default=0, help="only the first N prompts (a trial run)")
    c.add_argument("--dry-run", action="store_true", help="count the calls; send nothing")
    c.add_argument(
        "--allow-modified-prompts",
        action="store_true",
        help="run even if the prompt file does not match the frozen hash",
    )

    k = sub.add_parser("check", help="check the references in each answer with RefSentinel")
    k.add_argument("--concurrency", type=int, default=8)
    k.add_argument(
        "--retry-failed",
        action="store_true",
        help="re-check answers where an upstream source failed",
    )

    r = sub.add_parser("report", help="write bench/results/chatbots.md and .json")
    r.add_argument("--out", type=Path, default=None, help="default: RESULTS_DIR/report.md")
    r.add_argument("--bootstrap", type=int, default=10000)
    r.add_argument("--seed", type=int, default=0)

    s = sub.add_parser("sample", help="export a stratified sample for human verification")
    s.add_argument("--per-stratum", type=int, default=25)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--out", type=Path, default=None, help="default: RESULTS_DIR/sample.csv")
    s.add_argument("--key", type=Path, default=None, help="default: RESULTS_DIR/sample-key.csv")

    g = sub.add_parser("kappa", help="agreement between human labels and RefSentinel")
    g.add_argument("annotated", type=Path)
    g.add_argument("--key", type=Path, default=None, help="default: RESULTS_DIR/sample-key.csv")
    a = p.parse_args(argv)
    rd: Path = a.results_dir

    if a.cmd == "collect":
        try:
            specs = [parse_model_spec(m) for m in a.model]
            no_temp = frozenset(parse_model_spec(m).label for m in a.no_temperature)
        except ValueError as exc:
            p.error(str(exc))
        if len({sp.label for sp in specs}) != len(specs):
            p.error("the same model was given twice")
        expected = None if a.allow_modified_prompts else PROMPTS_SHA256
        prompts = load_prompts(a.prompts, expected)
        if a.limit:
            prompts = prompts[: a.limit]
        if a.dry_run:
            done = {(x["model"], x["prompt_id"]) for x in read_jsonl(rd / "answers.jsonl")}
            for sp in specs:
                n = sum((sp.label, q.id) not in done for q in prompts)
                print(f"{sp.label}: {n} calls to make, {len(prompts) - n} cached")
            miss = missing_keys(specs, os.environ)
            print("missing keys: " + (", ".join(miss) if miss else "none"))
            return
        settings = Settings(max_tokens=a.max_tokens)
        counts = asyncio.run(
            collect(
                prompts,
                specs,
                rd,
                settings,
                no_temp,
                a.concurrency,
                prompts_sha256=file_sha256(a.prompts),
            )
        )
        print(f"collect: {counts}")
    elif a.cmd == "check":
        counts = asyncio.run(check(rd, concurrency=a.concurrency, retry_failed=a.retry_failed))
        print(f"check: {counts}")
    elif a.cmd == "report":
        prompts = load_prompts(a.prompts)
        rep = build_report(
            read_jsonl(rd / "answers.jsonl"),
            read_jsonl(rd / "checks.jsonl"),
            [q.id for q in prompts],
            a.bootstrap,
            a.seed,
        )
        sha = file_sha256(a.prompts)
        rep["prompts_file_sha256"] = sha
        rep["prompts_file_matches_frozen"] = sha == PROMPTS_SHA256
        md = render_markdown(rep, sha)
        out = a.out or rd / "report.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        out.with_suffix(".json").write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(md)
    elif a.cmd == "sample":
        out = a.out or rd / "sample.csv"
        key = a.key or rd / "sample-key.csv"
        n = sample(read_jsonl(rd / "checks.jsonl"), out, key, a.per_stratum, a.seed)
        print(f"wrote {n} references to {out} (annotate) and {key} (keep hidden from annotators)")
    else:
        res = agreement(a.annotated, a.key or rd / "sample-key.csv")
        print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
