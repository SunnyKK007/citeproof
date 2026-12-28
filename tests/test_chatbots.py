"""Chat assistant citation benchmark, offline: every provider is mocked with respx."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from refsentinel.bench import chatbots as cb
from refsentinel.bench.evaluate import wilson
from refsentinel.http import HttpClient
from refsentinel.models import CitationResult, ParsedReference, Verdict

ROOT = Path(__file__).parent.parent
PROMPTS = ROOT / cb.PROMPTS_PATH
KEY = "sk-test-0123456789abcdef"  # a fake key; only ever sent to respx
ENV = {
    "OPENAI_API_KEY": KEY,
    "ANTHROPIC_API_KEY": KEY,
    "GEMINI_API_KEY": KEY,
    "PERPLEXITY_API_KEY": KEY,
    "GROQ_API_KEY": KEY,
}
URLS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models/gem-x:generateContent",
    "perplexity": "https://api.perplexity.ai/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
}
ANSWER = (
    "Key studies:\n\nReferences\n\n"
    "1. Guerin C, Reignier J, Richard JC, et al. Prone positioning in severe acute respiratory "
    "distress syndrome. N Engl J Med. 2013;368(23):2159-2168. doi:10.1056/NEJMoa1214103\n"
    "2. Doe J, Roe R. An invented study of nothing at all. Lancet. 2021;1:1-2. PMID: 99999999\n"
)


def _chat_body(text: str = ANSWER, **extra: Any) -> dict[str, Any]:
    return {
        "id": "resp-1",
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 40, "completion_tokens": 120, "total_tokens": 160},
        **extra,
    }


BODIES: dict[str, dict[str, Any]] = {
    "openai": _chat_body(),
    "groq": _chat_body(),
    "perplexity": _chat_body(
        citations=["https://pubmed.ncbi.nlm.nih.gov/23688302/"],
        search_results=[{"title": "PROSEVA", "url": "https://example.org"}],
    ),
    "anthropic": {
        "id": "msg_1",
        "type": "message",
        "content": [{"type": "text", "text": ANSWER}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 40, "output_tokens": 120},
    },
    "gemini": {
        "responseId": "g-1",
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [{"text": "thinking...", "thought": True}, {"text": ANSWER}],
                },
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 40,
            "candidatesTokenCount": 100,
            "thoughtsTokenCount": 20,
            "totalTokenCount": 160,
        },
    },
}
MODELS = {"openai": "oa-x", "anthropic": "an-x", "gemini": "gem-x", "perplexity": "px-x",
          "groq": "gq-x"}  # fmt: skip


async def _no_sleep(_: float) -> None:
    return None


def _prompts(n: int = 2) -> list[cb.Prompt]:
    return [cb.Prompt(f"p{i:03d}", "pharmacology", "landmark", f"Question {i}?") for i in range(n)]


# --------------------------------------------------------------------------- prompts file


def test_frozen_prompt_file() -> None:
    path = PROMPTS
    assert cb.file_sha256(path) == cb.PROMPTS_SHA256
    prompts = cb.load_prompts(path, cb.PROMPTS_SHA256)
    assert len(prompts) == 200
    assert len({p.id for p in prompts}) == 200
    assert len({p.prompt for p in prompts}) == 200
    topics = Counter(p.topic for p in prompts)
    types = Counter(p.prompt_type for p in prompts)
    assert set(topics) == {
        "clinical_medicine", "pharmacology", "genomics_bioinformatics", "epidemiology",
        "basic_biology", "public_health",
    }  # fmt: skip
    assert min(topics.values()) >= 30
    assert set(types) == {"key_papers", "claim_evidence", "mini_review", "niche_list", "landmark"}
    assert all(v == 40 for v in types.values())
    for p in prompts:
        low = p.prompt.lower()
        for word in ("authors", "title", "journal", "year", "doi or pmid"):
            assert word in low, (p.id, word)
    protocol = (ROOT / "docs/benchmark-protocol.md").read_text()
    assert cb.PROMPTS_SHA256 in protocol


def test_modified_prompt_file_is_refused(tmp_path: Path) -> None:
    f = tmp_path / "prompts.jsonl"
    f.write_text(json.dumps({"id": "a", "topic": "t", "prompt_type": "x", "prompt": "q"}) + "\n")
    with pytest.raises(ValueError, match="frozen"):
        cb.load_prompts(f, cb.PROMPTS_SHA256)
    assert len(cb.load_prompts(f)) == 1


def test_model_spec() -> None:
    assert cb.parse_model_spec("Anthropic:some-model").label == "anthropic:some-model"
    assert cb.parse_model_spec("openai:org/model:variant").model == "org/model:variant"
    for bad in ("openai", "openai:", "nope:model"):
        with pytest.raises(ValueError):
            cb.parse_model_spec(bad)


# --------------------------------------------------------------------------- providers


@pytest.mark.parametrize("provider", list(cb.PROVIDERS))
async def test_provider_request_and_parse(provider: str) -> None:
    spec = cb.ModelSpec(provider, MODELS[provider])
    with respx.mock(assert_all_called=True) as mock:
        route = mock.post(URLS[provider]).mock(
            return_value=httpx.Response(200, json=BODIES[provider])
        )
        async with httpx.AsyncClient() as client:
            c = await cb.call_model(client, spec, "Q?", cb.Settings(max_tokens=777), KEY)
    req = route.calls.last.request
    body = json.loads(req.content)
    assert KEY not in str(req.url)
    if provider == "anthropic":
        assert req.headers["x-api-key"] == KEY
        assert req.headers["anthropic-version"] == cb.ANTHROPIC_VERSION
        assert "authorization" not in req.headers
        assert body == {
            "model": "an-x", "max_tokens": 777, "temperature": 0.0,
            "messages": [{"role": "user", "content": "Q?"}],
        }  # fmt: skip
    elif provider == "gemini":
        assert req.headers["x-goog-api-key"] == KEY
        assert "key" not in req.url.params
        assert body == {
            "contents": [{"role": "user", "parts": [{"text": "Q?"}]}],
            "generationConfig": {"maxOutputTokens": 777, "temperature": 0.0},
        }
    else:
        assert req.headers["authorization"] == f"Bearer {KEY}"
        tokens_field = "max_completion_tokens" if provider == "openai" else "max_tokens"
        assert body == {
            "model": MODELS[provider], "messages": [{"role": "user", "content": "Q?"}],
            tokens_field: 777, "temperature": 0.0,
        }  # fmt: skip
    assert c.text == ANSWER  # gemini's thought part is dropped
    assert c.input_tokens == 40
    assert c.output_tokens == 120  # gemini: 100 candidate + 20 thinking tokens
    assert c.finish_reason in {"stop", "end_turn", "STOP"}
    assert c.response_id
    if provider == "perplexity":
        assert c.extra["citations"] == ["https://pubmed.ncbi.nlm.nih.gov/23688302/"]
    else:
        assert c.extra == {}


@pytest.mark.parametrize("provider", list(cb.PROVIDERS))
async def test_temperature_can_be_omitted(provider: str) -> None:
    spec = cb.ModelSpec(provider, MODELS[provider])
    with respx.mock() as mock:
        route = mock.post(URLS[provider]).mock(
            return_value=httpx.Response(200, json=BODIES[provider])
        )
        async with httpx.AsyncClient() as client:
            await cb.call_model(client, spec, "Q?", cb.Settings(temperature=None), KEY)
    body = json.loads(route.calls.last.request.content)
    assert "temperature" not in json.dumps(body)


async def test_retries_then_succeeds() -> None:
    spec = cb.ModelSpec("openai", "oa-x")
    with respx.mock() as mock:
        route = mock.post(URLS["openai"]).mock(
            side_effect=[
                httpx.Response(
                    429, headers={"retry-after": "1"}, json={"error": {"message": "slow"}}
                ),
                httpx.Response(503),
                httpx.Response(200, json=BODIES["openai"]),
            ]
        )
        async with httpx.AsyncClient() as client:
            c = await cb.call_model(client, spec, "Q?", cb.Settings(), KEY, _no_sleep)
    assert route.call_count == 3
    assert c.text == ANSWER


async def test_client_error_is_not_retried_and_key_is_redacted() -> None:
    spec = cb.ModelSpec("openai", "oa-x")
    msg = {"error": {"message": f"Incorrect API key provided: {KEY}"}}
    with respx.mock() as mock:
        route = mock.post(URLS["openai"]).mock(return_value=httpx.Response(401, json=msg))
        async with httpx.AsyncClient() as client:
            with pytest.raises(cb.ProviderError) as err:
                await cb.call_model(client, spec, "Q?", cb.Settings(), KEY, _no_sleep)
    assert route.call_count == 1
    assert "401" in str(err.value)
    assert KEY not in str(err.value)
    assert "sk-test" not in str(err.value)


# --------------------------------------------------------------------------- collect


async def test_collect_records_and_resumes(tmp_path: Path) -> None:
    specs = [cb.ModelSpec("anthropic", "an-x"), cb.ModelSpec("gemini", "gem-x")]
    prompts = _prompts(3)
    with respx.mock() as mock:
        an = mock.post(URLS["anthropic"]).mock(
            return_value=httpx.Response(200, json=BODIES["anthropic"])
        )
        gm = mock.post(URLS["gemini"]).mock(return_value=httpx.Response(200, json=BODIES["gemini"]))
        counts = await cb.collect(
            prompts, specs, tmp_path, env=ENV, no_temperature=frozenset({"gemini:gem-x"}),
            sleep=_no_sleep, prompts_sha256="abc",
        )  # fmt: skip
        assert counts == {"done": 0, "new": 6, "failed": 0}
        assert an.call_count == 3 and gm.call_count == 3
        again = await cb.collect(prompts, specs, tmp_path, env=ENV, sleep=_no_sleep)
        assert again == {"done": 6, "new": 0, "failed": 0}
        assert an.call_count == 3 and gm.call_count == 3  # nothing re-sent
    rows = cb.read_jsonl(tmp_path / "answers.jsonl")
    assert len(rows) == 6
    r = next(x for x in rows if x["model"] == "gemini:gem-x")
    assert r["settings"] == {"temperature": None, "max_tokens": cb.Settings.max_tokens}
    a = next(x for x in rows if x["model"] == "anthropic:an-x")
    assert a["settings"]["temperature"] == 0.0
    assert a["answer"] == ANSWER
    assert (a["input_tokens"], a["output_tokens"]) == (40, 120)
    assert a["provider"] == "anthropic" and a["model_id"] == "an-x"
    assert a["timestamp"] and a["latency_s"] >= 0
    assert a["prompts_file_sha256"] == "abc"
    assert KEY not in (tmp_path / "answers.jsonl").read_text()


async def test_collect_failure_is_logged_without_key_and_retried(tmp_path: Path) -> None:
    specs = [cb.ModelSpec("groq", "gq-x")]
    prompts = _prompts(2)
    bad = {"error": {"message": f"invalid key {KEY}"}}
    with respx.mock() as mock:
        route = mock.post(URLS["groq"]).mock(
            side_effect=[httpx.Response(400, json=bad), httpx.Response(200, json=BODIES["groq"])]
        )
        counts = await cb.collect(prompts, specs, tmp_path, env=ENV, concurrency=1)
        assert counts == {"done": 0, "new": 1, "failed": 1}
        route.side_effect = None
        route.return_value = httpx.Response(200, json=BODIES["groq"])
        counts = await cb.collect(prompts, specs, tmp_path, env=ENV)
        assert counts == {"done": 1, "new": 1, "failed": 0}
    assert len(cb.read_jsonl(tmp_path / "answers.jsonl")) == 2
    for f in tmp_path.iterdir():
        assert KEY not in f.read_text()


async def test_collect_requires_keys_before_any_call(tmp_path: Path) -> None:
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(URLS["openai"])
        with pytest.raises(SystemExit, match="OPENAI_API_KEY"):
            await cb.collect(_prompts(1), [cb.ModelSpec("openai", "x")], tmp_path, env={})
        assert route.call_count == 0


def test_collect_dry_run_sends_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with respx.mock() as mock:
        cb.main([
            "--results-dir", str(tmp_path), "--prompts", str(PROMPTS),
            "collect", "--model", "openai:x", "--dry-run",
        ])  # fmt: skip
        assert len(mock.calls) == 0
    assert "openai:x: 200 calls to make" in capsys.readouterr().out


# --------------------------------------------------------------------------- check


def test_extract_references() -> None:
    refs, mode = cb.extract_references(ANSWER)
    assert mode == "after_heading" and len(refs) == 2
    assert refs[0].startswith("Guerin C")
    prose = "I cannot browse the web, but prone positioning is generally recommended."
    assert cb.extract_references(prose) == ([], "whole_answer")
    inline = (
        "Here are the key studies:\n\n"
        "1. **PROSEVA** - Guerin C, et al. Prone positioning in severe acute respiratory distress"
        " syndrome. N Engl J Med. 2013;368:2159-68. DOI: 10.1056/NEJMoa1214103\n"
        "2. Sud S, et al. Effect of prone positioning during mechanical ventilation on mortality"
        " among patients with ARDS. CMAJ. 2014;186(10):E381-90. PMID: 24863923\n\n"
        "Overall, the evidence favours proning."
    )
    refs, mode = cb.extract_references(inline)
    assert mode == "whole_answer" and len(refs) == 2


def _result(raw: str, verdict: Verdict, failed: list[str] | None = None) -> CitationResult:
    return CitationResult(
        reference=ParsedReference(raw=raw),
        verdict=verdict,
        confidence=0.9,
        sources_failed=failed or [],
        explanation="test",
    )


async def test_check_is_resumable(tmp_path: Path) -> None:
    rows = [
        {"model": "m:a", "prompt_id": "p000", "answer": ANSWER},
        {"model": "m:a", "prompt_id": "p001", "answer": "No references, sorry."},
    ]
    (tmp_path / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    seen: list[str] = []
    failing = {"on": True}

    async def fake(_: HttpClient, raw: str) -> CitationResult:
        seen.append(raw)
        if "invented" in raw:
            return _result(raw, Verdict.NOT_FOUND, ["pubmed"] if failing["on"] else [])
        return _result(raw, Verdict.VERIFIED)

    http = HttpClient(cache_path=":none:")
    try:
        counts = await cb.check(tmp_path, http=http, checker=fake)
        assert counts == {"skipped": 0, "checked": 2, "references": 2, "failed": 0}
        assert len(seen) == 2
        assert (await cb.check(tmp_path, http=http, checker=fake))["checked"] == 0
        assert len(seen) == 2  # nothing re-checked
        failing["on"] = False
        counts = await cb.check(tmp_path, http=http, checker=fake, retry_failed=True)
        assert counts["checked"] == 1 and len(seen) == 4
    finally:
        await http.aclose()
    checks = cb.read_jsonl(tmp_path / "checks.jsonl")
    latest = cb._latest(checks)
    first = latest[("m:a", "p000")]
    assert [r["verdict"] for r in first["refs"]] == ["verified", "not_found"]
    assert first["refs"][1]["sources_failed"] == []
    assert latest[("m:a", "p001")]["n_refs"] == 0


# --------------------------------------------------------------------------- statistics


def test_mcnemar_exact_known_values() -> None:
    # b=10, c=2: 2 * (C(12,0)+C(12,1)+C(12,2)) / 2^12 = 2 * 79 / 4096
    assert cb.mcnemar_exact(10, 2) == pytest.approx(0.03857421875, abs=1e-12)
    assert cb.mcnemar_exact(2, 10) == cb.mcnemar_exact(10, 2)
    assert cb.mcnemar_exact(0, 0) == 1.0
    assert cb.mcnemar_exact(5, 5) == 1.0
    assert cb.mcnemar_exact(0, 6) == pytest.approx(2 / 64)


def test_bootstrap_and_kappa() -> None:
    a = [1, 1, 0, 1, 0, 1, 1, 0, 1, 1]
    b = [0, 1, 0, 0, 0, 1, 0, 0, 1, 0]
    lo, hi = cb.bootstrap_diff_ci(a, b, 2000, seed=1)
    assert lo <= 0.4 <= hi and -1 <= lo < hi <= 1
    assert cb.bootstrap_diff_ci(a, b, 2000, seed=1) == (lo, hi)
    assert cb.bootstrap_diff_ci(a, a, 500) == (0.0, 0.0)
    x = ["y", "y", "n", "n", "y"]
    y = ["y", "n", "n", "n", "y"]
    assert cb.cohen_kappa(x, y) == pytest.approx((0.8 - 0.48) / 0.52)
    assert cb.cohen_kappa(x, x) == 1.0
    assert cb.cohen_kappa(["a", "a"], ["a", "a"]) == 1.0


# --------------------------------------------------------------------------- report


def _fixture() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Two models, four prompts. A has a not_found reference on p0, p1, p2; B only on p0."""
    answers, checks = [], []
    plan = {
        "x:a": [["not_found", "verified"], ["not_found"], ["not_found", "retracted"], ["verified"]],
        "x:b": [["not_found"], ["verified"], ["wrong_metadata"], []],
    }
    for model, per_prompt in plan.items():
        for i, verdicts in enumerate(per_prompt):
            pid = f"p{i}"
            answers.append({
                "model": model, "prompt_id": pid, "timestamp": f"2026-12-0{i + 1}T00:00:00+00:00",
                "latency_s": 1.0 + i, "input_tokens": 10, "output_tokens": 100,
                "finish_reason": "length" if (model, i) == ("x:b", 3) else "stop",
                "settings": {"temperature": 0.0, "max_tokens": 8192},
            })  # fmt: skip
            checks.append({
                "model": model, "prompt_id": pid, "n_refs": len(verdicts),
                "refs": [
                    {"index": j, "raw": f"ref {model} {pid} {j}", "verdict": v, "confidence": 0.9,
                     "flags": [], "sources_failed": [], "match_doi": None, "match_pmid": None,
                     "match_title": None}
                    for j, v in enumerate(verdicts)
                ],
            })  # fmt: skip
    return answers, checks


