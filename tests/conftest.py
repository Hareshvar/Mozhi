import pytest


@pytest.fixture(autouse=True)
def mozhi_home(tmp_path, monkeypatch):
    """Every test gets its own data folder, never the real %APPDATA%\\Mozhi."""
    home = tmp_path / "MozhiHome"
    monkeypatch.setenv("MOZHI_HOME", str(home))
    return home
