"""A saved upload login that the service refuses: say where it came from, and let people type their own."""
from __future__ import annotations

import json

import pytest

from ceh_biomonitoring import upload
from ceh_biomonitoring.settings import Settings

GOOD = ("jo.bloggs.ukceh", "right")


@pytest.fixture
def service(tmp_path, monkeypatch):
    creds = tmp_path / "credentials.json"
    creds.write_text(json.dumps({"UKCEH_username": "old-shared", "UKCEH_password": "old",
                                 "UPLOAD_URL": "http://127.0.0.1:9/"}))
    creds.chmod(0o600)
    monkeypatch.setenv("CEHBIO_CREDENTIALS", str(creds))
    monkeypatch.delenv("CEHBIO_UPLOAD_USER", raising=False)
    monkeypatch.delenv("CEHBIO_UPLOAD_PASSWORD", raising=False)
    calls = []

    def deployments(self):
        if self._deps is not None:
            return list(self._deps)
        calls.append(self.auth["username"])
        if (self.auth["username"], self.auth["password"]) != GOOD:
            raise PermissionError("no")
        return [{"deployment_id": "dep000123", "status": "active", "country": "United Kingdom"}]
    monkeypatch.setattr(upload.UploadService, "deployments", deployments)
    return Settings.load(profile="local", settings_file=tmp_path / "x.yml"), calls


def test_refused_saved_login_says_where_it_came_from(service, monkeypatch, capsys):
    s, calls = service
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit) as e:
        upload.login(s)
    out = capsys.readouterr().out
    assert "credentials file" in out and "UKCEH_username" in out and "old shared login" in str(e.value)
    assert "old" not in out.replace("old shared", "").replace("older", "")       # never the password


def test_type_your_own_login_instead(service, monkeypatch, capsys):
    s, calls = service
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter(["y", GOOD[0]])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(upload.getpass, "getpass", lambda prompt="": GOOD[1])
    svc = upload.login(s)
    assert calls == ["old-shared", GOOD[0]] and svc.deployments()[0]["deployment_id"] == "dep000123"
    assert calls == ["old-shared", GOOD[0]]                                     # fetched once, then kept
    assert "That worked" in capsys.readouterr().out


def test_no_saved_login_asks(service, monkeypatch, tmp_path):
    s, calls = service
    monkeypatch.setenv("CEHBIO_CREDENTIALS", str(tmp_path / "missing.json"))
    answers = iter([GOOD[0]])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(upload.getpass, "getpass", lambda prompt="": GOOD[1])
    assert upload.login(s).deployments() and calls == [GOOD[0]]
