"""Change the species list after a run, without running the models again.

Each run keeps the species model's own top guesses for every insect (keep_guesses, default 50), before any
list was applied, in working/<deployment>_species_guesses.parquet. `cehbio apply-list` applies a list (or
none) to those guesses and rewrites the species columns of the results: regional_species_rank_1..n, the
track species, rank_1_unlikely_this_month and species_sure. For hierarchical runs it also works out
report_name / report_level / report_score again (and the track versions).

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


def _parts(ddir: Path, part: str) -> list[Path]:
    ddir = Path(ddir)
    return sorted(ddir.glob(f"working/chunks/*_keep/{part}")) or sorted(ddir.glob(f"chunks/*_keep/{part}"))


def join_parts(ddir: Path, deployment: str, part: str, unique: bool = True) -> Path | None:
    """Join one kept table of every part (e.g. species_scores.parquet) into working/<deployment>_<part>."""
    parts = _parts(ddir, part)
    if not parts:
        return None
    import pyarrow as pa
    import pyarrow.parquet as pq
    out = guesses_file(ddir, deployment).with_name(f"{deployment}_{part}")
    tmp = out.with_name(out.name + ".part")
    writer, schema = None, None
    try:
        for p in parts:                               # a part holds whole photos, so duplicates are within it
            g = pd.read_parquet(p)
            if unique and "rank" in g:
                g = g.drop_duplicates(KEY + ["rank"])
            t = pa.Table.from_pandas(g, preserve_index=False)
            if writer is None:
                schema = t.schema
                writer = pq.ParquetWriter(tmp, schema)
            writer.write_table(t.select(schema.names).cast(schema) if t.schema != schema else t)
            del g, t
    except (pa.ArrowInvalid, pa.ArrowTypeError, KeyError):
        # parts that don't line up (e.g. a column empty in one part): join them the simple way
        if writer is not None:
            writer.close()
            writer = None
        g = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
        if unique and "rank" in g:
            g = g.drop_duplicates(KEY + ["rank"])
        g.to_parquet(tmp, index=False)
    finally:
        if writer is not None:
            writer.close()
    tmp.replace(out)
    return out


def join_guesses(ddir: Path, deployment: str) -> Path | None:
    """Join the parts' kept guesses into one file in working/ (after combining)."""
    return join_parts(ddir, deployment, "species_guesses.parquet")


def join_fingerprints(ddir: Path, deployment: str) -> Path | None:
    """Join the parts' fingerprints (hierarchical runs) into working/<deployment>_fingerprints.npz."""
    import numpy as np
    from .species import read_fingerprints, write_fingerprints
    parts = _parts(ddir, "fingerprints.npz")
    if not parts:
        return None
    sizes, dim = [], 0
    for p in parts:                                   # sizes first, without loading the fingerprints
        with np.load(p, allow_pickle=False) as z:
            n, dim = z["fingerprints"].shape if z["fingerprints"].ndim == 2 else (0, dim)
            sizes.append(n)
    arr = np.empty((sum(sizes), dim), dtype=np.float16)
    paths_, crops_, model, i = [], [], "", 0
    for p, n in zip(parts, sizes):
        k, a, model = read_fingerprints(p, dtype=None)
        arr[i:i + n] = a
        i += n
        paths_.append(k["image_path"].to_numpy(dtype=str))      # text, not objects: np.load refuses objects
        crops_.append(k["crop_status"].to_numpy(dtype=str))
        del a
    out = guesses_file(ddir, deployment).with_name(f"{deployment}_fingerprints.npz")
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, fingerprints=arr, image_path=np.concatenate(paths_) if paths_ else np.array([]),
                        crop_status=np.concatenate(crops_) if crops_ else np.array([]), model=np.array(model))
    return out


