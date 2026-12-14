"""Upload recordings or images to UKCEH through the UKCEH upload service.

Partners never need object-store keys: they sign in to the upload service, which hands out a
one-off upload link per file. Ported from the AMI interactive_upload.py (March 2026) with the same
service calls; improvements: hidden password, .JPG/.WAV found too, one log folder, unattended mode.

    cehbio upload                    asks everything step by step
    cehbio upload --folder E:/DCIM --country Thailand --deployment "Site A - cam01" \
                  --data-type snapshot_images --name "Jo Bloggs" --yes

Resuming: every file is logged as it goes. Run the same command again and files already
uploaded are skipped.

Speed: what's already stored is checked once for the whole deployment (1,000 names per request), and
upload links come in batches of up to 500 files, so a card with 100,000 small files needs a few
hundred requests to the service, not 200,000. Older services without batch links still work, one
link per file.
"""
from __future__ import annotations

import csv
import getpass
import json
import sys
import mimetypes
import os
import random
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_URL = "https://connect-apps.ceh.ac.uk/ceh-biomonitoring-upload/"   # the UKCEH upload service
MIN_BYTES = 10 * 1024                       # skip tiny/empty files
SKIP_PARTS = ("$RECYCLE.BIN", ".Trashes", ".Trash-0", "System Volume Information")
IMAGE_TYPES = ("snapshot_images",)
EXTENSIONS = {"snapshot_images": (".jpg", ".jpeg")}
DEFAULT_AUDIO = (".wav",)
SALTMARSH = "united kingdom (saltmarsh soundscapes)"
AUDIBLE_MAX_RATE = 96_000                   # Hz: recordings at this sample rate or lower are audible, higher ultrasound
RATE_TYPES = ("audible_recordings", "ultrasound_recordings")
BATCH_FILES = 500                           # upload links asked for at once ...
BATCH_BYTES = 5 * 1024 ** 3                 # ... and at most this much data, so the links don't expire first
PROGRESS_SECONDS = 30                       # how often to say how it's going
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Refused(RuntimeError):
    """The upload service said no (e.g. a deployment this login can't use): trying again won't help."""


class NotOffered(RuntimeError):
    """The upload service doesn't have this request (an older version): trying again won't help."""


def _retry(fn, attempts=5, base=2.0):
    for i in range(attempts):
        try:
            return fn()
        except (Refused, PermissionError, NotOffered):
            raise
        except Exception:  # noqa: BLE001
            if i == attempts - 1:
                raise
            time.sleep(min(60, base * 2 ** i))


