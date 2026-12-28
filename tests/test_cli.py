from pathlib import Path

import pytest

from refsentinel import cli
from refsentinel.models import CitationResult, ParsedReference, Verdict


@pytest.mark.parametrize(
    ("verdict", "failed", "code"),
    [
        (Verdict.VERIFIED, [], 0),
        (Verdict.NEEDS_REVIEW, ["pubmed", "crossref", "europepmc"], 3),
        (Verdict.NOT_FOUND, ["pubmed"], 1),
    ],
)
def test_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verdict, failed, code) -> None:  # type: ignore[no-untyped-def]
    async def fake(refs: list[str]) -> list[CitationResult]:
        ref = ParsedReference(raw=refs[0])
        return [
            CitationResult(
                reference=ref,
                verdict=verdict,
                confidence=0.5,
                sources_failed=failed,
                explanation="x",
            )
        ]

    monkeypatch.setattr(cli, "check_references", fake)
    f = tmp_path / "refs.txt"
    f.write_text("Smith J. A long enough reference title. Nature. 2020;1:1-2.\n")
    assert cli.main([str(f)]) == code
