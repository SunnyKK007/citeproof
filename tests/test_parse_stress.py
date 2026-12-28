import pytest

from refsentinel.parse import parse_reference, split_references

from .fixtures.parse_stress import CASES, SPLIT_CASES


@pytest.mark.parametrize(("cid", "style", "raw", "expected"), CASES, ids=[c[0] for c in CASES])
def test_parse_fields(cid: str, style: str, raw: str, expected: dict[str, object]) -> None:
    ref = parse_reference(raw)
    got = {k: getattr(ref, k) for k in expected}
    assert got == expected, f"{cid} ({style})"


@pytest.mark.parametrize(("cid", "text", "n"), SPLIT_CASES, ids=[c[0] for c in SPLIT_CASES])
def test_split(cid: str, text: str, n: int) -> None:
    assert len(split_references(text)) == n
