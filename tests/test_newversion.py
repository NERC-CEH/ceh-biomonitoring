"""The 'newer version is out' notice: compares versions, checks at most once a day, quiet when off."""
import json

from ceh_biomonitoring import newversion as nv
from ceh_biomonitoring import settings


def _setup(monkeypatch, tmp_path, online="0.4.0"):
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("CEHBIO_NO_UPDATE_CHECK", raising=False)
    monkeypatch.delenv("SLURM_JOB_ID", raising=False)
    calls = []
    monkeypatch.setattr(nv, "_lookup", lambda timeout=3: calls.append(1) or online)
    return calls


def test_versions_compare():
    assert nv.as_tuple("v0.4.0") == (0, 4, 0)
    assert nv.as_tuple("0.3.2.dev1") == (0, 3, 2)
    assert nv.as_tuple("0.10.0") > nv.as_tuple("0.9.9")


def test_notice_once_a_day(monkeypatch, tmp_path):
    calls = _setup(monkeypatch, tmp_path)
    msg = nv.notice("0.3.2")
    assert "0.4.0" in msg and "cehbio update" in msg
    assert nv.notice("0.3.2") and len(calls) == 1          # the second time comes from the cache
    assert json.loads((tmp_path / "latest_version.json").read_text())["latest"] == "0.4.0"
    assert nv.notice("0.4.0") is None and nv.notice("0.5.0") is None
    assert "the newest" in nv.status_line("0.4.0") and "NEWER" in nv.status_line("0.3.2")


def test_offline_and_switched_off(monkeypatch, tmp_path):
    calls = _setup(monkeypatch, tmp_path, online=None)
    assert nv.notice("0.3.2") is None
    assert nv.notice("0.3.2") is None and len(calls) == 1  # offline: not tried again the same day
    assert "offline" in nv.status_line("0.3.2")
    _setup(monkeypatch, tmp_path / "b")
    monkeypatch.setenv("CEHBIO_NO_UPDATE_CHECK", "1")
    assert nv.notice("0.3.2") is None
    monkeypatch.delenv("CEHBIO_NO_UPDATE_CHECK")
    monkeypatch.setenv("SLURM_JOB_ID", "123")               # cluster jobs: no lookups
    assert nv.notice("0.3.2") is None


def test_check_always_looks_afresh(monkeypatch, tmp_path):
    calls = _setup(monkeypatch, tmp_path, online="0.5.1")
    assert nv.notice("0.5.1") is None                       # the day's note now says 0.5.1
    monkeypatch.setattr(nv, "_lookup", lambda timeout=3: calls.append(1) or "0.5.2")   # a release later that day
    assert nv.notice("0.5.1") is None, "other commands still use the day's note"
    assert "NEWER VERSION OUT: 0.5.2" in nv.status_line("0.5.1"), "cehbio check looks again"
    assert "0.5.2" in nv.notice("0.5.1")                    # and the note is updated for the others
    monkeypatch.setattr(nv, "_lookup", lambda timeout=3: None)                        # offline
    line = nv.status_line("0.5.2")
    assert "couldn't check online" in line and "the newest was 0.5.2" in line and "(the newest)" not in line