class UploadService:
    def __init__(self, url: str, username: str, password: str):
        import requests
        from requests.adapters import HTTPAdapter
        self.url, self.http = url.rstrip("/") + "/", requests.Session()
        pool = HTTPAdapter(pool_connections=4, pool_maxsize=64)   # enough connections for --parallel uploads
        self.http.mount("https://", pool)
        self.http.mount("http://", pool)
        self.auth = {"username": username, "password": password}
        self._deps = None                  # the deployments, once fetched by login()
        self.batch_links = True            # False once we know the service can only give one link per request

    def _post(self, path: str, fields: dict):
        r = self.http.post(self.url + path, data={**fields, **self.auth}, timeout=300)
        if r.status_code == 401:
            raise PermissionError("The upload service did not accept your username or password.")
        if r.status_code in (403, 422):
            try:
                why = r.json().get("detail") or r.text
            except ValueError:
                why = r.text
            raise Refused(str(why)[:500])
        if r.status_code in (404, 405):
            raise NotOffered(f"HTTP {r.status_code} at {path}")
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} at {path}: {r.text[:500]}")
        try:
            return r.json()
        except ValueError:
            return r.text

    def deployments(self) -> list[dict]:
        if self._deps is not None:
            return list(self._deps)
        return self._post("get-deployments/", {})

    def countries(self) -> list[str]:
        """Countries a deployment can be asked for. Older services don't offer this: then the countries of
        this login's own deployments (which is empty for someone asking for their first one)."""
        try:
            return sorted(self._post("countries/", {}))
        except NotOffered:
            return sorted({d["country"] for d in self.deployments() if d.get("country")})

    def exists(self, base: dict, filename: str) -> bool:
        d = _retry(lambda: self._post("check-file-exist/", {**base, "filename": filename}))
        if isinstance(d, dict):
            if "exists" in d:
                return bool(d["exists"])
            if isinstance(d.get("result"), dict) and "exists" in d["result"]:
                return bool(d["result"]["exists"])
            if isinstance(d.get(filename), (bool, int)):
                return bool(d[filename])
        raise RuntimeError(f"Unexpected reply from check-file-exist: {str(d)[:300]}")

    def list_files(self, base: dict, name_prefix: str = "", progress=None) -> list[dict]:
        """Files already stored for one of your deployments: [{filename, size, stored}], page by page."""
        out, token = [], ""
        while True:
            page = {**base, "name_prefix": name_prefix, "continuation_token": token}
            d = _retry(lambda: self._post("list-files/", page))
            out += d.get("files", [])
            token = d.get("next", "")
            if progress and token:
                progress(len(out))
            if not token:
                return out

    def stored_files(self, base: dict, progress=None) -> dict[str, int]:
        """Everything already stored for this deployment and data type: {file name: size in bytes}."""
        return {f["filename"]: int(f.get("size") or 0) for f in self.list_files(base, progress=progress)}

    def upload_links(self, base: dict, filenames: list[str], file_type: str) -> dict[str, str] | None:
        """Upload links for many files in one request, or None if this service can't do that (older version)."""
        if not self.batch_links:
            return None
        fields = {**base, "filenames": json.dumps(filenames), "file_type": file_type}
        try:
            d = _retry(lambda: self._post("generate-presigned-urls/", fields))
        except NotOffered:
            self.batch_links = False
            return None
        urls = d.get("urls") if isinstance(d, dict) else None
        if not isinstance(urls, dict):
            raise RuntimeError(f"Unexpected reply from generate-presigned-urls: {str(d)[:300]}")
        return urls

    def download_links(self, base: dict, filenames: list[str]) -> dict[str, str] | None:
        """Download links for many files of one of your deployments in one request, or None if this service
        can't do that (an older version: then ask for one link per file)."""
        try:
            d = _retry(lambda: self._post("download-links/", {**base, "filenames": json.dumps(filenames)}))
        except NotOffered:
            return None
        urls = d.get("urls") if isinstance(d, dict) else None
        if not isinstance(urls, dict):
            raise RuntimeError(f"Unexpected reply from download-links: {str(d)[:300]}")
        return urls

    def download_link(self, base: dict, filename: str) -> str:
        return _retry(lambda: self._post("download-link/", {**base, "filename": filename}))["url"]

    def upload_link(self, base: dict, filename: str, file_type: str) -> str:
        d = _retry(lambda: self._post("generate-presigned-url/", {**base, "filename": filename, "file_type": file_type}))
        if isinstance(d, str):
            return d.strip().strip('"')
        if isinstance(d, dict):
            for v in (d.get("url"), d.get(filename), (d.get("result") or {}).get("url") if isinstance(d.get("result"), dict) else None):
                if isinstance(v, str):
                    return v
        raise RuntimeError(f"Unexpected reply from generate-presigned-url: {str(d)[:300]}")

    def put(self, link: str, path: Path, file_type: str) -> None:
        if not link.lower().startswith(("http://", "https://")):
            raise RuntimeError("The upload service returned an invalid upload link.")

        def go():
            with open(path, "rb") as f:
                r = self.http.put(link, data=f, headers={"Content-Type": file_type}, timeout=3600)
            if r.status_code >= 400:
                raise RuntimeError(f"upload failed HTTP {r.status_code}: {r.text[:300]}")
        _retry(go)


# ---------------------------------------------------------------- files and the log
def find_files(folder: Path, data_type: str) -> list[Path]:
    exts = EXTENSIONS.get(data_type, DEFAULT_AUDIO)
    out = []
    for p in folder.rglob("*"):
        try:
            if (p.is_file() and p.suffix.lower() in exts and not any(s in str(p) for s in SKIP_PARTS)
                    and p.stat().st_size >= MIN_BYTES):
                out.append(p)
        except OSError:
            continue
    return sorted(out)