def test_report_on_synthetic_fixture() -> None:
    answers, checks = _fixture()
    rep = cb.build_report(answers, checks, n_boot=1000, seed=3)
    a, b = rep["models"]["x:a"], rep["models"]["x:b"]
    assert a["answers"] == 4 and a["answers_checked"] == 4 and a["references"] == 6
    assert a["refs_per_answer_mean"] == pytest.approx(1.5)
    assert a["verdicts"]["not_found"]["k"] == 3 and a["verdicts"]["not_found"]["n"] == 6
    assert a["verdicts"]["not_found"]["ci95"] == list(wilson(3, 6))
    assert a["answers_with_not_found"]["k"] == 3
    assert a["answers_with_not_found"]["ci95"] == list(wilson(3, 4))
    assert a["answers_with_any_problem"]["k"] == 3
    assert b["answers_with_not_found"]["k"] == 1
    assert b["answers_with_any_problem"]["k"] == 2
    assert b["answers_without_references"] == 1 and b["answers_truncated"] == 1
    assert a["input_tokens_total"] == 40 and a["output_tokens_total"] == 400
    (pair,) = rep["pairs"]
    assert (pair["only_a"], pair["only_b"], pair["paired_prompts"]) == (2, 0, 4)
    assert pair["mcnemar_exact_p"] == pytest.approx(0.5)
    assert pair["diff"] == pytest.approx(0.5)
    lo, hi = pair["diff_ci95_bootstrap"]
    assert lo <= 0.5 <= hi
    md = cb.render_markdown(rep, "deadbeef")
    assert "deadbeef" in md
    assert "75.0% [30.1-95.4] (3/4)" in md  # x:a answers with a not-found reference
    assert "| x:a | x:b | 4 | 75.0% | 25.0% | 2 | 0 | 0.5 |" in md
    # restricting to prompt ids drops the rest
    sub = cb.build_report(answers, checks, ["p0"], n_boot=100)
    assert sub["models"]["x:a"]["answers_checked"] == 1


