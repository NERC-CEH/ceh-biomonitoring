"""Species lists: which species a pipeline may report.

A list is a CSV with a 'species' column of scientific names. It can also have a 'month' column (1-12):
then each recording or photo uses the species listed for ITS month, read from the date in its file
name, so a list can follow the seasons. Rows without a month apply all year. Files whose date can't
be read use every species in the list.

A 'likelihood' column can mark a species as 'unlikely' in a month (e.g. a Swallow in February: few or no
records then, but an early bird is still a real detection). Unlikely species are still reported, with
unlikely_this_month = True so they can be checked; species_list_unlikely=remove drops them instead.

    --set species_list=<file>       works with BirdNET, Perch, bats and images
    --set species_list_unlikely=flag|remove     (default flag)

For sound (BirdNET, Perch, bats), species NOT on the list are flagged by default, not removed:

    --set species_list_action=flag      (default) reported with in_species_list = False; left out of
                                        reports and site lists unless an expert confirms them
    --set species_list_action=remove    only species on the list are reported

For moth photos a list is applied by removing or reweighting (images only):

    --set species_list_action=remove    (default) only species on the list can be guessed
    --set species_list_action=reweight  every species can still be guessed, but the model's scores are
                                        multiplied by a weight and rescaled to add up to 1:
    --set species_list_weights=1,0.5,0.1   expected that month, on the list but not expected that month
                                           (or marked unlikely), not on the list at all

Reweighting lets a rare visitor that isn't on the list (a migrant, say) still come top when the model is
very sure of it, while species that are expected nearby win the close calls.

cehbio species-list makes a first list from GBIF records (docs/species-lists.md); UKCEH builds monthly
lists in-house. Any list in this format works.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path


def norm(name: str) -> str:
    """Compare names on genus + species only, ignoring case and authors."""
    return " ".join(str(name).replace("_", " ").split()[:2]).lower()


class SpeciesList:
    def __init__(self, path: str | Path):
        import pandas as pd
        df = pd.read_csv(path)
        col = next((c for c in df.columns if c.lower() in ("species", "scientific_name", "scientific name")), None)
        if col is None:
            raise SystemExit(f"{path} needs a 'species' column of scientific names")
        df = df[df[col].notna() & (df[col].astype(str).str.strip() != "")]
        if df.empty:
            raise SystemExit(f"{path} has no species in it")
        self.path = str(path)
        self.all_year: set[str] = set()
        self.by_month: dict[int, set[str]] = {}
        self.unlikely_by_month: dict[int, set[str]] = {}
        months = df["month"] if "month" in df.columns else [None] * len(df)
        likely = (df["likelihood"].astype(str).str.strip().str.lower() if "likelihood" in df.columns
                  else ["expected"] * len(df))
        for name, m, lk in zip(df[col], months, likely):
            if m is None or str(m).strip() in ("", "nan", "all"):
                self.all_year.add(norm(name))
            else:
                self.by_month.setdefault(int(float(m)), set()).add(norm(name))
                if lk == "unlikely":
                    self.unlikely_by_month.setdefault(int(float(m)), set()).add(norm(name))
        self.everything = set(self.all_year).union(*self.by_month.values()) if self.by_month else set(self.all_year)

    @property
    def monthly(self) -> bool:
        return bool(self.by_month)

    def allowed(self, month: int | None = None, unlikely: bool = True) -> set[str]:
        """The species allowed in a month (or all of them if the month isn't known). unlikely=False leaves
        out the species marked unlikely that month."""
        if month is None or not self.by_month:
            return self.everything
        out = self.all_year | self.by_month.get(int(month), set())
        return out if unlikely else out - self.unlikely(month)

    def unlikely(self, month: int | None) -> set[str]:
        """Species marked unlikely in a month (none if the month isn't known)."""
        if month is None:
            return set()
        return self.unlikely_by_month.get(int(month), set()) - self.all_year

    def describe(self) -> str:
        if self.monthly:
            sizes = [len(self.allowed(m, unlikely=False)) for m in range(1, 13)]
            extra = (f", plus {len(set().union(*self.unlikely_by_month.values()))} species marked unlikely in some "
                     f"months" if self.unlikely_by_month else "")
            return f"monthly list, {min(sizes)}-{max(sizes)} species expected a month ({len(self.everything)} in all{extra})"
        return f"{len(self.everything)} species, all year"


def keep_unlikely(params: dict) -> bool:
    """species_list_unlikely: flag (default: report them, flagged) or remove."""
    v = str(params.get("species_list_unlikely") or "flag").lower()
    if v not in ("flag", "remove"):
        raise SystemExit("species_list_unlikely must be 'flag' or 'remove'")
    return v == "flag"


def flag_unlikely(det, slist: "SpeciesList", chunk: dict | None = None, species_col: str = "species_name",
                  out_col: str = "unlikely_this_month"):
    """Add a True/False column: is this species marked unlikely in the recording's month?"""
    if det is None or len(det) == 0:
        if det is not None:
            det[out_col] = []
        return det
    month = {k: file_month(k, chunk) for k in det["source_key"].dropna().unique()}
    det[out_col] = [norm(sp) in slist.unlikely(month.get(k)) if isinstance(sp, str) else False
                    for sp, k in zip(det[species_col], det["source_key"])]
    return det


ACTIONS = ("remove", "reweight")


def bird_list_action(params: dict) -> str:
    """Birds (BirdNET, Perch) and bats: species_list_action flag (default) or remove.

    flag: species that aren't on the list are still reported, with in_species_list = False. They're never
    counted as found at a site (reports, site lists) unless an expert confirms them: a real rare visitor can
    still come to light, and the mistakes are easy to leave out. remove: only species on the list are reported.
    Moth-style reweighting isn't offered for sound: bird and bat scores are per species and don't add up to 1."""
    v = str(params.get("species_list_action") or "flag").strip().lower()
    if v == "reweight":
        raise SystemExit("species_list_action=reweight is for moth photos only: bird and bat scores don't add up "
                         "to 1, so they can't be reweighted. Use flag (default) or remove.")
    if v not in ("flag", "remove"):
        raise SystemExit(f"species_list_action must be flag or remove for sound (got '{v}')")
    return v


def list_action(params: dict) -> str:
    v = str(params.get("species_list_action") or "remove").strip().lower()
    if v not in ACTIONS:
        raise SystemExit(f"species_list_action must be one of: {', '.join(ACTIONS)} (got '{v}')")
    return v


def list_weights(params: dict) -> tuple[float, float, float]:
    """species_list_weights: expected that month, on the list but not expected that month, not on the list."""
    raw = params.get("species_list_weights") or "1,0.5,0.1"
    parts = raw if isinstance(raw, (list, tuple)) else str(raw).replace(";", ",").split(",")
    try:
        w = tuple(float(x) for x in parts)
    except ValueError:
        w = ()
    if len(w) != 3 or min(w) < 0 or max(w) <= 0:
        raise SystemExit("species_list_weights needs three numbers, e.g. 1,0.5,0.1: expected that month, "
                         "on the list but not expected that month, not on the list")
    return w


def list_weight_of(slist: "SpeciesList", month: int | None, with_unlikely: bool, weights) -> dict[str, float]:
    """{normalised name: weight} for the species on the list in a month; anything else gets weights[2]."""
    expected = slist.allowed(month, unlikely=False)
    out = {n: weights[1] for n in slist.everything}
    if not with_unlikely:
        out.update({n: weights[2] for n in slist.unlikely(month)})
    out.update({n: weights[0] for n in expected})
    return out


def list_vector(normed, slist: "SpeciesList", month: int | None, action: str, with_unlikely: bool, weights):
    """One number per name (normed = normalised names): its weight (reweight) or 1/0 for on the list or not
    (remove). Work it out once per month and reuse it."""
    import numpy as np
    if action == "reweight":
        wt = list_weight_of(slist, month, with_unlikely, weights)
        return np.array([wt.get(x, weights[2]) for x in normed], dtype=float)
    allowed = slist.allowed(month, with_unlikely)
    return np.array([1.0 if x in allowed else 0.0 for x in normed])


def rank_by_vector(names, scores, vec, action: str, n: int) -> list[tuple[str, float]]:
    """The top n (name, score). vec from list_vector, or None for no list. remove: only listed species,
    with the model's own scores. reweight: every species, scores times their weight, rescaled to add up
    to 1 over the names given."""
    import numpy as np
    scores = np.asarray(scores, dtype=float)
    if vec is None:
        order = np.argsort(-scores, kind="stable")[:n]
        return [(names[i], float(scores[i])) for i in order]
    if action == "reweight":
        s = scores * vec
        total = s.sum()
        s = s / total if total > 0 else s
        order = np.argsort(-s, kind="stable")[:n]
        return [(names[i], float(s[i])) for i in order]
    idx = np.flatnonzero(vec > 0)
    order = idx[np.argsort(-scores[idx], kind="stable")][:n]
    return [(names[i], float(scores[i])) for i in order]


def rank_with_list(names, scores, normed, slist: "SpeciesList | None", month: int | None, action: str,
                   with_unlikely: bool, weights, n: int) -> list[tuple[str, float]]:
    """rank_by_vector for one set of names (see list_vector)."""
    vec = None if slist is None else list_vector(normed, slist, month, action, with_unlikely, weights)
    return rank_by_vector(names, scores, vec, action, n)


def read(path: str | Path) -> set[str]:
    """Every species in a list (all months together)."""
    return SpeciesList(path).everything




def file_date(key: str, chunk: dict | None = None) -> datetime | None:
    """A recording's or photo's date: from its recorder's file-name pattern if known, else the first
    YYYYMMDD (or YYYY-MM-DD) in its name."""
    chunk = chunk or {}
    if chunk.get("device") or chunk.get("timestamp_pattern"):
        from . import devices
        dev = devices.get(chunk["device"]) if chunk.get("device") else None
        dt = devices.parse_filename(str(key), dev, chunk.get("timestamp_pattern"))["file_datetime"]
        if dt:
            return datetime.strptime(dt, "%Y-%m-%d %H:%M:%S")
    from . import times                         # the date (and time, if there is one) in any known layout
    dt = times.from_name(str(key))
    if dt:
        return dt
    d = times.date_from_name(str(key))
    return datetime(d.year, d.month, d.day) if d else None


def file_month(key: str, chunk: dict | None = None) -> int | None:
    d = file_date(key, chunk)
    return d.month if d else None


def birdnet_week(d: datetime | None) -> int:
    """BirdNET's week (1-48: four per month), or -1 for all year."""
    if d is None:
        return -1
    return min(48, (d.month - 1) * 4 + min(4, (d.day - 1) // 7 + 1))
