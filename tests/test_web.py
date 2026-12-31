"""Web page, status, metrics and claim endpoints of the REST API (offline)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from refsentinel.api import app


def test_index_and_static_assets_with_security_headers() -> None:
    with TestClient(app) as c:
        page = c.get("/")
        assert page.status_code == 200 and "RefSentinel" in page.text
        assert "script-src 'self'" in page.headers["content-security-policy"]
        assert page.headers["x-content-type-options"] == "nosniff"
        js = c.get("/static/app.js")
        assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
        assert "innerHTML" not in js.text.replace("never innerHTML", "")
        assert c.get("/static/app.css").status_code == 200
        assert c.get("/static/theme.js").status_code == 200
        font = c.get("/static/source-sans-3.woff2")
        assert font.status_code == 200 and font.headers["content-type"] == "font/woff2"
        assert font.content[:4] == b"wOF2"  # served as bytes, not decoded text


@pytest.mark.parametrize("name", ["index.html", "..%2Fapi.py", "secret.txt"])
def test_static_is_an_allow_list(name: str) -> None:
    with TestClient(app) as c:
        assert c.get(f"/static/{name}").status_code == 404


def test_status_reports_capabilities(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("REFSENTINEL_VERIFIER", str(tmp_path))
    with TestClient(app) as c:
        s = c.get("/v1/status").json()
    assert s["claim_verifier"] is False and s["retraction_index"] is None
    assert set(s) == {"version", "retraction_index", "claim_verifier", "llm_review"}


def test_claim_without_verifier_is_503(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("REFSENTINEL_VERIFIER", str(tmp_path))
    with TestClient(app) as c:
        r = c.post("/v1/claim", json={"claim": "Aspirin works.", "pmid": "123"})
    assert r.status_code == 503


def test_claim_input_is_validated() -> None:
    with TestClient(app) as c:
        r = c.post("/v1/claim", json={"claim": "Aspirin works.", "source": "pdf"})
        assert r.status_code == 422
        r = c.post("/v1/claim", json={"claim": "x" * 2001})
        assert r.status_code == 422


def test_metrics_count_requests_without_content() -> None:
    with TestClient(app) as c:
        c.get("/v1/status")
        m = c.get("/v1/metrics").json()
    assert any(k.startswith("/v1/status 200") for k in m["requests"])
    assert "/v1/status" in m["latency_seconds"]
    assert "Aspirin" not in str(m)


def test_unknown_paths_do_not_grow_the_metrics() -> None:
    with TestClient(app) as c:
        for i in range(3):
            c.get(f"/v1/no-such-route-{i}")
        m = c.get("/v1/metrics").json()
    assert not any("no-such-route" in k for k in [*m["requests"], *m["latency_seconds"]])
