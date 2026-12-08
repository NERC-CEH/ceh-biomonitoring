"""Is there a newer version of the toolkit? A one-line notice, checked at most once a day.

The newest release is looked up on GitHub (3 seconds at most) and kept in
~/.config/ceh-biomonitoring/latest_version.json, so most commands don't go online at all.
Silent when offline, in cluster jobs, and when CEHBIO_NO_UPDATE_CHECK=1 is set.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

from . import __version__

URL = "https://api.github.com/repos/NERC-CEH/ceh-biomonitoring/releases/latest"
RELEASES = "https://github.com/NERC-CEH/ceh-biomonitoring/releases"
DAY = 24 * 3600


def _cache() -> Path:
    from .settings import CONFIG_DIR
    return Path(CONFIG_DIR) / "latest_version.json"


def as_tuple(v: str) -> tuple:
    """'v0.4.0' -> (0, 4, 0); anything after the numbers (e.g. '.dev1') is ignored."""
    out = []
    for part in str(v).lstrip("vV").split("."):
        digits = "".join(c for c in part if c.isdigit()) if part[:1].isdigit() else ""
        if not digits:
            break
        out.append(int(digits))
    return tuple(out)


def switched_off() -> bool:
    return os.environ.get("CEHBIO_NO_UPDATE_CHECK", "") not in ("", "0") or bool(os.environ.get("SLURM_JOB_ID"))


def _lookup(timeout: float = 3) -> str | None:
    req = urllib.request.Request(URL, headers={"User-Agent": "ceh-biomonitoring", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")).get("tag_name", "").lstrip("vV") or None
    except Exception:  # noqa: BLE001  (offline, blocked, rate-limited: say nothing)
        return None


def _read_cache() -> dict:
    """{'tried': when we last looked, 'checked': when we last found out, 'latest': what we found}."""
    try:
        c = json.loads(_cache().read_text(encoding="utf-8"))
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(v: str | None) -> None:
    """Note a look: v = the version found, or None if we couldn't look (keeps what we knew before)."""
    c = _read_cache()
    now = time.time()
    c["tried"] = now
    if v:
        c["latest"], c["checked"] = v, now
    try:
        f = _cache()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(c), encoding="utf-8")
    except OSError:
        pass


def latest(max_age: float = DAY) -> str | None:
    """The newest release's version, from the day-old note or GitHub. None if unknown."""
    c = _read_cache()
    last_try = c.get("tried", c.get("checked", 0))      # older notes only have 'checked'
    try:
        if time.time() - float(last_try or 0) < max_age:
            return c.get("latest") or None
    except (TypeError, ValueError):
        pass
    v = _lookup()
    _remember(v)                     # remember the try even when offline, so we don't wait every time
    return v or c.get("latest") or None


def newer(current: str = __version__) -> str | None:
    """The newer version that's out, if there is one."""
    v = latest()
    return v if v and as_tuple(v) > as_tuple(current) else None


def notice(current: str = __version__) -> str | None:
    if switched_off():
        return None
    v = newer(current)
    if not v:
        return None
    return (f"A newer version of the toolkit is out: {v} (you have {current}). To update: cehbio update "
            f"(in R: cehbio_update()). What's new: {RELEASES}")


def status_line(current: str = __version__) -> str:
    """For `cehbio check`: always looks online now (the once-a-day note is only for the other commands)."""
    if switched_off():
        return f"{current}"
    v = _lookup()
    if v:
        _remember(v)
    else:                                     # couldn't look: say what we last knew, and when
        c = _read_cache()
        last, when = c.get("latest"), c.get("checked")
        if not last:
            return f"{current} (couldn't check for a newer one: offline?)"
        day = time.strftime("%d %b %Y", time.localtime(float(when))) if when else "earlier"
        if as_tuple(last) > as_tuple(current):
            return (f"{current}  NEWER VERSION OUT: {last} (as of {day}; couldn't check online just now). "
                    f"Run `cehbio update` (in R: cehbio_update())")
        return f"{current} (couldn't check online just now; on {day} the newest was {last})"
    if as_tuple(v) > as_tuple(current):
        return f"{current}  NEWER VERSION OUT: {v}. Run `cehbio update` (in R: cehbio_update())"
    return f"{current} (the newest)"
