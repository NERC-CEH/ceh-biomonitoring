"""Country packs: what a country adds to the hierarchical approach.

A country pack is a folder made from expert-checked trap photos of that country:

  pack.yml            what it is, the species model and settings it was made with, and its settings
  bank.npz            the reference bank: a fingerprint of every expert-checked crop, with its label
  species_list.csv    (optional) the country's species list, used when you don't give one
  report_levels.csv   (optional) how far each species can be named (species, genus, family, moth), with why,
                      and its look-alike group, if it has one

How it is used, for each moth crop (after the species model and the species list):
  1. reference bank   the 10 bank crops that look most alike vote for their labels; the votes are mixed with
                      the model's scores (model_share sets how much the model counts). This names species the
                      model doesn't know, and morphospecies, and fixes the model's usual mix-ups.
  2. new species?     a crop far from every species in the bank (allowing for how much each species varies) is
                      flagged possible_new_species. Then only the model's family is used, never a bank name.
  3. report levels    a species can be held back at genus or family (e.g. look-alikes, or too few checked photos).
  4. look-alike groups (only with --set look_alikes=yes) species the experts' photos show get mixed up with each
                      other, but rarely with anything else, are reported together ("A / B") rather than as the
                      family. A group is only made when it passes the same two checks as a species.

A bank only works with the species model (and extra-views setting) it was made with: when the model changes,
build the bank again from the same expert labels (`cehbio pack build`). The pack records which model made it.

Make your own pack from your own expert labels with `cehbio pack build` (see docs/images.md). Organisations can
ship packs in their plug-in's data package (a country_packs/<name>/ folder), found with --set country_pack=auto.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from importlib import metadata, resources
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

PACK_FILE = "pack.yml"
OTHER_RANKS = ("order", "not insect", "not_insect", "other")
DEFAULTS = {"k": 10, "temperature": 0.05, "model_share": 0.25, "pca_dims": 128, "kept_known": 0.9,
            "min_photos": 10}


# ----------------------------------------------------------------------------- finding and reading packs


def installed() -> dict[str, Path]:
    """Packs shipped by plug-ins: {name: folder}."""
    out: dict[str, Path] = {}
    for ep in metadata.entry_points(group="ceh_biomonitoring.data"):
        try:
            root = resources.files(ep.value).joinpath("country_packs")
        except (ModuleNotFoundError, TypeError):
            continue
        if root.is_dir():
            for d in root.iterdir():
                if d.joinpath(PACK_FILE).is_file():
                    out.setdefault(d.name, Path(str(d)))
    return out


def find(spec, region: str = "") -> Path | None:
    """The pack folder for --set country_pack=... : auto (an installed pack for the region, if any), none, a pack
    name, or a folder."""
    spec = str(spec or "auto").strip()
    if spec.lower() in ("none", "off", "no", "false"):
        return None
    if spec.lower() != "auto":
        p = Path(spec).expanduser()
        if p.is_dir() and (p / PACK_FILE).exists():
            return p
        packs = installed()
        if spec in packs:
            return packs[spec]
        raise SystemExit(f"No country pack '{spec}' (a folder with a {PACK_FILE}, or one of: "
                         f"{', '.join(sorted(packs)) or 'none installed'})")
    region = str(region or "").strip().lower().replace("_", "-").replace(" ", "-")
    return installed().get(region) if region else None


@dataclass
class Pack:
    folder: Path
    meta: dict
    labels: np.ndarray                     # one label per bank crop: a scientific name, or a morphospecies
    ranks: np.ndarray                      # species, morphospecies, genus, family, order, not insect
    genus: np.ndarray
    family: np.ndarray
    fingerprints: np.ndarray               # unit length, float32
    levels: dict = field(default_factory=dict)
    whys: dict = field(default_factory=dict)     # species -> a short reason its level isn't species
    groups: dict = field(default_factory=dict)   # species -> its look-alike group ("A / B"), if any
    _maha: dict | None = None

    @property
    def name(self) -> str:
        return str(self.meta.get("name") or self.folder.name)

    def setting(self, key):
        return (self.meta.get("bank") or {}).get(key, DEFAULTS.get(key))

    @property
    def species_list(self) -> Path | None:
        f = self.meta.get("species_list")
        return self.folder / f if f and (self.folder / f).exists() else None

    def check(self, model: str, views: str) -> None:
        """Refuse a bank made with another species model or extra-views setting: its fingerprints don't match."""
        made = self.meta.get("species_model", {})
        if made.get("name") != model or str(made.get("extra_views", "none")) != str(views):
            raise SystemExit(
                f"The country pack '{self.name}' was made with {made.get('name')} (extra views: "
                f"{made.get('extra_views', 'none')}), but this run uses {model} (extra views: {views}). Its bank "
                f"only works with the model that made it. Build it again with `cehbio pack build`, or set "
                f"species_extra_views / species_model to match, or --set country_pack=none.")

    def tree_extra(self) -> tuple[dict, dict]:
        """Genus and family of the pack's own labels (e.g. morphospecies the model doesn't know)."""
        g = {lab: gen for lab, gen, r in zip(self.labels, self.genus, self.ranks) if gen and r in ("species", "morphospecies")}
        f = {gen: fam for gen, fam in zip(self.genus, self.family) if gen and fam}
        return g, f


