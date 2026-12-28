"""train.py data flags, without torch or any training: argument parsing and data assembly."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from refsentinel.claims import datasets, train


def ex(id: str, label: str = "SUPPORTS", source: str = "x") -> datasets.Example:
    return datasets.Example(id, "claim", ["evidence"], label, source)


@pytest.fixture
def fake_data(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def loader(name: str) -> Any:
        def load(split: str, train: bool | None = None) -> list[datasets.Example]:
            calls.append((name, split))
            return [ex(f"{name}-{split}-1", source=name)]

        return load

    for name in ("scifact", "citation_integrity", "healthver"):
        monkeypatch.setattr(datasets, name, loader(name))
    return calls


def synth_row(id: str, status: str = "kept", **kw: Any) -> dict[str, Any]:
    row = {
        "id": id,
        "status": status,
        "label": "MISREPRESENTS" if status == "kept" else None,
        "source_id": "ci-train-3",
        "claim": "Drug X cures disease Y in all patients.",
        "evidence": ["Drug X was associated with improvement in some patients."],
    }
    return {**row, **kw}


def write(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_defaults_are_unchanged() -> None:
    a = train.parse_args([])
    assert (a.out, a.epochs, a.lr, a.batch, a.accum, a.seed, a.limit) == (
        "models/claim-verifier",
        3,
        2e-5,
        8,
        2,
        13,
        0,
    )
    assert (a.healthver, a.synthetic, a.eval_healthver) == (False, "", False)
    assert not train.healthver_eval(a)


def test_default_training_data_is_scifact_and_citint_only(
    fake_data: list[tuple[str, str]],
) -> None:
    data = train.training_data(train.parse_args([]))
    assert [e.source for e in data] == ["scifact", "citation_integrity"]
    assert fake_data == [("scifact", "train"), ("citation_integrity", "train")]


def test_default_report_has_no_healthver(fake_data: list[tuple[str, str]]) -> None:
    splits = train.report_splits(train.parse_args([]))
    assert list(splits) == ["scifact_dev", "citint_test", "citint_dev_oracle", "citint_test_oracle"]
    assert fake_data == []  # loaders are lazy


def test_healthver_flag_adds_train_split_and_evaluation(
    fake_data: list[tuple[str, str]],
) -> None:
    a = train.parse_args(["--healthver"])
    assert [e.source for e in train.training_data(a)][-1] == "healthver"
    assert ("healthver", "train") in fake_data
    splits = train.report_splits(a)
    assert {"healthver_dev", "healthver_test"} <= set(splits)
    fake_data.clear()
    splits["healthver_test"]()
    assert fake_data == [("healthver", "test")]
    assert train.healthver_eval(train.parse_args(["--eval-healthver"]))
    eval_only = train.parse_args(["--eval-healthver"])
    fake_data.clear()
    assert all(e.source != "healthver" for e in train.training_data(eval_only))


def test_synthetic_flag_adds_only_kept_items(
    tmp_path: Path, fake_data: list[tuple[str, str]]
) -> None:
    p = write(
        tmp_path / "s.jsonl",
        [
            synth_row("a", "rewritten"),
            synth_row("a"),  # newest row per id wins
            synth_row("b", "dropped"),
            synth_row("c", "error"),
            synth_row("d"),
            synth_row("d", "error"),  # a later error replaces an earlier keep
        ],
    )
    data = train.training_data(train.parse_args(["--synthetic", str(p)]))
    syn = [e for e in data if e.source == "synthetic"]
    assert [(e.id, e.label) for e in syn] == [("a", "MISREPRESENTS")]
    assert syn[0].evidence == ["Drug X was associated with improvement in some patients."]


@pytest.mark.parametrize(
    "bad",
    [
        {"source_id": "ci-dev-3"},
        {"source_id": "hv-test-9"},
        {"label": "SUPPORTS"},
        {"evidence": []},
    ],
)
def test_synthetic_rejects_leaks_and_bad_rows(tmp_path: Path, bad: dict[str, Any]) -> None:
    p = write(tmp_path / "s.jsonl", [synth_row("a", **bad)])
    with pytest.raises(ValueError):
        train.load_synthetic(p)


def test_synthetic_skips_a_truncated_line(tmp_path: Path) -> None:
    p = tmp_path / "s.jsonl"
    p.write_text(json.dumps(synth_row("a")) + "\n" + '{"id": "b", "sta')
    assert [e.id for e in train.load_synthetic(p)] == ["a"]


def test_synthetic_refuses_hybrid_evidence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(datasets, "RETRIEVAL", "hybrid")
    p = write(tmp_path / "s.jsonl", [synth_row("a")])
    with pytest.raises(ValueError, match="bm25"):
        train.load_synthetic(p)
