"""Running a pipeline on files already uploaded to UKCEH: `cehbio run <pipeline> --deployment dep000123 --from-ukceh`.

It uses your own upload login (the same one `cehbio upload` uses), so you need no object-store key and only
ever see your own deployments. The files are listed through the upload service; then each part of the run
fetches just its own batch of files into the temporary folder, runs on them and deletes them again. So you
don't need room for the whole deployment, and nothing on the UKCEH store is ever changed or deleted: links
from the service can only read.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator

from . import upload

PARALLEL = 8            # files fetched at once
LINKS_PER_REQUEST = 500

_svc: upload.UploadService | None = None


def service(settings, check: bool = True) -> upload.UploadService:
    """Logged in once per run (a run on this computer would otherwise ask for the password for every part)."""
    global _svc
    if _svc is None:
        _svc = upload.login(settings, check=check)
    return _svc


def has_saved_login(settings) -> bool:
    import os
    saved = upload.saved_login(settings)
    return bool((os.environ.get("CEHBIO_UPLOAD_USER") or saved.get("UKCEH_username"))
                and (os.environ.get("CEHBIO_UPLOAD_PASSWORD") or saved.get("UKCEH_password")))


def folder_name(dep: dict) -> str:
    """The results folder for a deployment's country, e.g. Costa Rica -> costa-rica."""
    name = dep.get("country") or dep.get("country_code") or "ukceh"
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-") or "ukceh"


def place(settings, args) -> dict:
    """Find the deployment among this login's own; sets args.deployment to its ID."""
    from .uploaded import find_deployment
    if getattr(args, "folder", None) or getattr(args, "bucket", None):
        raise SystemExit("--from-ukceh fetches the files from UKCEH: leave out --folder and --bucket.")
    if settings.get("slurm.enabled") and not getattr(args, "here", False) and not has_saved_login(settings):
        raise SystemExit("On a cluster, each job needs your upload login without asking: put UKCEH_username and "
                         "UKCEH_password in your credentials file (or set CEHBIO_UPLOAD_USER and "
                         "CEHBIO_UPLOAD_PASSWORD), or add --here to run on this machine.")
    svc = service(settings)
    dep = find_deployment(svc.deployments(), args.deployment)
    args.deployment = dep["deployment_id"]
    name = args.country or folder_name(dep)
    print(f"From UKCEH: {dep['deployment_id']} ({dep.get('location_name', '')}, {dep.get('country', '')})", flush=True)
    return {"country_name": dep.get("country") or name, "country_folder": name, "bucket_code": "ukceh",
            "ukceh_country": str(dep.get("country_code") or "").lower()}


def base(c: dict, deployment: str, data_type: str) -> dict:
    return {"country": c["ukceh_country"], "deployment": deployment, "data_type": data_type}


def list_keys(settings, b: dict, exts, max_files=None) -> list[str]:
    """The deployment's files, as keys like dep000123/snapshot_images/<name> (the same as from the object store)."""
    svc = service(settings)
    exts = {e.lower() for e in exts}
    print(f"Listing {b['deployment']}/{b['data_type']} on the UKCEH store ...", flush=True)
    files = svc.list_files(b, progress=lambda n: print(f"  {n} files found", flush=True))
    names = sorted(f["filename"] for f in files if Path(f["filename"]).suffix.lower() in exts)
    keys = [f"{b['deployment']}/{b['data_type']}/{n}" for n in names]
    return keys[:max_files] if max_files else keys


def _links(svc: upload.UploadService, b: dict, names: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for i in range(0, len(names), LINKS_PER_REQUEST):
        part = names[i:i + LINKS_PER_REQUEST]
        got = svc.download_links(b, part)
        if got is None:                                   # an older service: one link per file
            got = {n: svc.download_link(b, n) for n in part}
        out.update(got)
    return out


def _fetch(link: str, dest: Path, attempts: int = 3) -> None:
    import time

    import requests
    for i in range(attempts):
        try:
            with requests.get(link, stream=True, timeout=600) as r:
                r.raise_for_status()
                tmp = dest.with_name(dest.name + ".part")
                with open(tmp, "wb") as f:
                    for block in r.iter_content(1 << 20):
                        f.write(block)
                tmp.replace(dest)
                return
        except Exception:  # noqa: BLE001 - tried again, then recorded for the file
            if i == attempts - 1:
                raise
            time.sleep(2 * (i + 1))


def download(settings, chunk: dict, dest: Path) -> Iterator[tuple[str, Path | None, str | None]]:
    """Yield (key, local path or None, error or None) for each file of the part, like objectstore.download."""
    dest.mkdir(parents=True, exist_ok=True)
    b = chunk["ukceh"]
    svc = service(settings, check=False)
    names = {k: Path(k).name for k in chunk["keys"]}
    try:
        links = _links(svc, b, sorted(set(names.values())))
    except Exception as e:  # noqa: BLE001 - every file of the part is recorded as failed
        for k in chunk["keys"]:
            yield k, None, f"download link: {type(e).__name__}: {e}"
        return

    def one(k):
        local = dest / names[k]
        try:
            if names[k] not in links:
                return k, None, "no download link"
            _fetch(links[names[k]], local)
            return k, local, None
        except Exception as e:  # noqa: BLE001
            return k, None, f"{type(e).__name__}: {e}"
    with ThreadPoolExecutor(PARALLEL) as pool:
        yield from pool.map(one, chunk["keys"])