def load(folder: Path) -> Pack:
    folder = Path(folder)
    meta = yaml.safe_load((folder / PACK_FILE).read_text(encoding="utf-8")) or {}
    z = np.load(folder / (meta.get("bank", {}).get("file") or "bank.npz"), allow_pickle=False)
    fp = z["fingerprints"].astype(np.float32)
    fp /= np.linalg.norm(fp, axis=1, keepdims=True) + 1e-9
    levels, whys, groups = {}, {}, {}
    lv = meta.get("report_levels")
    if lv and (folder / lv).exists():
        t = pd.read_csv(folder / lv, dtype=str).fillna("")
        levels = dict(zip(t["name"], t["level"]))
        whys = dict(zip(t["name"], t["short_why"] if "short_why" in t else t.get("why", [""] * len(t))))
        if "look_alike_group" in t:
            groups = {n: g for n, g in zip(t["name"], t["look_alike_group"]) if g}
    return Pack(folder, meta, z["labels"].astype(str), z["ranks"].astype(str), z["genus"].astype(str),
                z["family"].astype(str), fp, levels, whys, groups)


# ----------------------------------------------------------------------------- the bank


def bank_votes(pack: Pack, fps: np.ndarray, exclude: np.ndarray | None = None) -> tuple[list[dict], np.ndarray]:
    """For each crop: {vote key: share} from its k nearest bank crops (softmax of similarity), and the
    similarity of the nearest. Keys: a name (species or morphospecies), or 'genus:X', 'family:X', 'other:X'.
    exclude: per crop, a boolean mask of bank rows it may not use (for honest tests)."""
    k, temp = int(pack.setting("k")), float(pack.setting("temperature"))
    x = fps.astype(np.float32)
    x /= np.linalg.norm(x, axis=1, keepdims=True) + 1e-9
    sims = x @ pack.fingerprints.T
    if exclude is not None:
        sims = np.where(exclude, -np.inf, sims)
    k = min(k, sims.shape[1])
    nn = np.argpartition(-sims, k - 1, axis=1)[:, :k]
    out, nearest = [], np.full(len(x), np.nan)
    keys = np.array([_key(lab, r, g, f) for lab, r, g, f in zip(pack.labels, pack.ranks, pack.genus, pack.family)])
    for i in range(len(x)):
        s = sims[i, nn[i]]
        ok = np.isfinite(s)
        if not ok.any():
            out.append({})
            continue
        w = np.exp((s[ok] - s[ok].max()) / temp)
        w /= w.sum()
        v: dict[str, float] = {}
        for kk, wt in zip(keys[nn[i][ok]], w):
            v[kk] = v.get(kk, 0.0) + float(wt)
        out.append(v)
        nearest[i] = float(s[ok].max())
    return out, nearest


