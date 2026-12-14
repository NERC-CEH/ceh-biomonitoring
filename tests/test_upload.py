"""Upload tests against a fake upload service (never contacts the real one)."""
from __future__ import annotations

import argparse
from pathlib import Path

import pytest

from ceh_biomonitoring import upload
from ceh_biomonitoring.settings import Settings

DEPLOYMENTS = [
    {"country": "Thailand", "country_code": "THA", "location_name": "Doi Suthep", "camera_id": "cam01",
     "deployment_id": "dep000078", "status": "active"},
    {"country": "Thailand", "country_code": "THA", "location_name": "Old site", "camera_id": "cam02",
     "deployment_id": "dep000070", "status": "inactive"},
]


class FakeService:
    calls: list = []
    stored: set = set()
    fail_once: set = set()
    fail_always: set = set()
    batch = True                 # False: an older service, one link per request
    requests: list = []          # (kind, how many files)

    def __init__(self, url, username, password):
        self.password = password

    def deployments(self):
        return DEPLOYMENTS

    def stored_files(self, base, progress=None):
        FakeService.requests.append(("list", len(FakeService.stored)))
        return {n: 20_000 for n in FakeService.stored}

    def upload_links(self, base, filenames, file_type):
        if not FakeService.batch:
            return None
        FakeService.requests.append(("links", len(filenames)))
        for n in filenames:
            FakeService.calls.append((base["country"], base["deployment"], base["data_type"], n))
        return {n: f"https://example.invalid/put/{n}?X-Amz-Signature=SECRET" for n in filenames}

    def upload_link(self, base, filename, file_type):
        FakeService.requests.append(("link", 1))
        FakeService.calls.append((base["country"], base["deployment"], base["data_type"], filename))
        return f"https://example.invalid/put/{filename}?X-Amz-Signature=SECRET"

    def put(self, link, path, file_type):
        if path.name in FakeService.fail_always:
            raise RuntimeError("Read timed out")
        if path.name in FakeService.fail_once:
            FakeService.fail_once.discard(path.name)
            raise RuntimeError("network hiccup")
        FakeService.stored.add(path.name)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    FakeService.calls, FakeService.stored, FakeService.fail_once = [], set(), {"IMG_0002.JPG"}
    FakeService.fail_always, FakeService.batch, FakeService.requests = set(), True, []
    monkeypatch.setattr(upload, "UploadService", FakeService)
    monkeypatch.setenv("CEHBIO_UPLOAD_USER", "partner")
    monkeypatch.setenv("CEHBIO_UPLOAD_PASSWORD", "hunter2")
    card = tmp_path / "SD"
    (card / "DCIM").mkdir(parents=True)
    for n in ("IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg"):
        (card / "DCIM" / n).write_bytes(b"x" * 20_000)
    (card / "DCIM" / "tiny.jpg").write_bytes(b"x")                 # under 10 KB: skipped
    (card / "$RECYCLE.BIN").mkdir()
    (card / "$RECYCLE.BIN" / "old.jpg").write_bytes(b"x" * 20_000)  # recycle bin: skipped
    s = Settings.load(profile="local", overrides={"outputs_root": str(tmp_path / "out")}, settings_file=tmp_path / "x.yml")
    args = argparse.Namespace(folder=str(card), country="thailand", deployment="Doi Suthep", data_type="snapshot_images",
                              name="Jo Bloggs", test=False, yes=True, skip_remote_check=False, parallel=2,
                              log_dir=str(tmp_path / "logs"))
    return s, args, tmp_path


def test_upload_then_resume(setup, capsys):
    s, args, tmp = setup
    FakeService.fail_always = {"IMG_0003.jpeg"}                           # a file that never gets through
    upload.run(args, s)
    out = capsys.readouterr().out
    assert {c[:3] for c in FakeService.calls} == {("tha", "dep000078", "snapshot_images")}
    # 0002 failed once and went through on the second try in the same run; 0003 kept failing
    assert FakeService.stored == {"IMG_0001.jpg", "IMG_0002.JPG"}
    assert "Trying them again, one at a time" in out and "to try again" in out
    assert "1 file still didn't go through" in out and "--parallel 2" in out
    logtext = next((tmp / "logs").glob("*.csv")).read_text()
    assert "hunter2" not in logtext and "SECRET" not in logtext, "no password or upload link in the log"
    FakeService.calls, FakeService.fail_always = [], set()
    upload.run(args, s)                                                   # second run: resume
    assert [c[3] for c in FakeService.calls] == ["IMG_0003.jpeg"], "only the failed file is tried"
    assert FakeService.stored == {"IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg"}
    assert "Everything is uploaded." in capsys.readouterr().out


def test_inactive_and_unknown_deployments_rejected(setup):
    s, args, _ = setup
    args.deployment = "Old site"
    with pytest.raises(SystemExit):
        upload.run(args, s)