def rerank(guesses: pd.DataFrame, months: pd.Series, top_n: int, species_list: str | None, action: str,
           weights, with_unlikely: bool) -> pd.DataFrame:
    """Wide species columns (KEY + regional_species_rank_i_name/_confidence) from the kept guesses."""
    g = rerank_long(guesses, months, top_n, species_list, action, weights, with_unlikely)
    names = g.pivot(index=KEY, columns="r", values="species")
    scores = g.pivot(index=KEY, columns="r", values="score")
    out = pd.DataFrame(index=names.index)
    for i in range(1, top_n + 1):
        out[f"regional_species_rank_{i}_name"] = names[i] if i in names else None
    for i in range(1, top_n + 1):
        out[f"regional_species_rank_{i}_confidence"] = scores[i].round(6) if i in scores else None
    return out.reset_index()


def rerank_long(guesses: pd.DataFrame, months: pd.Series, top_n: int, species_list: str | None, action: str,
                weights, with_unlikely: bool) -> pd.DataFrame:
    """The top_n guesses per crop after the list, long (KEY, species, score, r = 1 for the top)."""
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
    return g[g["r"] <= top_n]


def _swap(df: pd.DataFrame, new: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """df with cols taken from new (by KEY), keeping df's column order."""
    order = list(df.columns)
    out = df.drop(columns=[c for c in cols if c in df]).merge(new[KEY + cols], on=KEY, how="left")
    return out[[c for c in order if c in out] + [c for c in out if c not in order]]


def apply(ddir: Path, deployment: str, species_list: str | None, action: str = "remove",
          weights=(1.0, 0.5, 0.1), with_unlikely: bool = True, sure_score=None, report=None) -> dict:
    """Apply a species list (or none) to a finished run's kept guesses and rewrite its results.
    report: (tree, report_score) for hierarchical runs, to work out the report columns again."""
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
    reports = None
    if report is not None and "report_name" in ready:
        from . import species as SP
        H = report if isinstance(report, SP.Hierarchy) else None
        tree, cut = (H.tree, H.cut) if H else report
        after = rerank_long(guesses, months, 50, species_list, action, weights, with_unlikely)
        after = after[KEY + ["r", "species", "score"]].rename(columns={"r": "rank"})
        base = guesses_file(ddir, deployment)
        after.to_parquet(base.with_name(f"{deployment}_species_scores.parquet"), index=False)
        bank_f = base.with_name(f"{deployment}_bank_votes.parquet")
        if H is not None and H.pack is not None and bank_f.exists():
            bank = pd.read_parquet(bank_f)
            votes = {k: dict(zip(g["label"], g["share"])) for k, g in bank[bank["label"] != ""].groupby(KEY)}
            flags = bank.drop_duplicates(KEY).set_index(KEY)["possible_new_species"].to_dict()
            rows, used = [], []
            for k, g in after.groupby(KEY, sort=False):
                *rep, u = H.crop(dict(zip(g["species"], g["score"])), votes.get(k, {}),
                                 bool(flags.get(k, False)))
                rows.append((*k, *rep))
                used.extend((*k, sp, v) for sp, v in u.items())
            reports = pd.DataFrame(rows, columns=KEY + SP.REPORT_COLUMNS)
            used = pd.DataFrame(used, columns=KEY + ["species", "score"])
        else:
            reports = SP.crop_reports(after, tree, cut, H.rules if H else None)
            used = after[KEY + ["species", "score"]]
        used.to_parquet(base.with_name(f"{deployment}_report_votes.parquet"), index=False)
        ready = _swap(ready, reports, SP.REPORT_COLUMNS)
        ready, tracks = SP.add_track_reports(ready, tracks, used, tree, cut, H.rules if H else None)

    ready.to_parquet(ready_f, index=False)
    if tracks_f.exists():
        tracks.to_parquet(tracks_f, index=False)
    for f in (ddir / f"{deployment}_detections.parquet",):
        if f.exists():
            d = _swap(pd.read_parquet(f), new, cols)
            if reports is not None:
                from .species import REPORT_COLUMNS
                d = _swap(d, reports, REPORT_COLUMNS)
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