def _key(label: str, rank: str, genus: str, family: str) -> str:
    rank = str(rank).lower()
    if rank in ("species", "morphospecies"):
        return str(label)
    if rank == "genus":
        return f"genus:{genus or label}"
    if rank == "family":
        return f"family:{family or label}"
    return f"other:{label}"


def combine(bank: dict, model: dict, model_share: float) -> dict:
    """Bank votes and the model's scores (after the species list), mixed: (1 - share) x bank + share x model."""
    if not bank:
        return dict(model)
    tot = sum(model.values()) or 1.0
    out = {k: (1 - model_share) * v for k, v in bank.items()}
    for k, v in model.items():
        out[k] = out.get(k, 0.0) + model_share * v / tot
    return out


# ----------------------------------------------------------------------------- "new species?"


def _ledoit_wolf(x: np.ndarray) -> np.ndarray:
    """Shrunk covariance (Ledoit and Wolf 2004) of centred rows."""
    n, p = x.shape
    s = x.T @ x / n
    mu = np.trace(s) / p
    d2 = ((s - mu * np.eye(p)) ** 2).sum()
    b2 = min(((x ** 2).sum(1) ** 2).sum() / n ** 2 - (s ** 2).sum() / n, d2)
    shrink = b2 / d2 if d2 > 0 else 1.0
    return shrink * mu * np.eye(p) + (1 - shrink) * s


def _whitener(x: np.ndarray) -> np.ndarray:
    w, v = np.linalg.eigh(_ledoit_wolf(x))
    return v @ np.diag(1 / np.sqrt(np.maximum(w, 1e-8))) @ v.T


def distance_setup(fp: np.ndarray, labels: np.ndarray, dims: int = 128) -> dict:
    """Relative Mahalanobis distance (how far a crop is from each species' centre, allowing for how species
    vary, compared with how far it is from the bank as a whole)."""
    mu = fp.mean(0)
    _, _, vt = np.linalg.svd(fp - mu, full_matrices=False)
    proj = vt[:min(dims, vt.shape[0])].T
    z = (fp - mu) @ proj
    cls = np.array(sorted(set(labels)))
    idx = {c: i for i, c in enumerate(cls)}
    means = np.stack([z[labels == c].mean(0) for c in cls])
    resid = z - means[[idx[c] for c in labels]]
    w, w0 = _whitener(resid), _whitener(z - z.mean(0))
    return {"mu": mu, "proj": proj, "cls": cls, "means_w": means @ w, "w": w, "w0": w0, "m0": z.mean(0) @ w0}


def distance_score(setup: dict, fps: np.ndarray) -> np.ndarray:
    """Higher = less like any species in the bank."""
    x = fps / (np.linalg.norm(fps, axis=1, keepdims=True) + 1e-9)
    z = (x - setup["mu"]) @ setup["proj"]
    zw = z @ setup["w"]
    d = (zw ** 2).sum(1)[:, None] - 2 * zw @ setup["means_w"].T + (setup["means_w"] ** 2).sum(1)[None, :]
    d0 = (((z @ setup["w0"]) - setup["m0"]) ** 2).sum(1)
    return d.min(1) - d0


def species_rows(pack: Pack) -> np.ndarray:
    return np.isin(np.char.lower(pack.ranks.astype(str)), ["species", "morphospecies"])


