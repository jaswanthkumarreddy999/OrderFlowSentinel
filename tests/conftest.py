# Shared test setup.
import pytest

from sentinel import llm_memory


@pytest.fixture(autouse=True)
def _isolated_llm_memory(tmp_path, monkeypatch):
    """Each test gets an empty saved-answers file — never the real data/llm_memory.json."""
    monkeypatch.setattr(llm_memory, "PATH", str(tmp_path / "llm_memory.json"))
    monkeypatch.setattr(llm_memory, "ENABLED", True)
    monkeypatch.setattr(llm_memory, "_data", None)
    yield
