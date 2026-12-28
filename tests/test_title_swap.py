"""One swapped content word in a title is reported, harmless variants are not."""

from __future__ import annotations

import pytest

from refsentinel.models import PaperRecord, ParsedReference
from refsentinel.resolve import diffs, title_word_swap

REAL = "Bacterial glutathione: a sacrificial defense against chlorine compounds"


@pytest.mark.parametrize(
    ("cited", "swapped"),
    [
        ("Bacterial glutathione: a sacrificial endocrine against chlorine compounds", True),
        ("Bacterial glutathione: a sacrificial defence against chlorine compounds", False),
        ("Bacterial glutathione: a sacrificial defense against chlorine compound", False),
        ("Bacterial glutathione", False),  # subtitle dropped: not a substitution
        ("Bacterial glutathione: a sacrificial defense against chlorine compounds.", False),
    ],
)
def test_title_word_swap(cited: str, swapped: bool) -> None:
    assert (title_word_swap(cited, REAL) is not None) is swapped


def test_swap_is_reported_as_a_title_difference() -> None:
    ref = ParsedReference(raw="x", title=REAL.replace("defense", "endocrine"), year=1996)
    rec = PaperRecord(source="pubmed", title=REAL, year=1996)
    assert [d.field for d in diffs(ref, rec)] == ["title"]
    assert diffs(ParsedReference(raw="x", title=REAL, year=1996), rec) == []
