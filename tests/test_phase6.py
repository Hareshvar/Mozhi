"""Phase 6: the script installer, the release build and the field-call report."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

from mozhi import __version__
from mozhi.storage import calls as st

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"


# ---- installer and release ----


@pytest.mark.parametrize("name", ["install.ps1", "uninstall.ps1"])
def test_scripts_are_ascii(name):
    """Windows PowerShell 5.1 misreads UTF-8 without a BOM."""
    (PACKAGING / name).read_bytes().decode("ascii")


def test_installer_version_matches_the_app():
    text = (PACKAGING / "install.ps1").read_text(encoding="ascii")
    assert f'$Version = "{__version__}"' in text
    assert '$ReleaseZipUrl = ""' in text  # filled only in the release copy
    assert re.search(r'\$PythonSha256 = "[0-9a-f]{64}"', text)
    assert re.search(r'\$PipSha256 = "[0-9a-f]{64}"', text)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{__version__}"' in pyproject


def test_lock_pins_every_requirement_with_a_hash():
    lock = (PACKAGING / "requirements-lock.txt").read_text(encoding="utf-8")
    pinned = dict(
        re.findall(r"^([A-Za-z0-9_.\-]+)==(\S+) \\\n\s+--hash=sha256:[0-9a-f]{64}$", lock, re.M)
    )
    norm = {k.lower().replace("_", "-"): v for k, v in pinned.items()}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            name, ver = line.strip().split("==")
            assert norm.get(name.lower().replace("_", "-")) == ver, name
    assert "proxy-tools" in norm and list((PACKAGING / "vendor").glob("proxy_tools-*.whl"))
    assert "pytest" not in norm and "ruff" not in norm  # no dev tools in the app


def test_release_contains_only_tracked_app_files(monkeypatch, tmp_path):
    import build_release as br

    monkeypatch.setattr(br, "OUT", tmp_path / "release")
    br.build()
    import hashlib
    import zipfile

    zip_path = tmp_path / "release" / f"Mozhi-{__version__}.zip"
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
    top = f"Mozhi-{__version__}/"
    assert all(n.startswith(top) for n in names)
    assert {
        top + f
        for f in (
            "install.ps1",
            "uninstall.ps1",
            "requirements-lock.txt",
            "mozhi.ico",
            "README.txt",
            "mozhi/app.py",
        )
    } <= set(names)
    assert not [n for n in names if ".env" in n or "__pycache__" in n or n.endswith(".pyc")]
    assert not [n for n in names if n.startswith(top + "tests/") or n.startswith(top + "tools/")]
    standalone = (tmp_path / "release" / "install.ps1").read_text(encoding="utf-8-sig")
    sha = re.search(r'\$ReleaseZipSha256 = "([0-9a-f]{64})"', standalone).group(1)
    assert sha == hashlib.sha256(zip_path.read_bytes()).hexdigest()


def test_installed_app_ignores_the_dev_env_file(monkeypatch, tmp_path):
    from mozhi import env

    (tmp_path / ".env").write_text("MOZHI_TEST_VALUE=1\n", encoding="utf-8")
    monkeypatch.setattr(env, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert env.load_env() == {}
    monkeypatch.delattr(sys, "frozen")
    assert env.load_env() == {"MOZHI_TEST_VALUE": "1"}
    monkeypatch.delenv("MOZHI_TEST_VALUE", raising=False)


def test_no_console_log_handler_without_a_console(monkeypatch, tmp_path):
    from mozhi import logging_setup

    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(logging_setup, "_configured", False, raising=False)
    root = logging.getLogger()
    saved = root.handlers[:]
    try:
        logging_setup.setup_logging(tmp_path, console=True)
        assert not [h for h in root.handlers if type(h) is logging.StreamHandler]
    finally:
        for h in root.handlers[:]:
            if h not in saved:
                root.removeHandler(h)
                h.close()


# ---- field report ----


def field_call(root: Path, minute: int, copied: int, flagged: bool) -> str:
    rec = st.CallRecord("en", "ta", datetime(2026, 12, 28, 10, minute), root)
    nums = {
        "source": [{"kind": "count", "value": 1200, "display": "1,200 units"},
                   {"kind": "money", "value": 485, "display": "₹485"},
                   {"kind": "count", "value": 2, "display": "2"}],  # small: not counted
        "mismatch": [{"source": "₹485", "target": "₹480"}],
    }  # fmt: skip
    rec.add_turn("You", "en", "ta", 1.0, "Send 1,200 units at 485", "…", key="you-1", numbers=nums)
    rec.add_turn("Them", "ta", "en", 2.0, "சரி", "OK", key="them-1", flagged=flagged)
    rec.end(datetime(2026, 12, 28, 10, minute + 5), cost_inr=20.0)
    st.update_call(rec.dir.name, root, copied=copied)
    side = {
        "summary": {"voiced_turns": 10, "within_3s": 9},
        "turns": [{"delay_ms": 1800}, {"delay_ms": 2400}],
    }
    rec.write_metrics(
        {
            "outgoing": side,
            "incoming": side,
            "readback": {"confirmed": 2, "not_confirmed": 1},
            "intro_played": True,
        }
    )
    return rec.dir.name


def test_field_report_scores_calls_against_the_prd(tmp_path):
    import field_report as fr

    a = field_call(tmp_path, 0, copied=1, flagged=False)
    b = field_call(tmp_path, 30, copied=0, flagged=True)
    forms = tmp_path / "forms.csv"
    forms.write_text(
        "call_id,role,understood_pct,comfort,needed_translator,numbers_wrong,setup_minutes,notes\n"
        f"{a},host,,,no,0,8,\n{a},other,90,5,,,,\n"
        f"{b},host,,,no,1,,\n{b},other,70,4,,,,\n",
        encoding="utf-8",
    )
    out = tmp_path / "report.md"
    assert fr.main([a, b, "--root", str(tmp_path), "--forms", str(forms), "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    rows = {
        fr.TARGETS[k][0]: line
        for k in fr.TARGETS
        for line in text.splitlines()
        if line.startswith(f"| {fr.TARGETS[k][0]} |")
    }
    assert len(rows) == len(fr.TARGETS)
    assert (
        "2 of 2 with a host form" in rows["Calls completed without a human translator"]
        and "✗" in rows["Calls completed without a human translator"]
    )  # needs 5
    assert "90% of 40 turns" in rows["Turn delay under 3 s"] and "✓" in rows["Turn delay under 3 s"]
    assert "75% of 4 values (host's check)" in rows["Number and date accuracy"]
    assert "80% average" in rows["Listener understood"] and "✓" in rows["Listener understood"]
    assert (
        "1 of 4 turns" in rows["Host-noticed errors (flagged turns)"]
        and "✗" in rows["Host-noticed errors (flagged turns)"]
    )
    assert "8 min" in rows["Setup time"] and "✓" in rows["Setup time"]
    assert "4.5 average" in rows["Other side's comfort"]
    assert "1 of 2 calls" in rows["Summary shared"] and "✗" in rows["Summary shared"]
    assert (
        "₹20.0 average" in rows["Cost per 5-minute call"] and "✓" in rows["Cost per 5-minute call"]
    )


def test_field_report_without_forms_uses_mozhis_own_number_check(tmp_path):
    import field_report as fr

    a = field_call(tmp_path, 0, copied=1, flagged=False)
    rows = [
        fr.call_stats(
            st.load_call(a, tmp_path),
            json.loads((st.call_dir(a, tmp_path) / "metrics.json").read_text(encoding="utf-8")),
            {},
        )
    ]
    text = fr.report(rows)
    assert "50% of 2 values (Mozhi's cross-check only)" in text
    assert "no host forms" in text and "needs data" in text