def wav_rate(path: Path) -> int | None:
    """A WAV file's sample rate (Hz) from its header, or None if it can't be read."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] not in (b"RIFF", b"RF64", b"BW64") or head[8:12] != b"WAVE":
                return None
            for _ in range(64):                          # the chunks before the format, e.g. ds64 or LIST
                chunk = f.read(8)
                if len(chunk) < 8 or chunk[:4] == b"data":
                    return None
                size = int.from_bytes(chunk[4:8], "little")
                if chunk[:4] == b"fmt ":
                    fmt = f.read(8)
                    return int.from_bytes(fmt[4:8], "little") if len(fmt) == 8 else None
                f.seek(size + (size & 1), 1)
    except OSError:
        return None
    return None


def rate_type(rate: int | None) -> str | None:
    if not rate:
        return None
    return "audible_recordings" if rate <= AUDIBLE_MAX_RATE else "ultrasound_recordings"


def _khz(rates) -> str:
    return ", ".join(f"{r / 1000:g} kHz" for r in sorted(set(rates)))


def sort_by_rate(files: list[Path], data_type: str) -> tuple[list[Path], str]:
    """Keep the recordings whose sample rate fits data_type; say what was left out and why."""
    if data_type not in RATE_TYPES or not files:
        return files, ""
    print(f"\nChecking the {len(files):,} recordings' sample rates ...", flush=True)
    with ThreadPoolExecutor(16) as ex:
        rates = list(ex.map(wav_rate, files))
    kept, other, unknown = [], [], 0
    for f, r in zip(files, rates):
        t = rate_type(r)
        if t is None:
            unknown += 1
            kept.append(f)
        elif t == data_type:
            kept.append(f)
        else:
            other.append((f, r))
    lines = []
    if other:
        kind = "ultrasound (bat)" if data_type == "audible_recordings" else "audible"
        right = "ultrasound_recordings" if data_type == "audible_recordings" else "audible_recordings"
        lines.append(f"  Left out {_files(len(other))} that {'looks' if len(other) == 1 else 'look'} like {kind} recordings (sample rate "
                     f"{_khz(r for _, r in other)}), e.g. {other[0][0]}.\n"
                     f"  Upload those as {right}. Recordings up to {AUDIBLE_MAX_RATE // 1000} kHz count as audible, "
                     f"higher ones as ultrasound.")
    if kept and other:
        rates_kept = [r for r in rates if r and rate_type(r) == data_type]
        if rates_kept:
            lines.append(f"  Kept {_files(len(kept) - unknown)} at {_khz(rates_kept)}.")
    if unknown:
        lines.append(f"  {_files(unknown)} had no sample rate the tool could read: kept, in case.")
    if not kept:
        raise SystemExit("\n".join(lines) + f"\nNone of the recordings in this folder look like {data_type}. "
                         f"Choose the other type, or a folder with just this kind of recording. "
                         f"(If you're sure, --any-sample-rate uploads them all.)")
    return kept, "\n".join(lines)


def log_path(log_dir: Path, bucket: str, dep: str, data_type: str) -> Path:
    safe = lambda s: s.replace("/", "_").replace(" ", "_")
    return log_dir / f"upload_status_{safe(bucket)}_{safe(dep)}_{safe(data_type)}.csv"


def log(path: Path, local: Path, stage: str, status: str, detail: str = "") -> None:
    log_many(path, [local], stage, status, detail)


def log_many(path: Path, locals_: list[Path], stage: str, status: str, detail: str = "") -> None:
    if not locals_:
        return
    with _lock:
        new = not path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["timestamp_utc", "local_path", "filename", "stage", "status", "detail"])
            now = _now()
            w.writerows([now, str(p), p.name, stage, status, detail[:1000]] for p in locals_)


def already_uploaded(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return {r["filename"] for r in csv.DictReader(f) if r.get("status") == "OK" and (
                r.get("stage") == "UPLOAD" or (r.get("stage") == "CHECK_REMOTE" and r.get("detail") == "exists=True"))}
    except Exception:  # noqa: BLE001 - a damaged log just disables resuming
        return set()


def file_type(path: Path) -> str:
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def upload_one(svc: UploadService, base: dict, path: Path, logp: Path, link: str | None = None) -> str:
    """Send one file. The link comes from a batch; it's asked for here only from an older service."""
    if link is None:
        try:
            link = svc.upload_link(base, path.name, file_type(path))   # the link itself is never logged
        except Exception as e:  # noqa: BLE001
            log(logp, path, "PRESIGN", "FAIL", str(e))
            return "failed"
    try:
        svc.put(link, path, file_type(path))
        log(logp, path, "UPLOAD", "OK")
        return "uploaded"
    except Exception as e:  # noqa: BLE001
        log(logp, path, "UPLOAD", "FAIL", str(e))
        return "failed"


# ---------------------------------------------------------------- the conversation
def clean_path(text: str) -> Path:
    """A folder typed or dragged in: drop surrounding spaces and quotation marks."""
    return Path(text.strip().strip("\"'").strip())


