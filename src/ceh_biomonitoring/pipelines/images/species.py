"""The species step of the images pipeline, built so species models can be swapped as they improve.

Two ways to name moths (choose with --set species_approach=...):

  country model (default)  one model per country or region (e.g. moth-species-uk-v3), trained on that
                           country's species. Quick, but on real trap photos its top guess is often wrong.
  hierarchical             one global moth model (MAMBO v3: 12,632 species worldwide), then the steps below.
                           Much more accurate; slower; NON-COMMERCIAL use only (CC BY-NC-SA 4.0).

Every species model gives the same three things for each moth crop (the "interface"):
  - a score for every species it knows, adding up to 1, with scientific names (GBIF accepted names);
  - the outputs used for tracking (its species outputs, scaled to length 1, as before);
  - a fingerprint (embedding): numbers describing what the crop looks like, used by a reference bank.

After the model, the hierarchical approach (the same for any model):
  1. a species list, if given: by default reweighted (expected that month 1, on the list 0.5, not on it 0.01),
     so a species missing from the list can still win when the model is very sure;
  2. genus and family scores, by adding up the scores of their species;
  3. a reporting ladder: the species if its score is at least report_score (0.8), else the genus, else the
     family, else just "moth". This gives report_name, report_level, report_score and report_why (why it
     stopped there, in plain English).
A country pack (UKCEH's in-house packs, or one you build from your own expert labels) can add a reference
bank of expert-checked photos, a "new species?" check, per-species report levels and (optional, with
--set look_alikes=yes) look-alike groups: species the experts' photos show get mixed up, reported together
(e.g. "Hoplodrina octogenaria / Hoplodrina blanda") rather than dropped to the family.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).with_name("data")
LEVELS = ("species", "genus", "family", "moth")
APPROACHES = ("country", "hierarchical")
MAMBO_LIST_WEIGHTS = (1.0, 0.5, 0.01)      # the best setting for MAMBO in UKCEH's expert-checked tests (2026)


def approach(params: dict) -> str:
    v = str(params.get("species_approach") or "country").strip().lower().replace("-", "_")
    v = {"country_model": "country", "species_model": "country", "global": "hierarchical"}.get(v, v)
    if v not in APPROACHES:
        raise SystemExit(f"species_approach must be 'country' (one model per country, the default) or "
                         f"'hierarchical' (the global moth model and the steps after it); got '{v}'")
    return v


def list_settings(params: dict) -> tuple[str, tuple[float, float, float]]:
    """(species_list_action, species_list_weights). Left empty, they depend on the approach: remove and
    1,0.5,0.1 for country models (as before); reweight and 1,0.5,0.01 for the hierarchical approach."""
    from ...species_lists import list_action, list_weights
    hier = approach(params) == "hierarchical"
    action = list_action(params) if params.get("species_list_action") else ("reweight" if hier else "remove")
    weights = (list_weights(params) if params.get("species_list_weights")
               else (MAMBO_LIST_WEIGHTS if hier else (1.0, 0.5, 0.1)))
    return action, weights


def extra_views(params: dict) -> bool:
    """species_extra_views: auto (on for MAMBO), on, off. Extra views (test-time augmentation) look at each
    crop several times, slightly turned and padded, and average the answers: more accurate, about 3x slower."""
    v = str(params.get("species_extra_views") or "auto").strip().lower()
    if v in ("auto", "on", "yes", "true", "1"):
        return True
    if v in ("off", "no", "false", "0", "none"):
        return False
    raise SystemExit(f"species_extra_views must be auto, on or off (got '{v}')")


# ----------------------------------------------------------------------------- the tree


class Tree:
    """Genus and family of each species name, to add scores up the tree."""

    def __init__(self, genus: dict[str, str], family: dict[str, str]):
        self.genus, self.family = genus, family          # species name -> genus name; genus name -> family name

    def up(self, species: str) -> tuple[str, str]:
        species = str(species or "")
        g = self.genus.get(species) or (species.replace("_", " ").split()[0] if species.strip() else "")
        return g, self.family.get(g, "")


_MAMBO: dict = {}


def mambo_names() -> tuple[dict[str, str], dict[str, str]]:
    """(GBIF key -> name, GBIF key -> parent key) from MAMBO's names table. Synonyms get today's accepted name."""
    if not _MAMBO:
        t = pd.read_csv(Mambo.TABLE, dtype=str).fillna("")
        _MAMBO["name"] = {r.key: (r.accepted_name or r.name) for r in t.itertuples()}
        _MAMBO["parent"] = dict(zip(t["key"], t["parent_key"]))
        _MAMBO["rank"] = dict(zip(t["key"], t["rank"]))
    return _MAMBO["name"], _MAMBO["parent"]


def mambo_tree() -> Tree:
    """MAMBO's own tree (the genus and family each species was trained under)."""
    name_of, parent = mambo_names()
    rank = _MAMBO["rank"]
    genus = {name_of[k]: name_of.get(parent.get(k, ""), "") for k in name_of if rank[k] == "species"}
    family = {name_of[k]: name_of.get(parent.get(k, ""), "") for k in name_of if rank[k] == "genus"}
    return Tree(genus, family)


