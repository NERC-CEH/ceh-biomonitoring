"""Change the species list after a run, without running the models again.

Each run keeps the species model's own top guesses for every insect (keep_guesses, default 50), before any
list was applied, in working/<deployment>_species_guesses.parquet. `cehbio apply-list` applies a list (or
none) to those guesses and rewrites the species columns of the results: regional_species_rank_1..n, the
track species, rank_1_unlikely_this_month and species_sure.

The scores can differ very slightly from a fresh run with the same list: reweighting rescales over the 50
kept guesses, not over every species the model knows (the rest add up to very little).
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .tracking import NO_DETECTION, add_sure, track_species

KEY = ["image_path", "crop_status"]


def guesses_file(ddir: Path, deployment: str) -> Path:
    ddir = Path(ddir)
    base = ddir / "working" if (ddir / "working").is_dir() else ddir
    return base / f"{deployment}_species_guesses.parquet"


def join_guesses(ddir: Path, deployment: str) -> Path | None:
    """Join the parts' kept guesses into one file in working/ (after combining)."""
    ddir = Path(ddir)
    parts = sorted(ddir.glob("working/chunks/*_keep/species_guesses.parquet")) or \
        sorted(ddir.glob("chunks/*_keep/species_guesses.parquet"))
    if not parts:
        return None
    g = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True).drop_duplicates(KEY + ["rank"])
    out = guesses_file(ddir, deployment)
    g.to_parquet(out, index=False)
    return out


def rerank(guesses: pd.DataFrame, months: pd.Series, top_n: int, species_list: str | None, action: str,
           weights, with_unlikely: bool) -> pd.DataFrame:
    """Wide species columns (KEY + regional_species_rank_i_name/_confidence) from the kept guesses."""
    from ...species_lists import SpeciesList, list_weight_of, norm
    g = guesses.copy()
    g["score"] = g["score"].astype(float)
    if species_list:
        slist = SpeciesList(species_list)
        if slist.monthly:
            g = g.merge(months.rename("month").reset_index(), on=KEY, how="left")
        else:
            g["month"] = None
        g["_n"] = g["species"].map(norm)
        w = []
        for m, part in g.groupby(g["month"].fillna(0).astype(int), sort=False):
            month = int(m) or None
            if action == "reweight":
                table = list_weight_of(slist, month, with_unlikely, weights)
                w.append(part["_n"].map(lambda x: table.get(x, weights[2])))
            else:
                allowed = slist.allowed(month, with_unlikely)
                w.append(part["_n"].map(lambda x: 1.0 if x in allowed else 0.0))
        g["w"] = pd.concat(w) if w else 1.0
        if action == "reweight":
            g["score"] = g["score"] * g["w"]
            total = g.groupby(KEY)["score"].transform("sum")
            g["score"] = (g["score"] / total.where(total > 0, 1.0))
        else:
            g = g[g["w"] > 0]
    g = g.sort_values(KEY + ["score"], ascending=[True, True, False], kind="mergesort")
    g["r"] = g.groupby(KEY).cumcount() + 1
    g = g[g["r"] <= top_n]
    names = g.pivot(index=KEY, columns="r", values="species")
    scores = g.pivot(index=KEY, columns="r", values="score")
    out = pd.DataFrame(index=names.index)
    for i in range(1, top_n + 1):
        out[f"regional_species_rank_{i}_name"] = names[i] if i in names else None
    for i in range(1, top_n + 1):
        out[f"regional_species_rank_{i}_confidence"] = scores[i].round(6) if i in scores else None
    return out.reset_index()