def test_find_files_audio(tmp_path):
    (tmp_path / "a.WAV").write_bytes(b"x" * 20_000)
    (tmp_path / "b.jpg").write_bytes(b"x" * 20_000)
    assert [p.name for p in upload.find_files(tmp_path, "audible_recordings")] == ["a.WAV"]


def _wav(path, rate, extra=b""):
    """A tiny WAV file: optional chunk before the format, then 'fmt ' with this sample rate."""
    import struct
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    body = b"WAVE" + extra + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", 20_000)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 20_000) + body + b"\0" * 20_000)


def test_sample_rate_sorts_audible_from_ultrasound(tmp_path, capsys):
    import struct
    _wav(tmp_path / "audio" / "a1.wav", 48_000)
    _wav(tmp_path / "audio" / "a2.wav", 48_000, extra=b"LIST" + struct.pack("<I", 5) + b"abcde\0")   # odd size, padded
    _wav(tmp_path / "ultrasonic" / "u1.wav", 384_000)
    (tmp_path / "audio" / "odd.wav").write_bytes(b"x" * 20_000)                                     # no header: kept
    assert upload.wav_rate(tmp_path / "audio" / "a2.wav") == 48_000
    files = upload.find_files(tmp_path, "audible_recordings")
    kept, note = upload.sort_by_rate(files, "audible_recordings")
    assert sorted(p.name for p in kept) == ["a1.wav", "a2.wav", "odd.wav"]
    assert "Left out 1 file that looks like ultrasound (bat) recordings (sample rate 384 kHz)" in note
    assert "Upload those as ultrasound_recordings" in note and "1 file had no sample rate" in note
    kept, _ = upload.sort_by_rate(files, "ultrasound_recordings")
    assert sorted(p.name for p in kept) == ["odd.wav", "u1.wav"]
    with pytest.raises(SystemExit, match="None of the recordings"):
        upload.sort_by_rate([tmp_path / "ultrasonic" / "u1.wav"], "audible_recordings")
    assert upload.sort_by_rate(files, "terrestrial_recordings")[0] == files       # saltmarsh types: not checked


def test_dragged_folder_quotes_are_removed():
    from ceh_biomonitoring.upload import clean_path
    assert str(clean_path('  "C:/My Data/site 1"  ')) == str(Path("C:/My Data/site 1"))
    assert str(clean_path("'/data/site'")) == str(Path("/data/site"))


def test_login_read_from_credentials_file(tmp_path, monkeypatch):
    import json, os
    f = tmp_path / "credentials.json"
    f.write_text(json.dumps({"UKCEH_username": "u", "UKCEH_password": "p", "UPLOAD_URL": "https://x/"}))
    if os.name == "posix":
        f.chmod(0o600)
    monkeypatch.setenv("CEHBIO_CREDENTIALS", str(f))
    s = Settings.load(profile="local", settings_file=tmp_path / "none.yml")
    assert upload.saved_login(s)["UKCEH_username"] == "u"
    monkeypatch.setenv("CEHBIO_CREDENTIALS", str(tmp_path / "missing.json"))
    assert upload.saved_login(s) == {}


def test_login_others_can_read_is_not_used_but_the_address_is(tmp_path, monkeypatch, capsys):
    """On Linux/macOS a login in a file other people can read is ignored; the service address is not secret."""
    import json, os
    f = tmp_path / "credentials.json"
    f.write_text(json.dumps({"UKCEH_username": "u", "UKCEH_password": "p", "UPLOAD_URL": "http://127.0.0.1:9/"}))
    monkeypatch.setenv("CEHBIO_CREDENTIALS", str(f))
    s = Settings.load(profile="local", settings_file=tmp_path / "none.yml")
    if os.name == "posix":
        f.chmod(0o644)
    else:                                    # on Windows, pretend inside upload.py only: files there look readable by others
        import types
        monkeypatch.setattr(upload, "os", types.SimpleNamespace(name="posix", environ=os.environ, path=os.path))
    saved = upload.saved_login(s)
    assert saved == {"UPLOAD_URL": "http://127.0.0.1:9/"} and "other people can read it" in capsys.readouterr().out


def test_deployment_request_is_sent(monkeypatch, tmp_path, capsys):
    from ceh_biomonitoring import sites
    from ceh_biomonitoring.cli import build_parser
    sent = {}

    class Svc:
        def deployments(self):                   # a new partner's login: no deployments of its own yet
            return []

        def countries(self):
            return ["Thailand", "United Kingdom"]

        def _post(self, path, fields):
            sent.update(path=path, **fields)
            return {"deployment_id": "dep000002", "status": "pending"}

    monkeypatch.setattr(sites, "_service", lambda s: Svc())
    args = build_parser().parse_args(["deployments", "request", "--name", "A P", "--country", "United Kingdom",
                                      "--site", "Meadow", "--lat", "51.7", "--lon", "-1.2", "--device-type", "AudioMoth",
                                      "--device-id", "AM1", "--start", "2027-05-01", "--notes", "", "--yes"])
    s = Settings.load(profile="local", settings_file=tmp_path / "none.yml")
    sites.request(args, s)
    assert sent["path"] == "request-deployment/" and sent["location_name"] == "Meadow" and sent["lat"] == "51.7"
    assert "dep000002" in capsys.readouterr().out
    bad = build_parser().parse_args(["deployments", "request", "--name", "A", "--country", "United Kingdom",
                                     "--site", "M", "--lat", "95", "--lon", "0", "--device-type", "AudioMoth",
                                     "--device-id", "X", "--start", "2027-05-01", "--notes", "", "--yes"])
    with pytest.raises(SystemExit):
        sites.request(bad, s)


