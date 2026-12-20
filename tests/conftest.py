import sys
from pathlib import Path

import pytest

# tools/ holds test helpers (e.g. the Windows voice used to make speech clips)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
# tests/ itself, so test modules can share fakes (e.g. test_phase2.FakeClient)
sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(autouse=True)
def mozhi_home(tmp_path, monkeypatch):
    """Every test gets its own data folder, never the real %APPDATA%\\Mozhi."""
    home = tmp_path / "MozhiHome"
    monkeypatch.setenv("MOZHI_HOME", str(home))
    return home
