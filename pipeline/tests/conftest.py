import pytest


@pytest.fixture(autouse=True)
def python_world(monkeypatch):
    """The unit tests use the Python world on purpose; esmini is not installed everywhere."""
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")


@pytest.fixture(autouse=True)
def no_background_videos(monkeypatch):
    """Rendering esmini videos is opt-in per test (test_videos_upload turns it on)."""
    monkeypatch.setenv("HANDOFF_RENDER_VIDEOS", "off")
