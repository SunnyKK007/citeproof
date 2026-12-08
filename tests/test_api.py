from fastapi.testclient import TestClient

from citeproof.api import MAX_REFERENCES, app


def test_healthz() -> None:
    with TestClient(app) as c:
        assert c.get("/healthz").json()["status"] == "ok"


def test_rejects_oversized_lists() -> None:
    text = "\n".join(
        f"Author A. Title number {i} about a topic. J X. 2020;1:{i}."
        for i in range(MAX_REFERENCES + 1)
    )
    with TestClient(app) as c:
        assert c.post("/v1/check", json={"text": text}).status_code == 413
