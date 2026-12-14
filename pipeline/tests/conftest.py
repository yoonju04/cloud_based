import pytest


@pytest.fixture(autouse=True)
def python_world(monkeypatch):
    """The unit tests use the Python world on purpose; esmini is not installed everywhere."""
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
