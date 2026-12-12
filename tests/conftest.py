import pytest

from pulllog import profile


@pytest.fixture(autouse=True)
def default_profile(monkeypatch):
    """Every test starts on the default profile; a test can switch with use_profile()."""
    monkeypatch.delenv("PULLLOG_PROFILE", raising=False)
    profile.active.cache_clear()
    yield
    profile.active.cache_clear()


@pytest.fixture
def use_profile(monkeypatch):
    def _use(ref):
        monkeypatch.setenv("PULLLOG_PROFILE", str(ref))
        profile.active.cache_clear()
        return profile.active()
    return _use