def test_countries_come_from_the_service_or_else_the_logins_own_deployments(monkeypatch):
    svc = upload.UploadService("http://127.0.0.1:9/", "u", "p")

    def post(path, fields):
        if path == "countries/":
            return ["United Kingdom", "Japan"]
        return [{"country": "Thailand"}]

    monkeypatch.setattr(svc, "_post", post)
    assert svc.countries() == ["Japan", "United Kingdom"]

    def older(path, fields):
        if path == "countries/":
            raise upload.NotOffered("HTTP 404 at countries/")
        return [{"country": "Thailand"}, {"country": "Thailand"}]

    monkeypatch.setattr(svc, "_post", older)
    assert svc.countries() == ["Thailand"]


def test_a_refusal_is_said_plainly_and_not_retried(monkeypatch):
    svc = upload.UploadService("http://127.0.0.1:9/", "u", "p")
    calls = []

    class Reply:
        status_code, text = 403, ""

        def json(self):
            return {"detail": "Your login can't upload to dep000001."}

    monkeypatch.setattr(svc.http, "post", lambda *a, **k: calls.append(1) or Reply())
    with pytest.raises(upload.Refused, match="can't upload to dep000001"):
        svc.upload_link({}, "IMG_1.jpg", "image/jpeg")
    assert len(calls) == 1


def test_whole_card_checked_once_and_links_come_in_batches(setup, monkeypatch, capsys):
    s, args, tmp = setup
    FakeService.fail_once = set()
    FakeService.stored = {"IMG_0001.jpg"}                       # already there (same size), but not in this computer's log
    monkeypatch.setattr(upload, "BATCH_FILES", 1)
    upload.run(args, s)
    out = capsys.readouterr().out
    assert "1 of these files are already there: skipped." in out
    assert [c[3] for c in FakeService.calls] == ["IMG_0002.JPG", "IMG_0003.jpeg"]
    assert FakeService.requests == [("list", 1), ("links", 1), ("links", 1)]     # one listing, one link batch per group
    assert FakeService.stored == {"IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg"} and "Everything is uploaded." in out
    FakeService.requests = []
    args.skip_remote_check = True                               # the log alone still stops repeats
    upload.run(args, s)
    assert FakeService.requests == [] and "Nothing left to upload." in capsys.readouterr().out


def test_an_older_service_still_works_one_link_per_file(setup):
    s, args, _ = setup
    FakeService.batch = False
    upload.run(args, s)
    assert FakeService.stored == {"IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg"}
    assert [r for r in FakeService.requests if r[0] != "list"] == [("link", 1)] * 4      # 0002 failed once: asked again


def test_a_service_without_batch_links_is_asked_only_once(monkeypatch):
    svc = upload.UploadService("http://127.0.0.1:9/", "u", "p")
    calls = []

    class Reply:
        status_code, text = 404, "Not Found"

    monkeypatch.setattr(svc.http, "post", lambda *a, **k: calls.append(1) or Reply())
    assert svc.upload_links({}, ["a.wav"], "audio/wav") is None and not svc.batch_links
    assert svc.upload_links({}, ["b.wav"], "audio/wav") is None and len(calls) == 1, "not retried, not asked again"


def test_batches_and_progress_line(tmp_path):
    files = []
    for i, size in enumerate([10, 10, 10, 50]):
        f = tmp_path / f"{i}.wav"
        f.write_bytes(b"x" * size)
        files.append(f)
    assert [len(b) for b in upload.batches(files, max_files=2, max_bytes=1000)] == [2, 2]
    assert [len(b) for b in upload.batches(files, max_files=10, max_bytes=40)] == [3, 1]
    line = upload.progress_line(1234, 100000, 2_400_000_000, 400_000_000_000, 28.0, {"uploaded": 1230, "failed": 4})
    assert line.startswith("  1,234 of 100,000 files, 2.4 of 400.0 GB (86 MB/s, about ") and line.endswith("left): 1,230 uploaded, 4 to try again")
    assert upload.progress_line(5, 5, 10**9, 10**9, 4000, {"uploaded": 5}) == "  5 of 5 files, 1.0 of 1.0 GB in 1 h 7 min: 5 uploaded"
