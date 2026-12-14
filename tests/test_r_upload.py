"""Uploading from R (r/R/upload.R) against a stand-in upload service on this computer (never the real one):
the right files go to the right deployment, failures are retried, nothing is sent twice, the log never
holds the password or an upload link, and an upload started in R can be finished by the Python tool.

Needs R with the cehbio package installed; skipped otherwise.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from test_r_matches_python import RSCRIPT, _r_has_cehbio

pytestmark = pytest.mark.skipif(not _r_has_cehbio(), reason="needs R with the cehbio package")

DEPLOYMENTS = [{"country": "Thailand", "country_code": "THA", "location_name": "Doi Suthep", "camera_id": "cam01",
                "deployment_id": "dep000078", "status": "active"}]


class Fake(BaseHTTPRequestHandler):
    stored: dict = {}
    fail_once: set = set()
    seen_fields: list = []
    batch = True                  # False: an older service without batch upload links (404)
    countries = True              # False: an older service without the countries list (404)
    put_delay = 0.0               # seconds each upload takes
    lock = threading.Lock()
    now = most = 0                # uploads going at once, now and at most

    def log_message(self, *a):
        pass

    def _reply(self, code, body):
        b = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        f = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode(), keep_blank_values=True).items()}
        if f.get("username") != "partner" or f.get("password") != "hunter2":
            return self._reply(401, {"detail": "no"})
        Fake.seen_fields.append(f)
        if self.path.endswith("get-deployments/"):
            return self._reply(200, DEPLOYMENTS)
        if self.path.endswith("countries/") and Fake.countries:
            return self._reply(200, ["Japan", "Thailand"])
        if self.path.endswith("check-file-exist/"):
            return self._reply(200, {"exists": f["filename"] in Fake.stored})
        if self.path.endswith("request-deployment/"):
            return self._reply(200, {"deployment_id": "dep000999", "status": "pending"})
        if self.path.endswith("generate-presigned-urls/") and Fake.batch:
            port = self.server.server_address[1]
            return self._reply(200, {"urls": {n: f"http://127.0.0.1:{port}/put/{n}?X-Amz-Signature=SECRET"
                                              for n in json.loads(f["filenames"])}})
        if self.path.endswith("generate-presigned-url/"):
            port = self.server.server_address[1]
            return self._reply(200, {"url": f"http://127.0.0.1:{port}/put/{f['filename']}?X-Amz-Signature=SECRET"})
        if self.path.endswith("list-files/"):                 # 2 per page, to test paging
            names = sorted(n for n in Fake.stored if n.startswith(f.get("name_prefix", "")))
            start = int(f.get("continuation_token") or 0)
            more = start + 2 < len(names)
            return self._reply(200, {"files": [{"filename": n, "size": Fake.stored[n][0], "stored": "2026-05-12T01:00:00"}
                                               for n in names[start:start + 2]], "next": str(start + 2) if more else ""})
        if self.path.endswith("download-link/"):
            port = self.server.server_address[1]
            return self._reply(200, {"url": f"http://127.0.0.1:{port}/get/{f['filename']}?X-Amz-Signature=SECRET"})
        self._reply(404, {})

    def do_GET(self):
        name = urllib.parse.unquote(self.path.split("/get/")[1].split("?")[0])
        data = b"x" * Fake.stored[name][0]
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self):
        with Fake.lock:
            Fake.now += 1
            Fake.most = max(Fake.most, Fake.now)
        try:
            if Fake.put_delay:
                import time
                time.sleep(Fake.put_delay)
            self._put()
        finally:
            with Fake.lock:
                Fake.now -= 1

    def _put(self):
        n = int(self.headers.get("Content-Length", 0))
        data = self.rfile.read(n)
        name = urllib.parse.unquote(self.path.split("/put/")[1].split("?")[0])
        if name in Fake.fail_once:
            Fake.fail_once.discard(name)
            return self._reply(500, {"detail": "hiccup"})
        Fake.stored[name] = (len(data), self.headers.get("Content-Type"))
        self._reply(200, {})


@pytest.fixture
def service(tmp_path, monkeypatch):
    Fake.stored, Fake.fail_once, Fake.seen_fields, Fake.batch = {}, {"IMG_0002.JPG"}, [], True
    Fake.put_delay, Fake.now, Fake.most = 0.0, 0, 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    creds = tmp_path / "credentials.json"
    creds.write_text(json.dumps({"UPLOAD_URL": f"http://127.0.0.1:{srv.server_address[1]}/"}))
    creds.chmod(0o600)                       # as a real credentials file should be (Linux/macOS check this)
    monkeypatch.setenv("CEHBIO_CREDENTIALS", str(creds))
    monkeypatch.setenv("CEHBIO_UPLOAD_USER", "partner")
    monkeypatch.setenv("CEHBIO_UPLOAD_PASSWORD", "hunter2")
    card = tmp_path / "SD"
    (card / "DCIM").mkdir(parents=True)
    for n in ("IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg", "IMG_0004.jpg"):
        (card / "DCIM" / n).write_bytes(b"x" * 20_000)
    (card / "DCIM" / "tiny.jpg").write_bytes(b"x")
    (card / "$RECYCLE.BIN").mkdir()
    (card / "$RECYCLE.BIN" / "old.jpg").write_bytes(b"x" * 20_000)
    yield card, tmp_path / "logs"
    srv.shutdown()


def _r_upload(card, logs):
    code = (f'cehbio::cehbio_upload(folder = "{card.as_posix()}", country = "thailand", deployment = "Doi Suthep", '
            f'data_type = "snapshot_images", name = "Jo Bloggs", test = FALSE, yes = TRUE, parallel = 2, '
            f'log_dir = "{logs.as_posix()}")')
    return subprocess.run([RSCRIPT, "-e", code], capture_output=True, text=True)


def test_upload_from_r_then_finish_in_python(service, tmp_path):
    card, logs = service
    r = _r_upload(card, logs)
    assert r.returncode == 0, r.stderr[-2000:]
    # 0002 fails once and is retried within the run; tiny files and the recycle bin are skipped
    assert set(Fake.stored) == {"IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg", "IMG_0004.jpg"}
    assert all(size == 20_000 and t == "image/jpeg" for size, t in Fake.stored.values())
    assert {(f.get("country"), f.get("deployment"), f.get("data_type")) for f in Fake.seen_fields if "filenames" in f} \
        == {("tha", "dep000078", "snapshot_images")}
    assert not [f for f in Fake.seen_fields if "filename" in f], "links come in batches, not one request per file"
    logtext = next(logs.glob("*.csv")).read_text()
    assert "hunter2" not in logtext and "SECRET" not in logtext
    # the Python tool reads R's log and has nothing left to do
    from ceh_biomonitoring import upload
    from ceh_biomonitoring.settings import Settings
    Fake.seen_fields = []
    s = Settings.load(profile="local", overrides={"outputs_root": str(tmp_path / "out")}, settings_file=tmp_path / "x.yml")
    args = argparse.Namespace(folder=str(card), country="thailand", deployment="Doi Suthep", data_type="snapshot_images",
                              name="Jo Bloggs", test=False, yes=True, skip_remote_check=False, parallel=2,
                              log_dir=str(logs))
    upload.run(args, s)
    assert not [f for f in Fake.seen_fields if "filename" in f or "filenames" in f], "nothing uploaded twice"


def test_r_resumes_and_skips_whats_there(service):
    card, logs = service
    Fake.fail_once = set()
    assert _r_upload(card, logs).returncode == 0
    (card / "DCIM" / "IMG_0005.jpg").write_bytes(b"y" * 30_000)
    Fake.seen_fields = []
    r = _r_upload(card, logs)
    assert r.returncode == 0 and "Resuming: 4 files already uploaded" in r.stderr, r.stderr[-1500:]
    assert [n for f in Fake.seen_fields if "filenames" in f for n in json.loads(f["filenames"])] == ["IMG_0005.jpg"]


def test_r_skips_whats_already_stored_and_says_why_files_failed(service):
    card, logs = service
    Fake.fail_once = set()
    Fake.stored = {"IMG_0001.jpg": (20_000, "image/jpeg"), "IMG_0003.jpeg": (999, "image/jpeg")}   # 0003: wrong size
    r = _r_upload(card, logs)
    assert r.returncode == 0 and "1 of these files are already there: skipped." in r.stderr, r.stderr[-1500:]
    sent = [n for f in Fake.seen_fields if "filenames" in f for n in json.loads(f["filenames"])]
    assert sorted(sent) == ["IMG_0002.JPG", "IMG_0003.jpeg", "IMG_0004.jpg"] and Fake.stored["IMG_0003.jpeg"][0] == 20_000
    assert "3 of 3 files, 0.0 of 0.0 GB: 3 uploaded" in r.stderr, r.stderr[-1500:]


def test_r_works_with_an_older_service_one_link_per_file(service):
    card, logs = service
    Fake.batch = False
    r = _r_upload(card, logs)
    assert r.returncode == 0 and "Everything is uploaded." in r.stderr, r.stderr[-1500:]
    assert set(Fake.stored) == {"IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg", "IMG_0004.jpg"}
    assert len([f for f in Fake.seen_fields if "filename" in f and "file_type" in f]) == 4     # one link per file


def test_r_says_when_the_connection_was_the_problem(tmp_path):
    import subprocess as sp
    log = tmp_path / "log.csv"
    log.write_text('timestamp_utc,local_path,filename,stage,status,detail\n'
                   'x,a,a.wav,UPLOAD,FAIL,"Timeout was reached: Operation timed out"\n')
    code = f'cat(cehbio:::.failure_reason("{log.as_posix()}", "a.wav"))'
    r = sp.run([RSCRIPT, "-e", code], capture_output=True, text=True)
    assert r.stdout == "the connection dropped or was too slow", r.stderr


def test_wrong_password_is_said_plainly(service, monkeypatch):
    card, logs = service
    monkeypatch.setenv("CEHBIO_UPLOAD_PASSWORD", "wrong")
    r = _r_upload(card, logs)
    assert r.returncode != 0 and "did not accept your username or password" in r.stderr


def test_list_and_request_deployments_from_r(service):
    code = ('t <- cehbio::cehbio_deployments(); stopifnot(nrow(t) == 1, t$id == "dep000078"); '
            'id <- cehbio::cehbio_request_deployment(name = "Jo Bloggs", country = "Thai", site = "New site", lat = 13.1, '
            'lon = 98.9, device_type = "AMI trap", device_id = "cam09", start = "2027-05-01", yes = TRUE); '
            'stopifnot(id == "dep000999")')
    r = subprocess.run([RSCRIPT, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    sent = [f for f in Fake.seen_fields if "location_name" in f][0]
    assert sent["country"] == "Thailand" and sent["lat"] == "13.1" and sent["camera_id"] == "cam09"
    assert set(sent) == {"country", "location_name", "lat", "lon", "camera_id", "requested_by", "device_type",
                         "start_date", "end_date", "notes", "username", "password"}
    assert "Sent. Your deployment ID is dep000999" in r.stderr


def test_first_deployment_can_be_in_a_country_this_login_has_none_in_from_r(service):
    # the login only sees its own deployments (none in Japan); the country list comes from the service
    code = ('id <- cehbio::cehbio_request_deployment(name = "Jo Bloggs", country = "Japan", site = "Tama", lat = 35.6, '
            'lon = 139.4, device_type = "AMI trap", device_id = "cam10", start = "2027-05-01", yes = TRUE); '
            'stopifnot(id == "dep000999")')
    r = subprocess.run([RSCRIPT, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    assert [f for f in Fake.seen_fields if "location_name" in f][-1]["country"] == "Japan"
    Fake.countries = False                       # an older service: falls back to the login's own deployments
    try:
        code = code.replace('"Japan"', '"Thai"')
        r = subprocess.run([RSCRIPT, "-e", code], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
    finally:
        Fake.countries = True


def test_list_and_download_stored_files_from_r_and_python(service, tmp_path):
    card, logs = service
    Fake.fail_once = set()
    assert _r_upload(card, logs).returncode == 0                       # 4 files now stored
    out, dest = tmp_path / "files.csv", tmp_path / "dl"
    code = (f't <- cehbio::cehbio_uploaded_files("Doi Suthep", out = "{out.as_posix()}"); stopifnot(nrow(t) == 4, all(t$size == 20000)); '
            f'p <- cehbio::cehbio_download_files("dep000078", filenames = c("IMG_0001.jpg", "IMG_0003.jpeg"), dest = "{dest.as_posix()}"); '
            'stopifnot(length(p) == 2)')
    r = subprocess.run([RSCRIPT, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    assert out.read_text().count("IMG_") == 4 and (dest / "IMG_0001.jpg").stat().st_size == 20_000
    # Python: the same list
    from ceh_biomonitoring import uploaded
    from ceh_biomonitoring.settings import Settings
    s = Settings.load(profile="local", settings_file=tmp_path / "x.yml")
    svc = uploaded.service(s)
    dep = uploaded.find_deployment(svc.deployments(), "doi")
    names = [f["filename"] for f in uploaded.list_files(svc, dep, "snapshot_images", quiet=True)]
    assert names == sorted(["IMG_0001.jpg", "IMG_0002.JPG", "IMG_0003.jpeg", "IMG_0004.jpg"])
    assert [f["filename"] for f in uploaded.list_files(svc, dep, "snapshot_images", "IMG_0004", quiet=True)] == ["IMG_0004.jpg"]



def test_r_sends_only_parallel_files_at_once_and_leaves_none_open(service):
    """Grace's 0.5.1 upload: R tried to open every file in a batch at once and hit R's 128-file limit."""
    card, logs = service
    Fake.fail_once, Fake.put_delay = set(), 0.02
    for i in range(200):
        (card / "DCIM" / f"BULK_{i:03d}.jpg").write_bytes(b"z" * 12_000)
    code = (f'cehbio::cehbio_upload(folder = "{card.as_posix()}", country = "thailand", deployment = "Doi Suthep", '
            f'data_type = "snapshot_images", name = "Jo Bloggs", test = FALSE, yes = TRUE, parallel = 3, '
            f'log_dir = "{logs.as_posix()}"); cat("open:", nrow(showConnections()))')
    r = subprocess.run([RSCRIPT, "-e", code], capture_output=True, text=True)
    assert r.returncode == 0 and "Everything is uploaded." in r.stderr, r.stderr[-1500:]
    assert len(Fake.stored) == 204 and r.stdout.strip() == "open: 0"
    assert Fake.most <= 3, f"{Fake.most} uploads at once"
