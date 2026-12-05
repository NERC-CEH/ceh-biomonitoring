"""cehbio benchmark images: how well the species step names moths that experts have checked.

Takes the same labels file as `cehbio pack build` (one row per crop: label, rank, crop_path or image_path + box;
optionally genus, family, night). Runs the species model once on every crop named to species, then scores it:
  - the top guess, without a species list and with yours (if given);
  - for the hierarchical approach, how far each name went (species, genus, family, "moth") and how often the
    name given was right at that level.
Writes summary.csv (the table it prints) and crops.csv (every crop: the truth, the guesses, the report) to --out.

Only test on photos the model and any country pack have never seen: a pack made from the same photos will look
far better than it is (this is checked: almost every crop then has an identical photo in the bank).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def _month(night) -> int | None:
    try:
        return pd.Timestamp(str(night)).month
    except (ValueError, TypeError):
        return None


def run(labels_csv: Path, out: Path, params: dict, model, *, root: Path | None = None, batch_size: int = 32) -> pd.DataFrame:
    from ...species_lists import SpeciesList, keep_unlikely, list_vector, norm, rank_by_vector
    from . import packs
    from . import species as SP

    labels_csv = Path(labels_csv)
    t = packs.read_labels(labels_csv)
    t = t[t["rank"].eq("species")].reset_index(drop=True)
    if t.empty:
        raise SystemExit(f"{labels_csv}: no crops named to species (rank 'species')")
    root = Path(root) if root else labels_csv.parent
    hier = SP.approach(params) == "hierarchical"
    H = SP.Hierarchy.for_model(params, model) if hier else None
    tree = H.tree if H else getattr(model, "tree", None)
    action, weights = SP.list_settings(params)
    list_file = params.get("species_list") or (H.species_list if H else None)
    slist = SpeciesList(list_file) if list_file else None
    names = list(model.labels)
    normed = [norm(x) for x in names]
    vecs: dict = {}

    def vec(month):
        m = month if slist is not None and slist.monthly else None
        if m not in vecs:
            vecs[m] = list_vector(normed, slist, m, action, keep_unlikely(params), weights)
        return vecs[m]

    print(f"Benchmark: {len(t):,} crops named to species by experts, {t['label'].nunique()} species; "
          f"model {model.name}" + (f", {H.describe()}" if H else "") +
          (f"; species list {Path(list_file).name} ({action})" if slist is not None else "; no species list"),
          flush=True)
    rows, batch, idx, nearest_all = [], [], [], []
    crops = packs._crops(t, root)
    for i, c in enumerate(crops):
        batch.append(c)
        idx.append(i)
        if len(batch) < batch_size and i < len(t) - 1:
            continue
        probs, _, fp = model.scores(batch, fingerprints=H is not None and H.pack is not None)
        bk = H.bank(fp) if H is not None else None
        if bk is not None:
            nearest_all.extend(bk[1])
        for w, j in enumerate(idx):
            r = t.iloc[j]
            truth = norm(r["label"])
            own = rank_by_vector(names, probs[w], None, action, 50)
            row = {"crop": r.get("crop_path", r.get("image_path")), "label": r["label"], "genus": r["genus"],
                   "family": r["family"] or (tree.family.get(r["genus"], "") if tree else ""),
                   "top_no_list": own[0][0], "right_no_list": norm(own[0][0]) == truth}
            after = own
            if slist is not None:
                after = rank_by_vector(names, probs[w], vec(_month(r["night"])), action, 50)
                row.update(top_with_list=after[0][0], right_with_list=norm(after[0][0]) == truth)
            if H is not None:
                votes, flagged = ({}, False) if bk is None else (bk[0][w], bool(bk[2][w]))
                name, level, score, why, used = H.crop(dict(after), votes, flagged)
                top = max(used, key=used.get) if used else ""
                truth_at = {"species": truth, "genus": norm(r["genus"]), "family": norm(row["family"])}
                right = (level == "moth") or norm(name) == truth_at.get(level, "")
                if level == "group":
                    right = truth in {norm(m) for m in H.rules.members.get(name, [])}
                row.update(top_report=top, right_report_top=norm(top) == truth, report_name=name,
                           report_level=level, report_score=score, report_right=right, report_why=why)
            rows.append(row)
        if len(rows) % (batch_size * 20) < batch_size or len(rows) == len(t):
            print(f"  {len(rows):,} of {len(t):,} crops", flush=True)
        batch, idx = [], []
    d = pd.DataFrame(rows)
    if nearest_all and float(np.median(nearest_all)) > 0.995:
        print("WARNING: almost every crop has an identical photo in the country pack's bank: the pack was probably "
              "made from these photos, so these results are far too good. Benchmark a pack on other photos.",
              flush=True)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    d.to_csv(out / "crops.csv", index=False, encoding="utf-8")
    s = summary(d)
    s.to_csv(out / "summary.csv", index=False, encoding="utf-8")
    print("\n" + s.to_string(index=False))
    print(f"\nWritten: {out / 'summary.csv'} and {out / 'crops.csv'}")
    return s


def summary(d: pd.DataFrame) -> pd.DataFrame:
    """One row per measure, as shares of the expert-checked crops (and species, so common ones don't dominate)."""
    def both(col):
        return (round(float(d[col].mean()), 3), round(float(d.groupby("label")[col].mean().mean()), 3))

    out = [("top guess right, no species list", *both("right_no_list"))]
    if "right_with_list" in d:
        out.append(("top guess right, with the species list", *both("right_with_list")))
    if "report_level" in d:
        if "right_report_top" in d and (d["right_report_top"] != d.get("right_with_list", d["right_no_list"])).any():
            out.append(("top guess right, with the country pack", *both("right_report_top")))
        for lv in ("species", "group", "genus", "family", "moth"):
            m = d["report_level"].eq(lv)
            if lv == "group" and not m.any():
                continue
            out.append((f"reported at {'look-alike group' if lv == 'group' else lv}", round(float(m.mean()), 3),
                        None))
            if lv != "moth" and m.any():
                out.append(("  of which right", round(float(d.loc[m, "report_right"].mean()), 3), None))
    return pd.DataFrame(out, columns=["measure", "share of crops", "average over species"])