def country_tree(model: str, labels, cache_dir: Path | None) -> Tree:
    """Genus from each name; family from GBIF (asked once, kept in the model cache)."""
    genus = {s: s.replace("_", " ").split()[0] for s in labels if str(s).strip()}
    cache = Path(cache_dir) / "species-model-taxa" / f"{model}.json" if cache_dir else None
    fam = _gbif_family(sorted(set(genus.values())), cache) if cache else {}
    return Tree(genus, fam)


def tree_for(model: str, entry: dict, cache_dir: Path | None, labels=None) -> Tree:
    """The tree of a listed species model, without loading the model (labels: the country model's names)."""
    if entry.get("kind") == "mambo":
        return mambo_tree()
    return country_tree(model, labels or [], cache_dir)


def _gbif_family(genera: list[str], cache: Path) -> dict[str, str]:
    """Family of each genus (Lepidoptera), from GBIF's name matcher, kept in a cache file."""
    try:
        known = json.loads(cache.read_text()) if cache.exists() else {}
    except (OSError, ValueError):
        known = {}
    todo = [g for g in genera if g and g not in known]
    if todo:
        import requests
        from concurrent.futures import ThreadPoolExecutor

        def one(g):
            try:
                r = requests.get("https://api.gbif.org/v1/species/match", timeout=30,
                                 params={"name": g, "rank": "GENUS", "order": "Lepidoptera", "strict": "false"})
                return g, (r.json().get("family") or "") if r.ok else None
            except Exception:  # noqa: BLE001 - offline: no family, the ladder skips that step
                return g, None
        with ThreadPoolExecutor(8) as pool:
            for g, f in pool.map(one, todo):
                if f is not None:
                    known[g] = f
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(known, indent=0))
        except OSError:
            pass
    return {g: known.get(g, "") for g in genera}


# ----------------------------------------------------------------------------- the models


class SpeciesModel:
    """What every species model gives the pipeline. labels: one scientific name per score."""
    name: str = ""
    labels: list[str] = []
    tree: Tree
    fingerprint_size: int = 0

    def scores(self, crops, fingerprints: bool = False):
        """(probabilities, tracking vectors, fingerprints or None), one row per PIL crop."""
        raise NotImplementedError

    def provenance(self) -> dict:
        return {}


class CountryModel(SpeciesModel):
    """The regional ResNet-50 species models (AMI / AMBER): fingerprint = the 2,048 numbers before the last layer."""

    def __init__(self, name: str, weights, labels_json, device: str, cache_dir: Path | None = None):
        from . import nets
        self.name, self.device = name, device
        self.model, self.labels = nets.load_species(weights, labels_json, device)   # names as the model gives them
        self.fingerprint_size = 2048
        self._cache_dir = cache_dir
        self._tree = None

    @property
    def tree(self) -> Tree:
        if self._tree is None:
            self._tree = country_tree(self.name, self.labels, self._cache_dir)
        return self._tree

    def scores(self, crops, fingerprints: bool = False):
        import torch
        from . import nets
        batch = torch.stack([nets.CROP_TRANSFORM(c) for c in crops]).to(self.device)
        fp = None
        if fingerprints:
            with torch.no_grad():
                pooled = self.model.avgpool(self.model.backbone(batch)).flatten(1)
            fp = pooled.cpu().numpy().astype(np.float32)
        probs, track = nets.species_scores(self.model, batch)
        return probs, track, fp


