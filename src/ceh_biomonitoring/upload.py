"""Upload recordings or images to UKCEH through the UKCEH upload service.

Partners never need object-store keys: they sign in to the upload service, which hands out a
one-off upload link per file. Ported from the AMI interactive_upload.py (March 2026) with the same
service calls; improvements: hidden password, .JPG/.WAV found too, one log folder, unattended mode.

    cehbio upload                    asks everything step by step
    cehbio upload --folder E:/DCIM --country Thailand --deployment "Site A - cam01" \
                  --data-type snapshot_images --name "Jo Bloggs" --yes

Resuming: every file is logged as it goes. Run the same command again and files already
uploaded are skipped.
"""
from __future__ import annotations

import csv
import getpass
import sys
import mimetypes
import os
import random
import threading
import time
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
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Refused(RuntimeError):
    """The upload service said no (e.g. a deployment this login can't use): trying again won't help."""


def _retry(fn, attempts=5, base=2.0):
    for i in range(attempts):
        try:
            return fn()
        except (Refused, PermissionError):
            raise
        except Exception:  # noqa: BLE001
            if i == attempts - 1:
                raise
            time.sleep(min(60, base * 2 ** i))


class UploadService:
    def __init__(self, url: str, username: str, password: str):
        import requests
        self.url, self.http = url.rstrip("/") + "/", requests.Session()
        self.auth = {"username": username, "password": password}
        self._deps = None                  # the deployments, once fetched by login()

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


def log_path(log_dir: Path, bucket: str, dep: str, data_type: str) -> Path:
    safe = lambda s: s.replace("/", "_").replace(" ", "_")
    return log_dir / f"upload_status_{safe(bucket)}_{safe(dep)}_{safe(data_type)}.csv"


def log(path: Path, local: Path, stage: str, status: str, detail: str = "") -> None:
    with _lock:
        new = not path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["timestamp_utc", "local_path", "filename", "stage", "status", "detail"])
            w.writerow([_now(), str(local), local.name, stage, status, detail[:1000]])


def already_uploaded(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return {r["filename"] for r in csv.DictReader(f) if r.get("stage") == "UPLOAD" and r.get("status") == "OK"}
    except Exception:  # noqa: BLE001 - a damaged log just disables resuming
        return set()


def upload_one(svc: UploadService, base: dict, path: Path, logp: Path, check_remote: bool) -> str:
    file_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    if check_remote:
        try:
            if svc.exists(base, path.name):
                log(logp, path, "CHECK_REMOTE", "OK", "exists=True")
                return "already there"
            log(logp, path, "CHECK_REMOTE", "OK", "exists=False")
        except Exception as e:  # noqa: BLE001 - try the upload anyway
            log(logp, path, "CHECK_REMOTE", "FAIL", str(e))
    try:
        link = svc.upload_link(base, path.name, file_type)
        log(logp, path, "PRESIGN", "OK")              # the link itself is not logged
    except Exception as e:  # noqa: BLE001
        log(logp, path, "PRESIGN", "FAIL", str(e))
        return "failed"
    try:
        svc.put(link, path, file_type)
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

    logp = log_path(Path(args.log_dir or settings.path("outputs_root") / "upload_logs"), bucket, dep_id, data_type)
    done = already_uploaded(logp)
    if done:
        before = len(files)
        files = [f for f in files if f.name not in done]
        print(f"\nResuming: {before - len(files)} files already uploaded earlier, {len(files)} still to do.")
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

    base = {"name": name, "country": bucket, "deployment": dep_id, "data_type": data_type}
    counts, failed = upload_all(svc, base, files, logp, not args.skip_remote_check, args.parallel)
    if failed:
        # a slow or patchy connection: one more go at the files that failed, one at a time
        n = len(failed)
        print(f"\n{_files(n)} didn't go through (usually a dropped connection). Trying "
              f"{'it' if n == 1 else 'them'} again, one at a time ...", flush=True)
        again, failed = upload_all(svc, base, failed, logp, not args.skip_remote_check, 1, every=10)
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


def upload_all(svc, base, files, logp, check_remote, parallel, every=25):
    """Upload files, saying how it's going. Returns (counts, the files that failed)."""
    counts: dict[str, int] = {}
    failed = []
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        futs = {pool.submit(upload_one, svc, base, f, logp, check_remote): f for f in files}
        for i, fut in enumerate(as_completed(futs), 1):
            r = fut.result()
            counts[r] = counts.get(r, 0) + 1
            if r == "failed":
                failed.append(futs[fut])
            if i % every == 0 or i == len(futs):
                parts = [f"{counts.get('uploaded', 0)} uploaded"]
                if counts.get("already there"):
                    parts.append(f"{counts['already there']} already there")
                if counts.get("failed"):
                    parts.append(f"{counts['failed']} to try again")
                print(f"  {i} of {len(futs)} files: " + ", ".join(parts), flush=True)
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