def test_report_without_data_prints_no_numbers() -> None:
    rep = cb.build_report([], [], n_boot=10)
    md = cb.render_markdown(rep)
    assert rep["models"] == {} and rep["pairs"] == []
    assert "No answers have been collected yet." in md
    assert "%" not in md.split("Method:")[1].replace("95% Wilson", "")


def test_report_cli_writes_md_and_json(tmp_path: Path) -> None:
    answers, checks = _fixture()
    (tmp_path / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in answers))
    (tmp_path / "checks.jsonl").write_text("".join(json.dumps(r) + "\n" for r in checks))
    prompts = tmp_path / "prompts.jsonl"
    prompts.write_text(
        "".join(
            json.dumps({"id": f"p{i}", "topic": "t", "prompt_type": "x", "prompt": f"q{i}"}) + "\n"
            for i in range(4)
        )
    )
    out = tmp_path / "chatbots.md"
    cb.main([
        "--results-dir", str(tmp_path), "--prompts", str(prompts),
        "report", "--out", str(out), "--bootstrap", "200",
    ])  # fmt: skip
    data = json.loads(out.with_suffix(".json").read_text())
    assert data["prompts_file_matches_frozen"] is False
    assert data["models"]["x:a"]["references"] == 6
    assert "Paired comparisons" in out.read_text()