class Mambo(SpeciesModel):
    """MAMBO v3 (Aarhus University): one model for 12,632 moth and butterfly species worldwide.
    Answers are GBIF keys, named here from the table in data/ (tools/build_mambo_taxa.py)."""

    TABLE = DATA / "mambo-v3-taxa.csv.gz"

    def __init__(self, name: str, entry: dict, device: str, cache_dir: Path | None, views: bool,
                 threads: int = 4, batch_size: int = 16):
        try:
            from mambo_deploy import Predictor
        except ImportError:
            raise SystemExit("MAMBO isn't installed. Run the installer again with images (or `cehbio update`); "
                             "it needs Python 3.12 or newer.") from None
        src = entry.get("source") or {}
        repo = src.get("huggingface", "asgersvenning/MAMBO-v3") if isinstance(src, dict) else "asgersvenning/MAMBO-v3"
        hf_cache = str(Path(cache_dir) / "huggingface") if cache_dir else None
        use_torch = str(device).startswith("cuda") and _has("mini_trainer")
        tta = entry.get("extra_views", "rotation30_pad25_3") if views else "none"
        self.name, self.views, self.tta = name, views, tta
        self.predictor = Predictor.from_pretrained(
            repo, revision=(src.get("revision") if isinstance(src, dict) else None), cache_dir=hf_cache,
            backend="torch" if use_torch else "onnx", device=device if use_torch else "cpu", tta=tta,
            embeddings=True, threads=max(int(threads), 1), batch_size=int(batch_size))
        keys = [str(k) for k in self.predictor.bundle.classes["labels"][0]]
        sel = getattr(self.predictor, "selected", None)
        name_of, _ = mambo_names()
        self.keys = keys if sel is None else [keys[i] for i in np.asarray(sel).ravel()]
        names = [name_of.get(k, f"GBIF {k}") for k in self.keys]
        # a few names appear under two keys: their scores are added together
        self.labels = list(dict.fromkeys(names))
        pos = {n: i for i, n in enumerate(self.labels)}
        self._merge = np.array([pos[n] for n in names])
        self.tree = mambo_tree()
        self.fingerprint_size = int(self.predictor.embedding_dim)
        self.meta = {}

    def scores(self, crops, fingerprints: bool = False):
        pred, emb = self.predictor.predict_with_embeddings(list(crops), topk=1)
        logits = np.asarray(pred.raw_logits[0], dtype=np.float64)
        self.meta = dict(pred.metadata)
        z = np.exp(logits - logits.max(1, keepdims=True))
        p = z / z.sum(1, keepdims=True)
        if len(self.labels) != p.shape[1]:
            merged = np.zeros((p.shape[0], len(self.labels)))
            np.add.at(merged.T, self._merge, p.T)
            p = merged
            logits = np.stack([np.bincount(self._merge, weights=row, minlength=len(self.labels)) for row in logits])
        norm = np.linalg.norm(logits, axis=1, keepdims=True)
        track = (logits / np.where(norm > 0, norm, 1)).astype(np.float32)
        return p.astype(np.float32), track, (np.asarray(emb, dtype=np.float32) if fingerprints else None)

    def provenance(self) -> dict:
        b = self.predictor.bundle.manifest
        return {"model_id": b.get("model_id"), "artifact_revision": b.get("artifact_revision"),
                "package_version": b.get("package_version"), "bundle_sha256": self.predictor.bundle.manifest_sha256,
                "extra_views": self.tta, "labels_table": self.TABLE.name}


def _has(module: str) -> bool:
    from importlib.util import find_spec
    return find_spec(module) is not None


def load(name: str, entry: dict, get, device: str, params: dict, cache_dir: Path | None) -> SpeciesModel:
    """The species model called `name` in models.yml. get(model, part) fetches a listed file."""
    if entry.get("kind") == "mambo":
        threads = int(params.get("species_threads") or 0) or _threads()
        return Mambo(name, entry, device, cache_dir, extra_views(params), threads, int(params.get("batch_size") or 16))
    return CountryModel(name, get(name, "weights"), get(name, "labels"), device, cache_dir)


def _threads() -> int:
    import os
    return int(os.environ.get("SLURM_CPUS_PER_TASK") or os.cpu_count() or 1)


# ----------------------------------------------------------------------------- after the model


def top_guesses(labels, probs: np.ndarray, vec, action: str, n: int) -> list[tuple[str, float]]:
    """The top n (name, score) after the species list (see species_lists.rank_by_vector)."""
    from ...species_lists import rank_by_vector
    return rank_by_vector(labels, probs, vec, action, n)


