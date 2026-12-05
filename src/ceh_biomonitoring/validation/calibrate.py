"""Calibrate a model's scores for ONE project from the experts' answers, so you know how far to trust them.

A model's score means different things in different places: on one set of farm recordings a Perch score of
10.9 was right about half the time, on cleaner test audio 90% of the time. So each project sets its own
cut-off from its own expert checks, and says how well that cut-off holds up on sites it wasn't set on.

  cut-off   the score at which the chance of a name being right reaches the target (default 80%), from a
            logistic fit of right/wrong on the score. Works for any score (Perch logit, BirdNET confidence,
            bat class probability). About 50 answers, spread across the score range, are enough to set one.
  model     (Perch, --model) an add-on "second opinion": a small model that gives each detection a chance
            of being right from Perch's score, the pattern of its other scores (how far ahead of the next
            species, noise scores), Perch's embedding of the sound, and how close it is to calls the
            expert confirmed or rejected. Needs Perch's saved scores (save_scores: true) and about 150-250
            answers before it beats the cut-off. It doesn't carry over to other projects: train one per project.

Both are tested fairly: fitted without one site at a time, then checked on that site. The report says how
often what's accepted is right on sites it hasn't seen, and what share of the real detections it keeps.

Use answers from a sample spread across the score range (cehbio validate sample --for model): a sample of
each species' best detections (site-lists) makes low scores look worse than they are.

Outputs (in --out): calibration.json (the cut-off, how it held up, a description for reuse), by_score.csv
(right/wrong by score band), and with --model verifier.joblib. Then:
    cehbio validate apply-calibration <results> --calibration <folder>
adds above_cutoff (and p_right, with a model) to every detection.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

FEATURES = ["peak", "gap_to_next", "rank", "second_score", "sound_max", "n_species_10_9"]
SPECIES_LABEL = re.compile(r"[A-Z][a-z-]+ [a-z-]+")       # Perch: species are 'Genus species'; others are sounds
MIN_FOR_CUTOFF, MIN_FOR_MODEL = 50, 150


# ------------------------------------------------------------------ the expert's answers, with the model's scores
def labelled(answers: list[str | Path], selections: list[str | Path]) -> pd.DataFrame:
    """One row per unit the expert judged right or wrong: unit_id, site, species, score, score_type, y (1 =
    right), recording, peak_s. Unsure answers are left out."""
    ans = pd.concat([pd.read_csv(a, low_memory=False) for a in answers], ignore_index=True)
    sel = pd.concat([pd.read_csv(s, low_memory=False) for s in selections], ignore_index=True)
    if "agrees" not in ans.columns:
        raise SystemExit("These answers have no 'agrees' column: make them with cehbio validate collect.")
    ans = ans[ans["agrees"].notna() & ans["agrees"].astype(str).str.strip().ne("")]
    ans = ans.assign(y=ans["agrees"].astype(str).str.lower().isin(["true", "1", "yes"]).astype(int))
    on = "unit_id" if "unit_id" in ans.columns and ans["unit_id"].notna().any() else "selection_id"
    keep = [c for c in ("unit_id", "selection_id", "site", "species", "score", "score_type", "source_key",
                        "recording", "peak_s", "results") if c in sel.columns]
    d = ans[[on, "y"]].merge(sel[keep].drop_duplicates(on), on=on, how="inner")
    if "recording" not in d.columns:
        d["recording"] = d.get("source_key")
    d["score"] = pd.to_numeric(d["score"], errors="coerce")
    d = d[d["score"].notna()].reset_index(drop=True)
    if d.empty:
        raise SystemExit("None of the answers matched a unit in the selection(s) given.")
    return d


def _groups(d: pd.DataFrame) -> tuple[np.ndarray, str]:
    """Hold out whole sites; with one site, whole recordings (weaker: says so)."""
    if d["site"].nunique() >= 2:
        return d["site"].astype(str).to_numpy(), "site"
    return d["recording"].astype(str).to_numpy(), "recording"


def _lr(C: float = 1.0):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    return make_pipeline(StandardScaler(), LogisticRegression(C=C, max_iter=5000))


# ------------------------------------------------------------------ the cut-off
def cutoff(score: np.ndarray, y: np.ndarray, target: float = 0.8) -> float:
    """The lowest score at which the fitted chance of being right reaches the target (inf if never)."""
    if len(set(y)) < 2:
        return float(np.min(score)) if y.all() else float("inf")
    m = _lr().fit(score[:, None], y)
    lo, hi = float(np.min(score)), float(np.max(score))
    grid = np.linspace(lo - 0.1 * (hi - lo), hi + 0.1 * (hi - lo), 2000)
    ok = np.flatnonzero(m.predict_proba(grid[:, None])[:, 1] >= target)
    return float(grid[ok[0]]) if len(ok) else float("inf")


def calibrate_cutoff(d: pd.DataFrame, target: float = 0.8) -> dict:
    score, y = d["score"].to_numpy(float), d["y"].to_numpy(int)
    groups, by = _groups(d)
    kept = np.zeros(len(d), bool)
    per = {}
    for g in np.unique(groups):
        te = groups == g
        if len(set(y[~te])) < 2:
            continue
        t = cutoff(score[~te], y[~te], target)
        per[str(g)] = round(t, 3)
        kept[te] = score[te] >= t
    tested = np.isin(groups, list(per))
    res = {"target_pct_right": round(100 * target), "cutoff": round(cutoff(score, y, target), 3),
           "answers": int(len(d)), "right": int(y.sum()), f"{by}s": int(len(np.unique(groups))),
           "score_type": str(d["score_type"].dropna().iloc[0]) if d["score_type"].notna().any() else None,
           "held_out_by": by, "cutoff_per_held_out_" + by: per,
           "held_out_pct_right": round(100 * y[kept].mean(), 1) if kept.any() else None,
           "held_out_share_of_right_kept": round(100 * y[kept].sum() / max(y[tested].sum(), 1), 1)}
    res["warnings"] = _warnings(res, target, MIN_FOR_CUTOFF, by)
    return res


def _warnings(res: dict, target: float, need: int, by: str) -> list[str]:
    w = []
    if res["answers"] < need:
        w.append(f"Only {res['answers']} answers: about {need} or more, spread across the score range, are needed.")
    if res.get("held_out_pct_right") is not None and res["held_out_pct_right"] < 100 * target:
        w.append(f"On held-out {by}s only {res['held_out_pct_right']}% of what's accepted was right "
                 f"(aim {round(100 * target)}%): check more, or raise the cut-off.")
    if by == "recording":
        w.append("All answers are from one site, so this was tested on other recordings, not other sites.")
    return w


def by_score(d: pd.DataFrame, bands: int = 8) -> pd.DataFrame:
    b = pd.qcut(d["score"], min(bands, d["score"].nunique()), duplicates="drop")
    t = d.groupby(b, observed=True)["y"].agg(answers="size", right="sum").reset_index()
    t["pct_right"] = (100 * t["right"] / t["answers"]).round(1)
    t["score_band"] = t["score"].astype(str)
    return t[["score_band", "answers", "right", "pct_right"]]


# ------------------------------------------------------------------ Perch's saved scores
def perch_labels(path: str | None = None, handle: str | None = None) -> list[str]:
    """Perch's label names, in the order of its scores: a labels.csv, or the model's own (downloaded once)."""
    if path:
        return pd.read_csv(path).iloc[:, 0].astype(str).tolist()
    import kagglehub
    from ..pipelines.birds import PERCH_CPU
    folder = Path(kagglehub.model_download(handle or PERCH_CPU))
    return pd.read_csv(next(folder.rglob("labels.csv"))).iloc[:, 0].astype(str).tolist()


def score_files(results: list[str | Path]) -> dict[str, Path]:
    """{recording file stem: saved Perch scores (.npz)} under the results folders."""
    out = {}
    for r in results:
        for f in Path(r).rglob("perch_scores/*.npz"):
            out[f.stem] = f
    return out


def window_features(lg: np.ndarray, j: np.ndarray, species_cols: np.ndarray, sound_cols: np.ndarray) -> pd.DataFrame:
    """Features of many windows: lg (windows x all labels), j (each window's species column in lg)."""
    sp = lg[:, species_cols]
    pos = np.searchsorted(species_cols, j)
    n = np.arange(len(j))
    own = sp[n, pos]
    other = sp.copy()
    other[n, pos] = -np.inf
    srt = -np.sort(-sp, axis=1)
    snd = lg[:, sound_cols].max(axis=1) if len(sound_cols) else np.zeros(len(j))
    return pd.DataFrame({"peak": own, "gap_to_next": own - other.max(axis=1), "rank": (sp > own[:, None]).sum(axis=1),
                         "second_score": srt[:, 1], "sound_max": snd, "n_species_10_9": (sp >= 10.9).sum(axis=1)})


def _columns(labels: list[str]):
    species = np.array([i for i, n in enumerate(labels) if SPECIES_LABEL.fullmatch(n)])
    sound = np.array([i for i, n in enumerate(labels) if not SPECIES_LABEL.fullmatch(n)])
    col = {" ".join(n.split()[:2]).lower(): i for i, n in enumerate(labels)}
    return species, sound, col


def unit_windows(d: pd.DataFrame, files: dict[str, Path], labels: list[str]):
    """(features, embeddings, rows kept) at each unit's strongest window, from the saved scores."""
    species, sound, col = _columns(labels)
    feats, emb, keep = [], [], []
    for (stem,), g in d.assign(_stem=d["recording"].map(lambda k: Path(str(k)).stem)).groupby(["_stem"]):
        f = files.get(stem)
        if f is None:
            continue
        z = np.load(f, allow_pickle=True)
        st = z["starts_s"].astype(float)
        lg = z["logits"].astype(np.float32)
        for i, r in g.iterrows():
            j = col.get(" ".join(str(r["species"]).split()[:2]).lower())
            if j is None or not len(st) or j not in set(species):
                continue
            w = int(np.argmin(np.abs(st - float(r["peak_s"] if pd.notna(r.get("peak_s")) else st[0]))))
            feats.append(window_features(lg[[w]], np.array([j]), species, sound).iloc[0].to_dict())
            emb.append(z["embedding"][w].astype(np.float32))
            keep.append(i)
    if not keep:
        raise SystemExit("No saved Perch scores matched these answers: run birds with save_scores: true, and give "
                         "the results folders with --results.")
    return pd.DataFrame(feats), np.vstack(emb), keep


# ------------------------------------------------------------------ the add-on model
def _unit(E):
    E = np.asarray(E, dtype=np.float32)
    return E / np.maximum(np.linalg.norm(E, axis=1, keepdims=True), 1e-9)


class Verifier:
    """Chance a detection is right, from its features (FEATURES), embedding and species. Stacked: the embedding
    model and the look-alike score are made out-of-fold (one group left out at a time) before the final fit."""

    def __init__(self, X: pd.DataFrame, E, species, y, groups):
        self.X = X[FEATURES].to_numpy(float)
        self.E = _unit(E)
        self.sp, self.y, self.grp = np.asarray(species), np.asarray(y, int), np.asarray(groups)

    def _look(self, tr, Eq, spq):
        res = np.zeros((len(Eq), 2))
        spq = np.asarray(spq)
        for s in np.unique(spq):
            q = np.flatnonzero(spq == s)
            pos = [i for i in tr if self.sp[i] == s and self.y[i] == 1]
            neg = [i for i in tr if self.sp[i] == s and self.y[i] == 0]
            if not pos and not neg:
                continue
            a = -np.sort(-(Eq[q] @ self.E[pos].T), axis=1)[:, :3].mean(axis=1) if pos else 0.0
            b = -np.sort(-(Eq[q] @ self.E[neg].T), axis=1)[:, :3].mean(axis=1) if neg else 0.0
            res[q, 0] = a - b
            res[q, 1] = float(bool(pos) and bool(neg))
        return res

    def fit(self, tr=None):
        tr = np.arange(len(self.y)) if tr is None else np.asarray(tr)
        c, d = np.zeros(len(tr)), np.zeros((len(tr), 2))
        groups = np.unique(self.grp[tr])
        for g in groups:
            m = self.grp[tr] == g
            if len(groups) < 2 or len(set(self.y[tr[~m]])) < 2:
                continue
            c[m] = _lr(0.05).fit(self.E[tr[~m]], self.y[tr[~m]]).predict_proba(self.E[tr[m]])[:, 1]
            d[m] = self._look(list(tr[~m]), self.E[tr[m]], self.sp[tr[m]])
        self.tr = list(tr)
        self.m_emb = _lr(0.05).fit(self.E[tr], self.y[tr])
        self.m = _lr().fit(np.column_stack([self.X[tr], c, d]), self.y[tr])
        return self

    def predict(self, X: pd.DataFrame, E, species) -> np.ndarray:
        Eq = _unit(E)
        c = self.m_emb.predict_proba(Eq)[:, 1]
        d = self._look(self.tr, Eq, species)
        return self.m.predict_proba(np.column_stack([X[FEATURES].to_numpy(float), c, d]))[:, 1]


def calibrate_model(d: pd.DataFrame, X: pd.DataFrame, E, accept: float = 0.8) -> tuple[Verifier, dict]:
    from sklearn.metrics import roc_auc_score
    groups, by = _groups(d)
    y = d["y"].to_numpy(int)
    v = Verifier(X, E, d["species"].to_numpy(), y, groups)
    p = np.full(len(y), np.nan)
    for g in np.unique(groups):
        te = groups == g
        if len(set(y[~te])) < 2:
            continue
        v.fit(np.flatnonzero(~te))
        p[te] = v.predict(X[te], E[te], d["species"].to_numpy()[te])
    ok = ~np.isnan(p)
    acc = ok & (p >= accept)
    two = len(set(y[ok])) == 2
    res = {"answers": int(len(y)), "accept_at_chance": accept, "held_out_by": by,
           "held_out_auc_model": round(float(roc_auc_score(y[ok], p[ok])), 3) if two else None,
           "held_out_auc_score_only": round(float(roc_auc_score(y[ok], d["score"].to_numpy()[ok])), 3) if two else None,
           "held_out_pct_right": round(100 * y[acc].mean(), 1) if acc.any() else None,
           "held_out_share_of_right_kept": round(100 * y[acc].sum() / max(y[ok].sum(), 1), 1)}
    res["warnings"] = _warnings(res, accept, MIN_FOR_MODEL, by)
    return v.fit(), res


# ------------------------------------------------------------------ writing, and using it
def save(out: Path, cut: dict, table: pd.DataFrame, describe: dict, model: tuple | None = None, labels=None) -> Path:
    import joblib
    from .. import __version__
    out.mkdir(parents=True, exist_ok=True)
    rec = {"made": str(date.today()), "toolkit": __version__, "describe": describe, "cutoff": cut}
    if model is not None:
        v, res = model
        joblib.dump({"verifier": v, "labels": labels}, out / "verifier.joblib")
        rec["model"] = {**res, "file": "verifier.joblib", "features": FEATURES}
    table.to_csv(out / "by_score.csv", index=False)
    (out / "calibration.json").write_text(json.dumps(rec, indent=2, default=str))
    return out / "calibration.json"


def apply(det: pd.DataFrame, folder: Path, files: dict[str, Path] | None = None) -> pd.DataFrame:
    """Add above_cutoff (score >= the project's cut-off) and, with a saved model and saved scores, p_right."""
    rec = json.loads((Path(folder) / "calibration.json").read_text())
    score_col = next(c for c in ("logit", "confidence", "class_probability", "score") if c in det.columns)
    det = det.copy()
    det["above_cutoff"] = pd.to_numeric(det[score_col], errors="coerce") >= float(rec["cutoff"]["cutoff"])
    mf = Path(folder) / "verifier.joblib"
    if mf.exists() and files:
        import joblib
        saved = joblib.load(mf)
        v, labels = saved["verifier"], saved["labels"]
        species, sound, col = _columns(labels)
        sset = set(species)
        det["p_right"] = np.nan
        stems = det["source_key"].map(lambda k: Path(str(k)).stem)
        for stem, idx in det.groupby(stems).groups.items():
            f = files.get(stem)
            if f is None:
                continue
            z = np.load(f, allow_pickle=True)
            st = z["starts_s"].astype(float)
            if not len(st):
                continue
            rows = det.loc[idx]
            j = rows["species_name"].map(lambda s: col.get(" ".join(str(s).split()[:2]).lower()))
            ok = j.notna() & j.map(lambda x: x in sset)
            if not ok.any():
                continue
            rows, j = rows[ok], j[ok].astype(int).to_numpy()
            w = np.abs(st[None, :] - rows["start_time"].to_numpy(float)[:, None]).argmin(axis=1)
            lg = z["logits"].astype(np.float32)[w]
            X = window_features(lg, j, species, sound)
            det.loc[rows.index, "p_right"] = v.predict(X, z["embedding"][w].astype(np.float32),
                                                       rows["species_name"].to_numpy()).round(4)
    return det