def _swap(df: pd.DataFrame, new: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """df with cols taken from new (by KEY), keeping df's column order."""
    order = list(df.columns)
    out = df.drop(columns=[c for c in cols if c in df]).merge(new[KEY + cols], on=KEY, how="left")
    return out[[c for c in order if c in out] + [c for c in out if c not in order]]


def apply(ddir: Path, deployment: str, species_list: str | None, action: str = "remove",
          weights=(1.0, 0.5, 0.1), with_unlikely: bool = True, sure_score=None) -> dict:
    """Apply a species list (or none) to a finished run's kept guesses and rewrite its results."""
    from ...species_lists import SpeciesList, norm
    ddir = Path(ddir)
    gf = guesses_file(ddir, deployment)
    if not gf.exists() and not join_guesses(ddir, deployment):
        raise SystemExit(f"No kept species guesses for {deployment} (runs before this version, or with "
                         f"keep_guesses=0, didn't keep them). Run it again with --set species_list=<file> instead.")
    ready_f = ddir / f"{deployment}_analysis_ready.parquet"
    tracks_f = ddir / f"{deployment}_tracks.parquet"
    if not ready_f.exists():
        raise SystemExit(f"{ready_f.name} isn't there: has the run finished? (`cehbio status`)")
    guesses = pd.read_parquet(gf)
    ready = pd.read_parquet(ready_f)
    top_n = len([c for c in ready if c.startswith("regional_species_rank_") and c.endswith("_name")]) or 5
    crops = ready[ready["crop_status"] != NO_DETECTION]
    months = pd.to_datetime(crops["image_datetime"], errors="coerce").dt.month
    months.index = pd.MultiIndex.from_frame(crops[KEY])
    new = rerank(guesses, months, top_n, species_list, action, weights, with_unlikely)
    cols = [c for c in new if c not in KEY]
    # crops the species model didn't look at (not moths) keep their empty species columns
    ready = _swap(ready, new, cols)
    if species_list:
        slist = SpeciesList(species_list)
        m = pd.to_datetime(ready["image_datetime"], errors="coerce").dt.month
        ready["rank_1_unlikely_this_month"] = [
            isinstance(sp, str) and norm(sp) in slist.unlikely(int(mm) if pd.notna(mm) else None)
            for sp, mm in zip(ready["regional_species_rank_1_name"], m)]
    elif "rank_1_unlikely_this_month" in ready:
        ready = ready.drop(columns="rank_1_unlikely_this_month")

    # the track species, from the new guesses
    tracks = pd.read_parquet(tracks_f) if tracks_f.exists() else pd.DataFrame(columns=["track_id"])
    det = ready[ready["crop_status"] != NO_DETECTION]
    sp = track_species(det)
    ready = ready.drop(columns=[c for c in ("track_species", "track_species_score") if c in ready])
    ready = ready.merge(sp[["track_id", "track_species", "track_species_score"]], on="track_id", how="left")
    if len(tracks):
        tracks = tracks.drop(columns=[c for c in sp.columns if c != "track_id" and c in tracks])
        first = (det.sort_values("image_datetime").drop_duplicates("track_id")
                 .set_index("track_id")["regional_species_rank_1_name"])
        tracks["regional_species_rank_1_name"] = tracks["track_id"].map(first)
        tracks = tracks.merge(sp, on="track_id", how="left")
    ready, tracks = add_sure(ready, tracks, sure_score)

    ready.to_parquet(ready_f, index=False)
    if tracks_f.exists():
        tracks.to_parquet(tracks_f, index=False)
    for f in (ddir / f"{deployment}_detections.parquet",):
        if f.exists():
            d = _swap(pd.read_parquet(f), new, cols)
            d.to_parquet(f, index=False)
            csv = f.with_suffix(".csv")
            if csv.exists():
                d.to_csv(csv, index=False)
    note = {"species_list": str(species_list) if species_list else None,
            "action": action if species_list else None,
            "weights": list(weights) if species_list and action == "reweight" else None,
            "species_list_unlikely": "flag" if with_unlikely else "remove",
            "species_sure_score": sure_score, "from": gf.name,
            "crops": int(len(new)), "tracks": int(len(sp))}
    qa_f = ddir / f"{deployment}_qa.json"
    if qa_f.exists():
        qa = json.loads(qa_f.read_text())
        qa["species_list_applied"] = note
        qa_f.write_text(json.dumps(qa, indent=1, default=str))
    return note
