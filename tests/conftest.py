"""Keep tests hermetic: never pick up a locally built retraction index."""

import pytest

from citeproof import retractions


@pytest.fixture(autouse=True)
def _no_local_retraction_index(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    missing = tmp_path_factory.getbasetemp() / "no-index.sqlite"
    monkeypatch.setenv("CITEPROOF_RETRACTION_INDEX", str(missing))
    retractions.default_index.cache_clear()