def new_species(pack: Pack, fps: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(flag, score) per crop. The cut-off was set when the pack was made, so that most crops of species in the
    bank (kept_known, default 90%) are not flagged."""
    cfg = pack.meta.get("new_species") or {}
    if cfg.get("cutoff") is None:
        return np.zeros(len(fps), bool), np.full(len(fps), np.nan)
    if pack._maha is None:
        rows = species_rows(pack)
        pack._maha = distance_setup(pack.fingerprints[rows], pack.labels[rows], int(pack.setting("pca_dims")))
    score = distance_score(pack._maha, fps.astype(np.float32))
    return score > float(cfg["cutoff"]), score


# ----------------------------------------------------------------------------- report levels


def level_for(pack: Pack | None, species: str) -> str:
    """The most precise level a species may be reported at: the pack's report levels, else its rule for
    species with few checked photos (unlisted_level, default genus), else species."""
    if pack is None:
        return "species"
    if species in pack.levels:
        return pack.levels[species] or "species"
    return str(pack.meta.get("unlisted_level") or "species")


# ----------------------------------------------------------------------------- making a pack


def read_labels(path: Path) -> pd.DataFrame:
    """Expert labels for a pack: one row per crop. Columns: label (scientific name or morphospecies), rank
    (species, morphospecies, genus, family, order, not insect), and either crop_path (a crop image) or
    image_path + x_min, y_min, x_max, y_max. Optional: genus, family, site, night."""
    t = pd.read_csv(path)
    t.columns = [c.strip().lower() for c in t.columns]
    if "crop_path" not in t and not {"image_path", "x_min", "y_min", "x_max", "y_max"} <= set(t.columns):
        raise SystemExit(f"{path}: needs a crop_path column, or image_path with x_min, y_min, x_max, y_max")
    for c in ("label", "rank"):
        if c not in t:
            raise SystemExit(f"{path}: needs a '{c}' column")
    t = t[t["label"].notna() & (t["label"].astype(str).str.strip() != "")].copy()
    t["rank"] = t["rank"].astype(str).str.strip().str.lower().replace({"not_insect": "not insect"})
    for c in ("genus", "family", "site", "night"):
        if c not in t:
            t[c] = ""
    t[["genus", "family", "site", "night"]] = t[["genus", "family", "site", "night"]].fillna("").astype(str)
    lab = t["label"].astype(str).str.strip()
    t["label"] = lab
    two = t["rank"].isin(["species", "morphospecies"]) & t["genus"].eq("")
    t.loc[two, "genus"] = lab[two].str.split().str[0]
    t.loc[t["rank"].eq("genus") & t["genus"].eq(""), "genus"] = lab
    t.loc[t["rank"].eq("family") & t["family"].eq(""), "family"] = lab
    return t.reset_index(drop=True)


def _crops(t: pd.DataFrame, root: Path):
    from . import open_photo
    cache: dict = {}
    for r in t.itertuples():
        if "crop_path" in t and isinstance(getattr(r, "crop_path", None), str) and r.crop_path:
            p = Path(r.crop_path)
            yield open_photo(p if p.is_absolute() else root / p)[0]
        else:
            p = Path(r.image_path)
            p = p if p.is_absolute() else root / p
            if p not in cache:
                cache.clear()
                cache[p] = open_photo(p)[0]
            yield cache[p].crop((r.x_min, r.y_min, r.x_max, r.y_max))


def folds(t: pd.DataFrame, n: int = 5) -> np.ndarray:
    """Test folds that keep whole nights together (so the same moth photographed many times is never in both the
    bank and the test). Without nights, by site; else by row."""
    key = t["night"].where(t["night"] != "", t["site"])
    key = key.where(key != "", pd.Series(range(len(t)), index=t.index).astype(str))
    groups = sorted(key.unique())
    rng = np.random.default_rng(42)
    order = rng.permutation(len(groups))
    fold_of = {g: int(order[i] % n) for i, g in enumerate(groups)}
    return key.map(fold_of).to_numpy()


GOOD, EXPERT_STOP = 0.80, 0.20
MAX_GROUP = 4                       # the most species in one look-alike group


def _pc(x: float) -> str:
    """Percent rounded down, so a value just under a cut-off never prints as the cut-off."""
    return f"{int(np.floor(x * 100 + 1e-9))}%"


def work_out_levels(t: pd.DataFrame, fp: np.ndarray, model_top: list[dict], tree, cfg: dict) -> pd.DataFrame:
    """How far each species in the bank can be named, with a plain-English reason (the most cautious rule wins).
    Answers are tested honestly: each fold of nights against a bank of the other folds, plus the model.
      1. Fewer than min_photos (10) expert-checked photos: genus.
      2. Two checks at each level, species first: when it is there, is it named right 80%+ of the time, and when we
         give that name, is it really that 80%+ of the time? If not: genus, then family, else just "moth".
      3. The expert only went to genus for 20%+ of that genus's photos: genus, unless it passed both checks.
      4. Look-alike groups: for a species that fails at species level, add the species it is most mixed up with
         (up to 4 in all, each with 10+ expert photos, all of one family) until the group passes both checks;
         overlapping groups are joined and checked again.
         Used only with --set look_alikes=yes. short_why is the reason in a few words, for report_why."""
    labs = t["label"].to_numpy(str)
    keys = np.array([_key(a, r, g, f) for a, r, g, f in zip(labs, t["rank"], t["genus"], t["family"])])
    folds_ = folds(t)
    k, temp, share = int(cfg["k"]), float(cfg["temperature"]), float(cfg["model_share"])
    answer = np.array([""] * len(t), dtype=object)
    for fo in range(int(folds_.max()) + 1):
        te, ba = np.where(folds_ == fo)[0], np.where(folds_ != fo)[0]
        if not len(te) or not len(ba):
            continue
        sims = fp[te] @ fp[ba].T
        kk = min(k, len(ba))
        nn = np.argpartition(-sims, kk - 1, axis=1)[:, :kk]
        for n_, i in enumerate(te):
            s = sims[n_, nn[n_]]
            w = np.exp((s - s.max()) / temp)
            w /= w.sum()
            v: dict = {}
            for j, wt in zip(nn[n_], w):
                v[keys[ba[j]]] = v.get(keys[ba[j]], 0.0) + (1 - share) * wt
            tot = sum(model_top[i].values()) or 1.0
            for sp_, sc in model_top[i].items():
                v[sp_] = v.get(sp_, 0.0) + share * sc / tot
            answer[i] = max(v, key=v.get)

    def up(key: str) -> tuple[str, str]:
        if key.startswith("genus:"):
            return key[6:], tree.family.get(key[6:], "")
        if key.startswith("family:"):
            return "", key[7:]
        if key.startswith("other:") or not key:
            return "", ""
        return tree.up(key)

    ans_g = np.array([up(a)[0] for a in answer], dtype=object)
    ans_f = np.array([up(a)[1] for a in answer], dtype=object)
    lab_g = np.array([up(a)[0] for a in keys], dtype=object)
    lab_f = np.array([up(a)[1] for a in keys], dtype=object)
    sp_ans = np.array([bool(a) and ":" not in a for a in answer])
    named = t["rank"].isin(["species", "morphospecies"]).to_numpy()

    def two_way(mine, truth, ans, committed, key):
        c = mine & committed
        found = float((ans[c] == key).mean()) if c.any() else 0.0
        given = committed & (ans == key)
        sure = float((truth[given] == key).mean()) if given.any() else 1.0
        return found, sure

    stop = {}
    gen_rows = t[t["genus"].ne("") & t["rank"].isin(["species", "morphospecies", "genus"])]
    for g, grp in gen_rows.groupby("genus"):
        stop[g] = (int((grp["rank"] == "genus").sum()), len(grp))
    rows = []
    for lab in sorted(set(keys[named])):
        mine = named & (keys == lab)
        n = int(mine.sum())
        g, f = up(lab)
        level, why, cols, short = "species", [], {}, []
        if n < int(cfg["min_photos"]):
            level = "genus" if g else "family"
            why.append(f"Only {n} expert-checked photo{'s' if n != 1 else ''} (we need {cfg['min_photos']} before "
                       f"naming it to species).")
            short.append(f"only {n} expert-checked photo{'s' if n != 1 else ''} (it needs {cfg['min_photos']})")
        else:
            fs, ss = two_way(mine, keys, answer, sp_ans & named, lab)   # only crops the expert named to species
            cols.update(species_found=fs, species_sure=ss)
            if fs < GOOD or ss < GOOD:
                called = pd.Series([a for a in answer[mine & sp_ans] if a != lab]).value_counts()
                bits = []
                if fs < GOOD:
                    bits.append(f"when it is there, it is named right only {_pc(fs)} of the time"
                                + (f" (often called {', '.join(called.index[:2])})" if len(called) else ""))
                if ss < GOOD:
                    bits.append(f"when we give this name, only {_pc(ss)} really are it")
                why.append("At species level: " + " and ".join(bits) + ".")
                short.append("in the experts' photos it was named right only " + _pc(fs) + " of the time"
                             + (f" (often as {called.index[0]})" if len(called) else "")
                             + (f", and only {_pc(ss)} of crops given its name were it" if ss < GOOD else ""))
                level = "moth"
                for rank, key, truth, ans in (("genus", g, lab_g, ans_g), ("family", f, lab_f, ans_f)):
                    if not key:
                        continue
                    rf, rs = two_way(mine, truth, ans, (ans != "") & (truth != ""), key)   # truth known at this level
                    cols.update({f"{rank}_found": rf, f"{rank}_sure": rs})
                    if rf >= GOOD and rs >= GOOD:
                        level = rank
                        why.append(f"The {rank} ({key}) is reliable: found {_pc(rf)} of the time, and {_pc(rs)} of "
                                   f"{key} names are right.")
                        break
                    why.append(f"At {rank} level ({key}): found {_pc(rf)} of the time, {_pc(rs)} of names right.")
        st, tot = stop.get(g, (0, 0))
        if tot >= 10 and st / tot >= EXPERT_STOP:
            msg = f"The expert only went to genus for {st} of {tot} ({st / tot:.0%}) {g} photos."
            if level == "species" and n >= int(cfg["min_photos"]):
                why.append(msg + " This one passed both checks, so it is kept, but check its look-alikes.")
            else:
                why.append(msg)
                short.append(f"experts stopped at genus for {st / tot:.0%} of {g} photos")
                if level == "species":
                    level = "genus"
        rows.append({"name": lab, "level": level, "genus": g, "family": f, "expert_photos": n, "why": " ".join(why),
                     "short_why": "; ".join(short),
                     **{c: round(cols[c], 3) if c in cols else None
                        for c in ("species_found", "species_sure", "genus_found", "genus_sure", "family_found",
                                  "family_sure")}})
    out = pd.DataFrame(rows)
    return add_look_alikes(out, keys, answer.astype(str), sp_ans & named, tree, int(cfg["min_photos"]))


def add_look_alikes(levels: pd.DataFrame, keys: np.ndarray, answer: np.ndarray, ok: np.ndarray, tree,
                    min_photos: int) -> pd.DataFrame:
    """Look-alike groups (see work_out_levels, rule 4). keys: the expert's label for each crop; answer: the
    cross-validated answer; ok: crops the expert named to species and the answer named a species."""
    from collections import Counter
    named = set(levels.loc[levels["expert_photos"] >= min_photos, "name"])     # enough photos to judge
    fam = dict(zip(levels["name"], levels["family"].fillna("").astype(str)))

    def check(group) -> tuple[float, float]:
        g = np.array(sorted(group))
        truth_in, ans_in = ok & np.isin(keys, g), ok & np.isin(answer, g)
        found = float(np.isin(answer[truth_in], g).mean()) if truth_in.any() else 0.0
        sure = float(np.isin(keys[ans_in], g).mean()) if ans_in.any() else 0.0
        return found, sure

    failing = levels[(levels["level"] != "species") & (levels["expert_photos"] >= min_photos)
                     & levels["species_found"].notna()]["name"]
    found_groups: list[set] = []
    for lab in failing:
        if not fam.get(lab):                                # a group must be finer than a known family
            continue
        same = {n for n in named if fam.get(n) == fam[lab]}
        group = [lab]
        while len(group) < MAX_GROUP:
            g = np.array(group)
            mixed = Counter(a for a in answer[ok & np.isin(keys, g)] if a not in group and a in same)
            mixed.update(k for k in keys[ok & np.isin(answer, g)] if k not in group and k in same)
            if not mixed:
                break
            group.append(mixed.most_common(1)[0][0])
            f, s = check(group)
            if f >= GOOD and s >= GOOD:
                found_groups.append(set(group))
                break
    merged: list[set] = []                                  # join groups that share a species
    for grp in found_groups:
        for m in [m for m in merged if m & grp]:
            grp |= m
            merged.remove(m)
        merged.append(grp)
    by_genus = levels.groupby("genus")["name"].apply(set).to_dict()
    levels = levels.assign(look_alike_group="", group_found=None, group_sure=None)
    for grp in merged:
        f, s = check(grp)
        gens = set(levels.loc[levels["name"].isin(grp), "genus"])
        if len(grp) > MAX_GROUP + 2 or f < GOOD or s < GOOD:          # joined groups may be a little bigger
            continue
        if len(gens) == 1 and by_genus.get(next(iter(gens)), set()) <= grp:
            continue                                        # the whole genus: the genus says the same
        name = " / ".join(sorted(grp))
        m = levels["name"].isin(grp)
        levels.loc[m, "look_alike_group"] = name
        levels.loc[m, "group_found"] = round(f, 3)
        levels.loc[m, "group_sure"] = round(s, 3)
        held = m & (levels["level"] != "species")
        levels.loc[held, "why"] = (levels.loc[held, "why"] + f" Look-alike group (used with --set look_alikes=yes): "
                                   f"{name}, found {_pc(f)} of the time, and {_pc(s)} of names right.")
    return levels


def _model_results(t: pd.DataFrame, root: Path, model, batch_size: int, cache: Path | None):
    """Fingerprints and the model's top 50 for every crop, from the cache if it was made by the same model
    from the same crops (so a pack can be made again with other settings in seconds)."""
    views = getattr(model, "tta", "none") or "none"
    crops_id = "\n".join(f"{a}|{b}" for a, b in zip(t.get("crop_path", t.get("image_path")), t["label"]))
    if cache is not None and Path(cache).exists():
        z = np.load(cache, allow_pickle=False)
        if str(z["model"]) == model.name and str(z["views"]) == views and str(z["crops"]) == crops_id:
            print(f"  fingerprints and model scores: from the cache ({cache})", flush=True)
            names, scores = z["top_names"].astype(str), z["top_scores"].astype(float)
            return z["fingerprints"].astype(np.float32), [dict(zip(n, s)) for n, s in zip(names, scores)]
        print("  the cache was made by another model or from other crops: working them out again", flush=True)
    fps, model_top = [], []
    batch = []
    labels_ = list(model.labels)
    for i, c in enumerate(_crops(t, root), start=1):
        batch.append(c)
        if len(batch) == batch_size or i == len(t):
            probs, _, f = model.scores(batch, fingerprints=True)
            fps.append(f)
            for row in probs:                       # the model's top 50, to test the bank + model honestly
                top = np.argsort(-row, kind="stable")[:50]
                model_top.append({labels_[j]: float(row[j]) for j in top})
            batch = []
            if i % (batch_size * 20) == 0 or i == len(t):
                print(f"  fingerprints: {i:,} of {len(t):,} crops", flush=True)
    fp = np.concatenate(fps).astype(np.float32)
    if cache is not None:
        Path(cache).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(cache, fingerprints=fp, model=np.array(model.name), views=np.array(views),
                            crops=np.array(crops_id),
                            top_names=np.array([list(m.keys()) for m in model_top]),
                            top_scores=np.array([list(m.values()) for m in model_top], dtype=np.float32))
    return fp, model_top


def build(labels_csv: Path, out: Path, model, model_entry: dict, name: str, *, title: str = "",
          species_list: Path | None = None, report_levels="auto", unlisted_level: str = "genus",
          made_by: str = "", root: Path | None = None, batch_size: int = 32, settings: dict | None = None,
          cache: Path | None = None) -> dict:
    """Make a country pack from expert labels with a species model (a loaded species.SpeciesModel).
    cache: a file to keep the model's results in (and reuse them from), to make the pack again quickly."""
    import shutil
    t = read_labels(Path(labels_csv))
    root = Path(root) if root else Path(labels_csv).parent
    fp, model_top = _model_results(t, root, model, batch_size, cache)
    fp /= np.linalg.norm(fp, axis=1, keepdims=True) + 1e-9
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "bank.npz", fingerprints=fp.astype(np.float16), labels=t["label"].to_numpy(str),
                        ranks=t["rank"].to_numpy(str), genus=t["genus"].to_numpy(str),
                        family=t["family"].to_numpy(str), site=t["site"].to_numpy(str), night=t["night"].to_numpy(str))
    cfg = {**DEFAULTS, **(settings or {})}
    # the "new species?" cut-off, tested honestly: each fold against a bank of the other folds
    f = folds(t)
    sp = t["rank"].isin(["species", "morphospecies"]).to_numpy()
    known = []
    for k in range(int(f.max()) + 1):
        bank_rows, test_rows = sp & (f != k), sp & (f == k)
        if bank_rows.sum() < 20 or not test_rows.any():
            continue
        labs = t["label"].to_numpy(str)
        held = test_rows & np.isin(labs, labs[bank_rows])
        if not held.any():
            continue
        setup = distance_setup(fp[bank_rows], labs[bank_rows], int(cfg["pca_dims"]))
        known.append(distance_score(setup, fp[held]))
    cutoff = float(np.quantile(np.concatenate(known), float(cfg["kept_known"]))) if known else None
    meta = {
        "name": name, "title": title or name, "made": _dt.date.today().isoformat(), "made_by": made_by,
        "species_model": {"name": model.name, **{k: v for k, v in model.provenance().items()
                                                  if k in ("model_id", "artifact_revision", "bundle_sha256")},
                          "extra_views": getattr(model, "tta", "none") or "none"},
        "photos": int(len(t)),
        "labels": {"species": int(t.loc[sp, "label"].nunique()), "by_rank": t["rank"].value_counts().to_dict()},
        "bank": {"file": "bank.npz", **{k: cfg[k] for k in ("k", "temperature", "model_share", "pca_dims")}},
        "new_species": {"method": "relative Mahalanobis distance", "cutoff": cutoff,
                        "kept_known": float(cfg["kept_known"])},
        "unlisted_level": unlisted_level or "species",
    }
    if species_list:
        shutil.copyfile(species_list, out / "species_list.csv")
        meta["species_list"] = "species_list.csv"
    if report_levels and str(report_levels).lower() not in ("auto", "none"):
        shutil.copyfile(report_levels, out / "report_levels.csv")
        meta["report_levels"] = "report_levels.csv"
    elif str(report_levels or "auto").lower() == "auto":
        from .species import Tree
        g, f = {}, {}
        for lab, r, gen, fam in zip(t["label"], t["rank"], t["genus"], t["family"]):
            if r in ("species", "morphospecies") and gen:
                g[lab] = gen
            if gen and fam:
                f[gen] = fam
        base = getattr(model, "tree", None)
        tree = Tree({**(base.genus if base else {}), **g}, {**(base.family if base else {}), **f})
        levels = work_out_levels(t, fp, model_top, tree, cfg)
        levels.to_csv(out / "report_levels.csv", index=False, encoding="utf-8")
        meta["report_levels"] = "report_levels.csv"
        meta["report_levels_made"] = {"rules": "fewer than %d expert photos: genus; species, genus, family each need "
                                               "80%% found and 80%% right; expert stopped at genus 20%%+: genus; "
                                               "look-alike groups (look_alikes=yes) need the same two checks"
                                               % int(cfg["min_photos"]),
                                      "counts": levels["level"].value_counts().to_dict(),
                                      "look_alike_groups": int(levels["look_alike_group"].replace("", None)
                                                               .dropna().nunique())}
    (out / PACK_FILE).write_text(yaml.safe_dump(meta, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return meta