class Rules:
    """What a country pack says about each species: the most precise level it may be reported at, a short
    reason when that isn't species, and (only when look-alike groups are on) the look-alike group it is in."""

    def __init__(self, levels=None, default: str = "species", whys=None, groups=None, use_groups: bool = False):
        self.levels = dict(levels or {})
        self.default = default or "species"
        self.whys = dict(whys or {})
        self.groups = {sp: g for sp, g in (groups or {}).items() if g} if use_groups else {}
        self.members: dict[str, list[str]] = {}
        for sp, g in self.groups.items():
            self.members.setdefault(g, []).append(sp)

    def level(self, species: str) -> str:
        return self.levels.get(species) or self.default

    def why(self, species: str) -> str:
        if self.whys.get(species):
            return self.whys[species]
        if species in self.levels:
            return "the country pack holds it there"
        return "it has no expert-checked photos in the country pack"

    @classmethod
    def of(cls, levels) -> "Rules":
        """From a Rules, a dict of levels, a function giving a level, or None."""
        if isinstance(levels, Rules):
            return levels
        if callable(levels):
            r = cls()
            r.level = levels
            return r
        return cls(levels)


def _more_cautious(a: str, b: str) -> str:
    return LEVELS[max(LEVELS.index(a if a in LEVELS else "species"), LEVELS.index(b if b in LEVELS else "species"))]


def ladder(guesses: dict[str, float], tree: Tree, cut: float = 0.8, levels=None,
           cap: str = "species") -> tuple[str, str, float, str]:
    """(report_name, report_level, report_score, report_why) from scores that add up to (about) 1.
    Species if its score is at least cut, else (look-alike groups on) the top species and its look-alikes
    together, else the genus (its species' scores added up), else the family, else 'moth'. Keys are species
    names, or (from a reference bank) 'genus:X', 'family:X' or 'other:X' for crops the expert named only that
    far. levels (Rules, a dict or a function, from a country pack): the most precise level each species may be
    reported at. cap: the most precise level for this crop (e.g. family for a possible new species).
    report_why says, in plain English, why it stopped where it did."""
    if not guesses:
        return "", "", float("nan"), ""
    rules = Rules.of(levels)
    need = f"{cut:g}"
    why: list[str] = []
    if cap != "species":
        why.append(f"Possibly a species the country pack doesn't have, so named no further than {cap}.")
    total = sum(guesses.values()) or 1.0
    sp: dict[str, float] = {}
    g_sum: dict[str, float] = {}
    f_sum: dict[str, float] = {}
    for k, s in guesses.items():
        s = s / total
        if k.startswith("genus:"):
            g, f = k[6:], tree.family.get(k[6:], "")
        elif k.startswith("family:"):
            g, f = "", k[7:]
        elif k.startswith("other:"):
            continue
        else:
            sp[k] = s
            g, f = tree.up(k)
        if g:
            g_sum[g] = g_sum.get(g, 0.0) + s
        if f:
            f_sum[f] = f_sum.get(f, 0.0) + s
    def done(name, level, score, last):
        return name, level, round(score, 6) if score == score else score, " ".join(why + [last])

    allowed = cap
    if sp:
        best = max(sp, key=sp.get)
        own = rules.level(best) or "species"
        allowed = _more_cautious(own, cap)
        s = sp[best]
        if s >= cut and allowed == "species":
            return done(best, "species", s, f"{best} scored {s:.2f} (species needs {need}).")
        if s < cut:
            why.append(f"The top species, {best}, scored {s:.2f} (species needs {need}).")
        if own in LEVELS[1:] and LEVELS.index(own) >= LEVELS.index(cap if cap in LEVELS else "species"):
            why.append(f"The country pack names {best} no further than {own}: {rules.why(best)}.")
        grp = rules.groups.get(best) if cap == "species" else None
        if grp:
            gs = sum(sp.get(m, 0.0) for m in rules.members[grp])
            if gs >= cut:
                return done(grp, "group", gs, f"Together with its look-alikes ({grp}) it scored {gs:.2f}.")
            why.append(f"With its look-alikes ({grp}): {gs:.2f}.")
    if g_sum:
        g = max(g_sum, key=g_sum.get)
        if g_sum[g] >= cut and allowed in ("species", "genus"):
            return done(g, "genus", g_sum[g], f"The genus {g} scored {g_sum[g]:.2f}.")
        if allowed in ("species", "genus"):
            why.append(f"The top genus, {g}, scored {g_sum[g]:.2f}.")
    if f_sum:
        f = max(f_sum, key=f_sum.get)
        if f_sum[f] >= cut and allowed in ("species", "genus", "family"):
            return done(f, "family", f_sum[f], f"The family {f} scored {f_sum[f]:.2f}.")
        if allowed in ("species", "genus", "family"):
            why.append(f"The top family, {f}, scored {f_sum[f]:.2f}.")
    return done("moth", "moth", float("nan"), f"Nothing reached {need}, so just 'moth'.")


