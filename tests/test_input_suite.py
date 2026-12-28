"""G4 input-handling suite (data/gold/g4_inputs.jsonl), run offline on every test run."""

from __future__ import annotations

from typing import Any

import pytest

from refsentinel.bench import inputs
from refsentinel.sources import doi_path

CASES = inputs.load()


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_input_case(case: dict[str, Any]) -> None:
    out = inputs.evaluate(case)
    assert out["ok"], out


@pytest.mark.parametrize(
    ("doi", "ok"),
    [
        ("10.1038/nature12373", True),
        ("10.1002/(SICI)1097-0258(19980430)17:8<857::AID-SIM777>3.0.CO;2-E", True),
        ("10.1234/../../members/x", False),
        ("10.1234/./x", False),
        ("10.1234//x", False),
        ("11.1234/x", False),
    ],
)
def test_doi_path(doi: str, ok: bool) -> None:
    assert (doi_path(doi) is not None) is ok


def test_off_path_detection() -> None:
    assert inputs._off_path(["https://api.crossref.org/members/x"])
    assert inputs._off_path(["https://evil.example/works/1"])
    assert not inputs._off_path(["https://api.crossref.org/works/10.1/x"])