def _ask(prompt: str, default: str | None = None) -> str:
    v = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    return v or (default or "")


def _choose(prompt: str, options: list[str], given: str | None = None) -> str:
    if given:
        hit = [o for o in options if o.lower() == given.lower()] or [o for o in options if given.lower() in o.lower()]
        if len(hit) == 1:
            return hit[0]
        raise SystemExit(f"'{given}' doesn't match one of: {', '.join(options)}")
    print(prompt)
    for i, o in enumerate(options, 1):
        print(f"  {i}. {o}")
    while True:
        c = input("Choose a number: ").strip()
        if c.isdigit() and 1 <= int(c) <= len(options):
            return options[int(c) - 1]
        print("Please type one of the numbers above.")


def saved_login(settings) -> dict:
    """The upload login from the credentials file, if there is one (UKCEH_username / UKCEH_password,
    the same names the older pipelines use). Never required: partners are simply asked."""
    import json
    from .objectstore import credentials_path
    path = credentials_path(settings)
    try:
        saved = json.loads(path.read_text(encoding="utf-8-sig"))
        if os.name == "posix" and path.stat().st_mode & 0o044 and (saved.get("UKCEH_username") or saved.get("UKCEH_password")):
            # a login others can read isn't used; the rest (e.g. UPLOAD_URL) isn't secret and still is
            print(f"Not using the login in {path}: other people can read it (fix with chmod 600 {path}).")
            saved = {k: v for k, v in saved.items() if k not in ("UKCEH_username", "UKCEH_password")}
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


REFUSED_HELP = ("Logins from before December 2026, including the old shared login, no longer work: each person "
                "has their own. Check the username and password in the two emails from UKCEH (they're sent "
                "separately), or ask UKCEH for a login.")


def login(settings, check: bool = True) -> UploadService:
    """The upload service, logged in: with the login saved on this computer (environment variables, then
    the credentials file) or, if there isn't one, the one you type. With check, the login is tried at once;
    a saved login that's refused says where it came from and lets you type your own instead."""
    from .objectstore import credentials_path
    saved = saved_login(settings)
    url = saved.get("UPLOAD_URL") or settings.get("upload.url") or DEFAULT_URL
    env_user, env_pw = os.environ.get("CEHBIO_UPLOAD_USER"), os.environ.get("CEHBIO_UPLOAD_PASSWORD")
    user, pw = env_user or saved.get("UKCEH_username"), env_pw or saved.get("UKCEH_password")
    where = ("the CEHBIO_UPLOAD_USER and CEHBIO_UPLOAD_PASSWORD environment variables" if env_user or env_pw
             else f"your credentials file ({credentials_path(settings)}: UKCEH_username, UKCEH_password)"
             if user or pw else None)

    def typed():
        return _ask("Upload service username"), getpass.getpass("Upload service password (hidden): ")
    if not user or not pw:
        u, p = typed() if not user else (user, getpass.getpass("Upload service password (hidden): "))
        user, pw = u, p
    svc = UploadService(url, user, pw)
    if not check:
        return svc
    print("Fetching the list of deployments...")
    try:
        svc._deps = svc.deployments()
        return svc
    except PermissionError:
        pass
    if where:
        print(f"\nThe upload service didn't accept the login saved in {where}.\n{REFUSED_HELP}")
        if sys.stdin.isatty() and _ask("Type your own login now instead? (y/n)", "y").lower().startswith("y"):
            svc = UploadService(url, *typed())
            try:
                svc._deps = svc.deployments()
                print(f"That worked. To stop being asked, replace the old login in {where}, or delete it.")
                return svc
            except PermissionError:
                pass
        raise SystemExit("\nThe upload service didn't accept that username or password. " + REFUSED_HELP)
    raise SystemExit("\nThe upload service didn't accept that username or password. " + REFUSED_HELP)


