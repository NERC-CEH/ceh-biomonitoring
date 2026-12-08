"""Run on only some of a deployment's files: --from / --to (dates, from the file names) and --only (names).

Dates are read from each file's name, as the run itself does (the device's pattern, or --timestamp-pattern).
For photos and bats a file belongs to its NIGHT: anything before noon counts as the night before, so
`--from 2027-06-01` starts with the evening of 1 June and `--to 2027-06-30` ends on the morning of 1 July.
For birds it is the calendar day the recording started.

  --from 2027            the same as 2027-01-01           --to 2027      the same as 2027-12-31
  --from 2027-06         the same as 2027-06-01           --to 2027-06   the same as 2027-06-30
  --only TEXT            only files whose path contains TEXT (any case); with * or ?, a pattern for the
                         file name, e.g. --only "2027*"; give it more than once for any of several
"""
from __future__ import annotations

import calendar
import fnmatch
from datetime import date, datetime, time, timedelta
from pathlib import Path

BY_NIGHT = ("images", "bats")        # pipelines whose files belong to a night (noon to noon)


def parse_day(text: str | None, end: bool = False) -> date | None:
    """'2027', '2027-06' or '2027-06-15' -> a date (the first day, or with end=True the last)."""
    if text in (None, ""):
        return None
    t = str(text).strip()
    try:
        parts = [int(x) for x in t.replace("/", "-").split("-")]
        if len(parts) == 1:
            return date(parts[0], 12, 31) if end else date(parts[0], 1, 1)
        if len(parts) == 2:
            y, m = parts
            return date(y, m, calendar.monthrange(y, m)[1]) if end else date(y, m, 1)
        if len(parts) == 3:
            return date(*parts)
    except ValueError:
        pass
    raise SystemExit(f"Can't read the date '{t}': write it as YYYY-MM-DD (e.g. 2027-06-15), YYYY-MM or YYYY.")


def file_day(key: str, pipeline: str, device: dict | None = None, pattern: str | None = None) -> date | None:
    """The day (or for photos and bats, the night) a file belongs to, from its name. None if it has no date."""
    if pipeline == "images":
        from .pipelines.images import image_datetime
        dt = image_datetime(key, device, pattern)
    else:
        from . import devices
        s = devices.parse_filename(key, device, pattern)["file_datetime"]
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S") if s else None
    if dt is None:
        return None
    if pipeline in BY_NIGHT and dt.time() < time(12, 0):
        dt -= timedelta(days=1)
    return dt.date()


def name_matches(key: str, only: list[str]) -> bool:
    for o in only:
        if any(c in o for c in "*?["):
            if fnmatch.fnmatch(Path(key).name.lower(), o.lower()):
                return True
        elif o.lower() in key.replace("\\", "/").lower():
            return True
    return False


class Selection:
    """What --from / --to / --only ask for, and the words for it."""

    def __init__(self, date_from=None, date_to=None, only=None):
        self.text_from, self.text_to = (date_from or None), (date_to or None)
        self.start, self.end = parse_day(date_from), parse_day(date_to, end=True)
        self.only = [o for o in (only or []) if o]
        if self.start and self.end and self.start > self.end:
            raise SystemExit(f"--from {date_from} is after --to {date_to}.")

    @classmethod
    def from_args(cls, args) -> "Selection":
        return cls(getattr(args, "date_from", None), getattr(args, "date_to", None), getattr(args, "only", None))

    @classmethod
    def from_record(cls, rec: dict | None) -> "Selection":
        rec = rec or {}
        return cls(rec.get("from"), rec.get("to"), rec.get("only"))

    def __bool__(self) -> bool:
        return bool(self.start or self.end or self.only)

    def record(self) -> dict:
        return {"from": self.text_from, "to": self.text_to, "only": self.only}

    def same_as(self, other: "Selection") -> bool:
        return (self.start, self.end, sorted(self.only)) == (other.start, other.end, sorted(other.only))

    def describe(self, pipeline: str = "") -> str:
        what = "nights" if pipeline in BY_NIGHT else "days"
        bits = []
        if self.start and self.end:
            bits.append(f"{what} {self.start} to {self.end}")
        elif self.start:
            bits.append(f"{what} from {self.start}")
        elif self.end:
            bits.append(f"{what} up to {self.end}")
        if self.only:
            bits.append("names with " + " or ".join(f"'{o}'" for o in self.only))
        return ", ".join(bits)

    def apply(self, keys: list[str], pipeline: str, device=None, pattern=None) -> tuple[list[str], dict]:
        """The keys it keeps, and counts: kept, outside the dates, no date in the name, other names;
        first and last day of all files that had a date (to say what there is when nothing is kept)."""
        n = {"listed": len(keys), "kept": 0, "outside_dates": 0, "no_date": 0, "other_names": 0,
             "first_day": None, "last_day": None}
        kept = []
        for k in keys:
            if self.only and not name_matches(k, self.only):
                n["other_names"] += 1
                continue
            if self.start or self.end:
                d = file_day(k, pipeline, device, pattern)
                if d is None:
                    n["no_date"] += 1
                    continue
                n["first_day"] = d if n["first_day"] is None else min(n["first_day"], d)
                n["last_day"] = d if n["last_day"] is None else max(n["last_day"], d)
                if (self.start and d < self.start) or (self.end and d > self.end):
                    n["outside_dates"] += 1
                    continue
            kept.append(k)
        n["kept"] = len(kept)
        return kept, n


def report(sel: Selection, n: dict, pipeline: str) -> str:
    line = f"Only {sel.describe(pipeline)}: {n['kept']:,} of {n['listed']:,} files."
    left = []
    if n["outside_dates"]:
        left.append(f"{n['outside_dates']:,} outside those dates")
    if n["other_names"]:
        left.append(f"{n['other_names']:,} with other names")
    if n["no_date"]:
        left.append(f"{n['no_date']:,} with no date in the name (see --timestamp-pattern)")
    return line + (f" Left out: {'; '.join(left)}." if left else "")


def nothing_kept(sel: Selection, n: dict, pipeline: str) -> str:
    msg = f"No files match {sel.describe(pipeline)} (of {n['listed']:,} listed)."
    if n["first_day"]:
        msg += f" The files with a date run from {n['first_day']} to {n['last_day']}."
    elif n["no_date"]:
        msg += " None of them has a date the toolkit can read in its name: give the pattern with --timestamp-pattern."
    return msg