def report_score(params: dict) -> float:
    v = params.get("report_score")
    return 0.8 if v in (None, "") else float(v)


REPORT_COLUMNS = ["report_name", "report_level", "report_score", "report_why"]
TRACK_REPORT_COLUMNS = ["track_report_name", "track_report_level", "track_report_score", "track_report_why"]


def look_alikes(params: dict) -> bool:
    """Report look-alike groups from the country pack (off unless asked for)."""
    return str(params.get("look_alikes") or "no").strip().lower() in ("yes", "y", "true", "on", "1")


def write_fingerprints(path: Path, keys: list[tuple[str, str]], fps: list[np.ndarray], model: str) -> None:
    """Fingerprints (half precision, to save space) with the crop each belongs to, in working/."""
    if not fps:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.stack(fps).astype(np.float16)
    np.savez_compressed(path, fingerprints=arr, image_path=np.array([k[0] for k in keys]),
                        crop_status=np.array([k[1] for k in keys]), model=np.array(model))


def read_fingerprints(path: Path, dtype=np.float32) -> tuple[pd.DataFrame, np.ndarray, str]:
    """dtype=None keeps them as stored (half precision): half the memory, for big runs."""
    z = np.load(path, allow_pickle=False)
    fps = z["fingerprints"]
    return (pd.DataFrame({"image_path": z["image_path"], "crop_status": z["crop_status"]}),
            fps if dtype is None else fps.astype(dtype), str(z["model"]))


KEY = ["image_path", "crop_status"]


def run_tree(params: dict) -> Tree:
    """The tree of the species model a run used (from its settings), without loading the model."""
    from . import model_list, species_model_name
    from ... import modelstore
    from ...settings import Settings
    ml = model_list()
    name = species_model_name(params, ml)
    entry = ml["models"].get(name, {})
    settings = Settings.load()
    labels = None
    if entry.get("kind") != "mambo" and name:
        f = modelstore.fetch(settings, ml, name, "labels")
        labels = list(json.loads(Path(f).read_text(encoding="utf-8"))) if f else []
    return tree_for(name, entry, modelstore.cache_dir(settings), labels)


class Hierarchy:
    """The steps after the model for one run: the country pack (if any), the tree, the ladder settings."""

    def __init__(self, params: dict, model_name: str, views: str, tree: Tree):
        from . import packs
        self.cut = report_score(params)
        folder = packs.find(params.get("country_pack"), params.get("region"))
        self.pack = packs.load(folder) if folder else None
        if self.pack is not None and str(params.get("country_pack") or "auto").strip().lower() == "auto":
            try:                                       # found for the region: skip it, with a note, if it doesn't fit
                self.pack.check(model_name, views)
            except SystemExit as e:
                print(f"NOTE: not using the country pack. {e}", flush=True)
                self.pack = None
        self.rules = Rules()
        if self.pack is not None:
            self.pack.check(model_name, views)
            g, f = self.pack.tree_extra()
            tree = Tree({**tree.genus, **g}, {**tree.family, **f})
            use = look_alikes(params)
            self.rules = Rules(self.pack.levels, str(self.pack.meta.get("unlisted_level") or "species"),
                               self.pack.whys, self.pack.groups, use)
            if use and not self.pack.groups:
                print(f"NOTE: the country pack '{self.pack.name}' has no look-alike groups (it may be older than "
                      f"them: build it again with `cehbio pack build` to add them).", flush=True)
        elif look_alikes(params):
            print("NOTE: look-alike groups come from a country pack, and this run has none.", flush=True)
        self.tree = tree
        self.columns = REPORT_COLUMNS + (["possible_new_species"] if self.pack is not None else [])

    @classmethod
    def for_model(cls, params: dict, model: SpeciesModel) -> "Hierarchy":
        return cls(params, model.name, getattr(model, "tta", "none") or "none", model.tree)

    @classmethod
    def for_run(cls, params: dict) -> "Hierarchy":
        """For a finished run (cehbio apply-list), without loading the model."""
        from . import model_list, species_model_name
        ml = model_list()
        name = species_model_name(params, ml)
        entry = ml["models"].get(name, {})
        views = (entry.get("extra_views", "none") if entry.get("kind") == "mambo" and extra_views(params) else "none")
        return cls(params, name, views, run_tree(params))

    def describe(self) -> str:
        if self.pack is None:
            return "no country pack (no reference bank)"
        m = self.pack.meta
        groups = (f"; look-alike groups on ({len(self.rules.members)})" if self.rules.members else "")
        return (f"country pack '{self.pack.name}' ({m.get('photos', '?'):,} expert-checked photos, made "
                f"{m.get('made', '?')}){groups}")

    @property
    def species_list(self):
        return self.pack.species_list if self.pack is not None else None

    def levels(self, name: str) -> str:
        return self.rules.level(name)

    def bank(self, fps):
        """For a batch of fingerprints: (bank votes, nearest similarity, new-species flag, its score)."""
        from . import packs
        if self.pack is None or fps is None:
            return None
        votes, nearest = packs.bank_votes(self.pack, fps)
        flag, score = packs.new_species(self.pack, fps)
        return votes, nearest, flag, score

    def crop(self, after: dict, bank_votes: dict | None = None, flagged: bool = False):
        """(report_name, report_level, report_score, report_why, the scores the ladder used)."""
        from . import packs
        if self.pack is None:
            return (*ladder(after, self.tree, self.cut), after)
        if flagged:                     # maybe a species the bank lacks: the model's family at most
            return (*ladder(after, self.tree, self.cut, self.rules, cap="family"), after)
        used = packs.combine(bank_votes or {}, after, float(self.pack.setting("model_share")))
        return (*ladder(used, self.tree, self.cut, self.rules), used)