def run(args, settings) -> None:
    svc = login(settings)
    deps = [d for d in svc.deployments() if d.get("status") == "active"]
    if not deps:
        print("Your login has no active deployments yet. Each login only sees the deployments UKCEH has given it.\n"
              "  - If you're expecting one, ask UKCEH to add it to your login.\n"
              "  - To ask for a new one: cehbio deployments request\n"
              "  - You can still try a test upload: choose Test.")

    name = args.name or _ask("Your full name")
    countries = sorted({d["country"] for d in deps}) + ["Test"]
    country = _choose("\nCountry:", countries, args.country)
    if country == "Test":
        bucket, dep_id = "test-upload", "dep_test"
    else:
        here = [d for d in deps if d["country"] == country]
        labels = [f"{d['location_name']} - {d['camera_id']}" for d in here]
        label = _choose("\nDeployment:", labels, args.deployment)
        d = here[labels.index(label)]
        bucket, dep_id = d["country_code"].lower(), d["deployment_id"]
    types = (["terrestrial_recordings", "aquatic_recordings"] if country.lower() == SALTMARSH
             else ["snapshot_images", "audible_recordings", "ultrasound_recordings"])
    data_type = _choose("\nWhat are you uploading?", types, args.data_type)

    folder = clean_path(args.folder or _ask("\nFolder with the files (e.g. the SD card)"))
    while not folder.is_dir():
        if args.folder:
            raise SystemExit(f"Folder not found: {folder}")
        folder = clean_path(_ask("That folder doesn't exist. Folder path"))
    files = find_files(folder, data_type)
    if not files:
        raise SystemExit(f"No {data_type} files found in {folder}")
    if not getattr(args, "any_sample_rate", False):
        files, note = sort_by_rate(files, data_type)
        if note:
            print(note, flush=True)

    logp = log_path(Path(args.log_dir or settings.path("outputs_root") / "upload_logs"), bucket, dep_id, data_type)
    done = already_uploaded(logp)
    if done:
        before = len(files)
        files = [f for f in files if f.name not in done]
        print(f"\nResuming: {before - len(files)} files already uploaded earlier, {len(files)} still to do.")
    base = {"name": name, "country": bucket, "deployment": dep_id, "data_type": data_type}
    if files and not args.skip_remote_check and bucket != "test-upload":
        files = skip_stored(svc, base, files, logp)
    if args.test or (not args.yes and _ask("\nTry 10 random files first as a test? (yes/no)", "no").lower().startswith("y")):
        files = random.sample(files, k=min(10, len(files)))
        print(f"Test run with {len(files)} files.")

    print(f"\n  Name:        {name}\n  Destination: {bucket} / {dep_id} / {data_type}\n"
          f"  Files:       {len(files)} from {folder}\n  Log:         {logp}")
    if not files:
        print("Nothing left to upload.")
        return
    if not args.yes and not _ask("\nStart uploading? (yes/no)", "no").lower().startswith("y"):
        print("Cancelled.")
        return

    counts, failed = upload_all(svc, base, files, logp, args.parallel)
    if failed:
        # a slow or patchy connection: one more go at the files that failed, one at a time
        n = len(failed)
        print(f"\n{_files(n)} didn't go through (usually a dropped connection). Trying "
              f"{'it' if n == 1 else 'them'} again, one at a time ...", flush=True)
        again, failed = upload_all(svc, base, failed, logp, 1)
        counts["uploaded"] = counts.get("uploaded", 0) + again.get("uploaded", 0)
        counts["already there"] = counts.get("already there", 0) + again.get("already there", 0)
        counts["failed"] = len(failed)
    counts = {k: v for k, v in counts.items() if v}
    print("\nFinished: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())) + f"\nLog: {logp}")
    if failed:
        why = failure_reason(logp, {f.name for f in failed})
        print(f"{_files(len(failed))} still didn't go through" + (f" ({why})" if why else "") + ". Nothing is lost: "
              "run the same command again later, and only those files are tried. If they keep failing, a slower "
              "but steadier upload often helps: add  --parallel 2")
    else:
        print("Everything is uploaded.")


def _files(n: int) -> str:
    return f"{n} file" if n == 1 else f"{n} files"


def skip_stored(svc, base, files: list[Path], logp: Path) -> list[Path]:
    """Drop files already on the UKCEH store (same name and size), checked once for the whole deployment."""
    print("\nChecking what's already on the UKCEH store for this deployment ...", flush=True)
    seen = [0]

    def said(n):
        if n - seen[0] >= 20000:
            seen[0] = n
            print(f"  {n:,} stored files listed so far ...", flush=True)
    try:
        stored = svc.stored_files(base, progress=said)
    except Exception as e:  # noqa: BLE001 - not fatal: the upload log still stops repeats from this computer
        print(f"  Couldn't check ({str(e)[:200]}). Carrying on: files in this computer's upload log are still skipped.")
        return files
    there = [f for f in files if f.name in stored and stored[f.name] == _size(f)]
    if there:
        log_many(logp, there, "CHECK_REMOTE", "OK", "exists=True")
        print(f"  {len(there):,} of these files are already there: skipped.")
    else:
        print("  None of these files are there yet.")
    keep = set(there)
    return [f for f in files if f not in keep]


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def batches(files: list[Path], max_files: int | None = None, max_bytes: int | None = None) -> list[list[Path]]:
    """Groups of files to ask for upload links for at once."""
    max_files, max_bytes = max_files or BATCH_FILES, max_bytes or BATCH_BYTES
    out, cur, size = [], [], 0
    for f in files:
        n = _size(f)
        if cur and (len(cur) >= max_files or size + n > max_bytes):
            out.append(cur)
            cur, size = [], 0
        cur.append(f)
        size += n
    if cur:
        out.append(cur)
    return out


def _duration(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


def progress_line(i: int, n: int, done_bytes: int, total_bytes: int, seconds: float, counts: dict) -> str:
    """'  1,234 of 100,000 files, 2.4 of 400.0 GB (85 MB/s, about 1 h 18 min left): 1,230 uploaded, 4 to try again'"""
    gb = lambda b: f"{b / 1e9:.1f}"
    head = f"  {i:,} of {n:,} files, {gb(done_bytes)} of {gb(total_bytes)} GB"
    if i < n and seconds > 5 and done_bytes:
        rate = done_bytes / seconds
        head += f" ({rate / 1e6:.0f} MB/s, about {_duration((total_bytes - done_bytes) / rate)} left)"
    elif i == n and seconds > 60:
        head += f" in {_duration(seconds)}"
    parts = [f"{counts.get('uploaded', 0):,} uploaded"]
    if counts.get("failed"):
        parts.append(f"{counts['failed']:,} to try again")
    return head + ": " + ", ".join(parts)


def upload_all(svc, base, files, logp, parallel):
    """Upload files, saying how it's going. Links are asked for a batch at a time, one batch ahead, so the
    uploads never wait for them. Returns (counts, the files that failed)."""
    counts: dict[str, int] = {}
    failed: list[Path] = []
    total = sum(_size(f) for f in files)
    done = {"n": 0, "bytes": 0}
    t0 = last = time.monotonic()

    def finished(path, result):
        nonlocal last
        counts[result] = counts.get(result, 0) + 1
        done["n"] += 1
        done["bytes"] += _size(path)
        if result == "failed":
            failed.append(path)
        now = time.monotonic()
        if now - last >= PROGRESS_SECONDS or done["n"] == len(files):
            last = now
            print(progress_line(done["n"], len(files), done["bytes"], total, now - t0, counts), flush=True)

    def links_for(group):
        """{file: link or None}; a file with no link at all is logged and counted as failed here."""
        links: dict[Path, str | None] = {}
        by_type: dict[str, list[Path]] = {}
        for f in group:
            by_type.setdefault(file_type(f), []).append(f)
        for ftype, paths in by_type.items():
            try:
                got = svc.upload_links(base, [p.name for p in paths], ftype)
            except Exception as e:  # noqa: BLE001
                log_many(logp, paths, "PRESIGN", "FAIL", str(e))
                for p in paths:
                    finished(p, "failed")
                continue
            for p in paths:
                links[p] = None if got is None else got.get(p.name)
        return links

    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        waiting: deque = deque()

        def collect(futs):
            for fut in as_completed(futs):
                finished(futs[fut], fut.result())
        for group in batches(files):
            links = links_for(group)
            waiting.append({pool.submit(upload_one, svc, base, f, logp, link): f for f in group if f in links
                            for link in [links[f]]})
            if len(waiting) > 1:           # keep one batch queued behind the one being sent
                collect(waiting.popleft())
        while waiting:
            collect(waiting.popleft())
    return counts, failed


def failure_reason(logp: Path, names: set[str]) -> str:
    """The commonest reason in the log for these files' last failure, in plain words."""
    try:
        with open(logp, newline="", encoding="utf-8") as f:
            last = {r["filename"]: r.get("detail", "") for r in csv.DictReader(f)
                    if r.get("filename") in names and r.get("status") == "FAIL"}
    except Exception:  # noqa: BLE001
        return ""
    text = " ".join(last.values()).lower()
    if any(w in text for w in ("timed out", "timeout", "connection", "reset", "max retries", "temporarily")):
        return "the connection dropped or was too slow"
    if "403" in text or "refused" in text or "not allowed" in text:
        return "the upload service refused them: see the log"
    return ""