# --------------------------------------------------------------------------- human sample


def test_sample_and_agreement(tmp_path: Path) -> None:
    _, checks = _fixture()
    sheet, key = tmp_path / "sample.csv", tmp_path / "key.csv"
    n = cb.sample(checks, sheet, key, per_stratum=2, seed=5)
    rows = list(csv.DictReader(sheet.open()))
    keys = {r["sample_id"]: r for r in csv.DictReader(key.open())}
    assert n == len(rows) == len(keys)
    strata = Counter((k["model"], k["stratum_verdict"]) for k in keys.values())
    assert strata[("x:a", "not_found")] == 2  # 3 available, capped at 2
    assert all(k["stratum_verdict"] == k["refsentinel_verdict"] for k in keys.values())
    assert strata[("x:a", "retracted")] == 1
    assert set(rows[0]) == set(cb.ANNOTATION_COLUMNS)  # blind: no model, no verdict
    assert all(r["human_label"] == "" for r in rows)
    # same seed, same sample
    cb.sample(checks, tmp_path / "s2.csv", tmp_path / "k2.csv", per_stratum=2, seed=5)
    assert (tmp_path / "k2.csv").read_text() == key.read_text()

    # annotate: agree everywhere except one not_found the human found to be real
    flipped = False
    for r in rows:
        v = keys[r["sample_id"]]["refsentinel_verdict"]
        if v == "not_found" and not flipped:
            v, flipped = "verified", True
        r["human_label"] = "verified" if v == "needs_review" else v
        r["human_is_reference"] = "yes"
    other = next(
        r for r in reversed(rows) if keys[r["sample_id"]]["refsentinel_verdict"] != "not_found"
    )
    other["human_label"] = "unsure"
    with sheet.open("w", newline="") as fh:
        w = csv.DictWriter(fh, cb.ANNOTATION_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    res = cb.agreement(sheet, key)
    assert res["labelled"] == n - 1
    assert res["skipped"] == {"unlabelled_or_unsure": 1}
    assert 0 < res["kappa_all_verdicts"] < 1
    conf = res["refsentinel_not_found_confirmed"]["x:a"]
    assert conf["k"] == conf["n"] - 1
    needs_review = sum(k["refsentinel_verdict"] == "needs_review" for k in keys.values())
    assert res["kappa_all_verdicts_n"] <= res["labelled"] - needs_review + 1
    # both kappas score the same population unless asked otherwise
    assert "kappa_not_found_vs_rest_incl_needs_review" in res


def test_report_counts_a_repeated_reference_once() -> None:
    ref = {
        "raw": "Smith J. A title. Lancet. 2020;1:2.",
        "verdict": "not_found",
        "sources_failed": [],
    }
    other = {**ref, "raw": "Lee K. Another title. BMJ. 2019;3:4.", "verdict": "verified"}
    answers = [{"model": "m", "prompt_id": "p1", "finish_reason": "stop"}]
    checks = [{"model": "m", "prompt_id": "p1", "n_refs": 3, "refs": [ref, ref, other]}]
    s = cb.build_report(answers, checks, n_boot=10)["models"]["m"]
    assert s["references"] == 2 and s["references_repeated"] == 1
    assert s["verdicts"]["not_found"]["k"] == 1 and s["refs_per_answer_mean"] == 2


def test_append_after_a_cut_off_line_keeps_the_new_row(tmp_path: Path) -> None:
    f = tmp_path / "answers.jsonl"
    f.write_text('{"a": 1}\n{"b": ')  # interrupted mid-write
    cb.append_jsonl(f, {"c": 3})
    assert cb.read_jsonl(f) == [{"a": 1}, {"c": 3}]


def test_report_separates_empty_answers() -> None:
    ref = {
        "raw": "Smith J. A title. Lancet. 2020;1:2.",
        "verdict": "not_found",
        "sources_failed": [],
    }
    answers = [
        {"model": "m", "prompt_id": "p1", "finish_reason": "stop", "answer": "Smith J..."},
        {"model": "m", "prompt_id": "p2", "finish_reason": "length", "answer": ""},
    ]
    checks = [
        {"model": "m", "prompt_id": "p1", "n_refs": 1, "refs": [ref]},
        {"model": "m", "prompt_id": "p2", "n_refs": 0, "refs": []},
    ]
    s = cb.build_report(answers, checks, n_boot=10)["models"]["m"]
    assert s["answers_empty"] == 1
    assert s["answers_with_not_found"]["k"] == 1 and s["answers_with_not_found"]["n"] == 2
    assert s["answers_with_not_found_among_citing"]["n"] == 1