def add_track_reports(ready: pd.DataFrame, tracks: pd.DataFrame, scores: pd.DataFrame, tree: Tree, cut: float,
                      levels=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """track_report_name/level/score/why on every track and on its crops."""
    cols = TRACK_REPORT_COLUMNS
    ready = ready.drop(columns=[c for c in cols if c in ready])
    tracks = tracks.drop(columns=[c for c in cols if c in tracks])
    if "track_id" not in ready:
        return ready, tracks
    tr = track_reports(scores, ready, tree, cut, levels)
    tracks = tracks.merge(tr, on="track_id", how="left") if "track_id" in tracks else tracks
    ready = ready.merge(tr, on="track_id", how="left")
    return ready, tracks


def crop_reports(scores: pd.DataFrame, tree: Tree, cut: float, levels=None) -> pd.DataFrame:
    """KEY + report_name/level/score/why for each crop, from its guesses after the species list
    (long table: KEY, species, score)."""
    rows = []
    for key, g in scores.groupby(KEY, sort=False):
        rows.append((*key, *ladder(dict(zip(g["species"], g["score"].astype(float))), tree, cut, levels)))
    return pd.DataFrame(rows, columns=KEY + REPORT_COLUMNS)


def track_reports(scores: pd.DataFrame, tracks_of: pd.DataFrame, tree: Tree, cut: float,
                  levels=None) -> pd.DataFrame:
    """track_id + track_report_name/level/score/why: each species' scores averaged over the track's photos (as
    track_species does), then the same ladder. A track whose photos are mostly possible_new_species goes no
    further than family."""
    cols = ["track_id"] + TRACK_REPORT_COLUMNS
    s = scores.merge(tracks_of[KEY + ["track_id"]].dropna(subset=["track_id"]), on=KEY)
    if not len(s):
        return pd.DataFrame(columns=cols)
    photos = s.drop_duplicates(KEY).groupby("track_id").size()
    tot = s.groupby(["track_id", "species"])["score"].sum().reset_index()
    tot["score"] = tot["score"] / tot["track_id"].map(photos)
    new = (tracks_of.dropna(subset=["track_id"]).groupby("track_id")["possible_new_species"]
           .apply(lambda x: x.fillna(False).astype(bool).mean() > 0.5)
           if "possible_new_species" in tracks_of else pd.Series(dtype=bool))
    rows = []
    for tid, g in tot.groupby("track_id", sort=False):
        cap = "family" if bool(new.get(tid, False)) else "species"
        rows.append((tid, *ladder(dict(zip(g["species"], g["score"])), tree, cut, levels, cap)))
    return pd.DataFrame(rows, columns=cols)
