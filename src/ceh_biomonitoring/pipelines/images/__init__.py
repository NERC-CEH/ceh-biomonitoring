"""Images: moths and other insects in light-trap photos (AMI traps, LepiSense / AMI-mini).

THE MODELS ARE STILL IN DEVELOPMENT AND FAR FROM PERFECT. Treat every result as a suggestion and have
identifications checked by an expert before relying on them.

For each photo, in time order through each night:
  1. find insects            flat-bug detector; boxes below box_threshold are left out
  2. ignore known clutter    mask (e.g. a ring light) and your own filters (e.g. geckos)
  3. keep the best boxes     at most max_crops_per_image, by detector score (the rest are counted)
  4. moth or not             moth-vs-nonmoth-v1
  5. which order             insect-order-v2 (16 groups, e.g. Lepidoptera Macros, Coleoptera)
  6. which species           for moths / Lepidoptera only (top_n guesses), with either
                               - the region's species model (species_approach=country, the default), or
                               - the global moth model MAMBO v3 and the steps after it: species list,
                                 genus and family added up from the species, and a reporting ladder
                                 (species_approach=hierarchical; see species.py)
  7. tracking                each crop's best match in the previous photo; joined into tracks when
                             everything is combined (<deployment>_analysis_ready / _tracks)

The processing follows amber-inferences (AMI-system, MIT licence), so results match earlier UKCEH outputs.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, time, timedelta
from pathlib import Path

import pandas as pd

from ..base import ChunkResult, Pipeline, require

MODEL_LIST = Path(__file__).with_name("models.yml")
NOTICE = ("NOTE: the image models are still in development and far from perfect. Treat results as "
          "suggestions and have identifications checked by an expert.")


def model_list() -> dict:
    from ...modelstore import load_list
    return load_list(MODEL_LIST)


def latest(stage: str, region: str | None = None, models: dict | None = None) -> str:
    """The newest model (by release date) for a step, and for species, a region."""
    models = (models or model_list())["models"]
    hits = [(str(m.get("released", "")), n) for n, m in models.items()
            if m.get("stage") == stage and (region is None or m.get("region") == region)]
    if not hits:
        raise SystemExit(f"No {stage} model" + (f" for region '{region}'" if region else ""))
    return max(hits)[1]


def resolve(name: str, stage: str, models: dict | None = None) -> str:
    """'latest' (or empty) means the newest model for that step."""
    return latest(stage, models=models) if name in ("", "latest", None) else name


def tracking_method(params: dict) -> str:
    """simple (the default, as before) or careful (careful.py)."""
    v = str(params.get("tracking") or "simple").strip().lower()
    if v not in ("simple", "careful"):
        raise SystemExit(f"Unknown tracking '{v}': use simple or careful.")
    return v


def make_tracks(rows: pd.DataFrame, params: dict, ddir: Path, deployment: str):
    """Tracks by the chosen method: (analysis_ready rows, one row per track)."""
    from .tracking import build_tracks
    if tracking_method(params) != "careful":
        return build_tracks(rows, float(params.get("track_cost_threshold", 1.0)))
    from . import careful, relist
    from .species import read_fingerprints
    f = relist.join_fingerprints(ddir, deployment)
    if f is None:
        f = relist.guesses_file(ddir, deployment).with_name(f"{deployment}_fingerprints.npz")
    fps = {}
    if f.exists():
        k, a, _ = read_fingerprints(f, dtype=None)       # half precision, as stored: rows are views, not copies
        fps = {(Path(str(p)).name, c): v for p, c, v in zip(k["image_path"], k["crop_status"], a)}
        del k
    else:
        print("NOTE: no fingerprints for careful tracking (no species model ran): using place and size only.",
              flush=True)
    return careful.build_tracks(rows, fps, params)


def species_model_name(params: dict, models: dict | None = None) -> str:
    """The species model a run uses: named, else the global model for the hierarchical approach, else the
    region's model, else none."""
    from .species import approach
    if params.get("species_model"):
        return params["species_model"]
    if approach(params) == "hierarchical":
        return latest("species", "global", models)
    return species_model_for(params["region"], models) if params.get("region") else ""


def species_model_for(region: str, models: dict | None = None) -> str:
    models = models or model_list()
    region = region.strip().lower().replace("_", "-").replace(" ", "-")
    regions = sorted({m["region"] for m in models["models"].values()
                      if m.get("stage") == "species" and m.get("region") != "global"})
    if region not in regions:
        raise SystemExit(f"No species model for region '{region}'. Regions: {', '.join(regions)}")
    return latest("species", region, models)


def open_photo(path) -> tuple:
    """(RGB image, repaired). A photo whose file ends early (an SD card error, or the camera stopping
    mid-write) is read as far as it goes rather than set aside: repaired = True, and the missing part
    comes out grey. Anything else that can't be read still fails."""
    from PIL import Image, ImageFile
    try:
        with Image.open(path) as im:
            return im.convert("RGB"), False
    except OSError as e:
        if not any(s in str(e) for s in ("truncated", "broken data stream", "premature end")):
            raise
    ImageFile.LOAD_TRUNCATED_IMAGES = True
    try:
        with Image.open(path) as im:
            return im.convert("RGB"), True
    finally:
        ImageFile.LOAD_TRUNCATED_IMAGES = False


# ----------------------------------------------------------------------------- dates and nights


def image_datetime(key: str, device: dict | None = None, pattern: str | None = None) -> datetime | None:
    if device or pattern:
        from ... import devices
        dt = devices.parse_filename(key, device, pattern)["file_datetime"]
        if dt:
            return datetime.strptime(dt, "%Y-%m-%d %H:%M:%S")
    from ... import times                       # every layout the toolkit knows (AMI, AMI-mini, Mothbox ...)
    return times.from_name(Path(key).name)


def recording_session(dt: datetime | None) -> str:
    """The night a photo belongs to: photos before noon count as the previous night."""
    if dt is None:
        return ""
    return (dt - timedelta(days=1) if dt.time() < time(12, 0) else dt).strftime("%Y-%m-%d")


# ----------------------------------------------------------------------------- the pipeline

def no_compiler_fallback() -> None:
    """The insect detector (flat-bug) asks PyTorch to compile some of its steps, which needs a C++ compiler.
    Many cluster nodes (e.g. CPU-only ones) and most laptops have none, and then EVERY photo fails. Without one,
    switch compiling off: the same results, a little slower. Must run before torch is imported."""
    import shutil
    if os.environ.get("TORCHDYNAMO_DISABLE") or os.environ.get("TORCH_COMPILE_DISABLE"):
        return
    if any(shutil.which(c) for c in ("g++", "c++", "clang++", "cl")):
        return
    os.environ["TORCHDYNAMO_DISABLE"] = "1"
    os.environ["TORCH_COMPILE_DISABLE"] = "1"
    if not getattr(no_compiler_fallback, "_said", False):
        print("NOTE: no C++ compiler on this machine, so PyTorch won't compile the detector's steps "
              "(same results, a little slower).", flush=True)
        no_compiler_fallback._said = True

class Images(Pipeline):
    name = "images"
    title = "Moths and other insects in light-trap images (AMI, LepiSense)"
    extra = "images"
    data_type = "snapshot_images"
    extensions = (".jpg", ".jpeg")
    key_field = "image_keys"
    media = ("images",)
    needs_gpu = True
    files_per_chunk = 3000
    defaults = {
        "region": "",                  # species model for this region, e.g. uk, thailand (cehbio models)
        "species_model": "",           # or name a species model exactly
        "species_approach": "country", # country = the region's species model; hierarchical = the global moth
                                       # model (MAMBO v3, non-commercial) + species list, genus/family, ladder
        "species_extra_views": "auto", # hierarchical: look at each crop several times and average (more
                                       # accurate, about 3x slower); off for slow laptops
        "report_score": 0.8,           # hierarchical: report the species at this score or more, else the
                                       # genus, else the family, else just "moth"
        "country_pack": "auto",        # hierarchical: a country pack (reference bank of expert-checked photos,
                                       # "new species?" check, report levels): auto = one installed for the
                                       # region, if any; none; a pack name; or a folder (cehbio pack build)
        "look_alikes": "no",           # hierarchical, with a country pack: yes = report species the experts'
                                       # photos show get mixed up as a group ("A / B") instead of the family
        "detector": "latest",          # latest = the newest model for each step (cehbio models)
        "binary_model": "latest",
        "order_model": "latest",
        "order_input": "native",       # native = as the order model was trained (128 px, 0-1);
                                       # amber-300 = as amber-inferences did, to compare with old results
        "box_threshold": 0.2,          # detector score below this: not an insect
        "detector_score_threshold": None,  # flat-bug's own cut-off (its default 0.2); lower finds fainter insects
        "detector_min_size": None,     # smallest insect flat-bug reports, in pixels (its default 32)
        "enhance_contrast": False,     # boost contrast for detection only (pale insects on a white sheet)
        "detector_precision": "float32",  # float32 (best) or float16 (faster on a GPU, may miss faint insects)
        "max_crops_per_image": 100,    # keep the best boxes per photo (the rest are counted)
        "top_n": 5,                    # species guesses per crop
        "keep_guesses": 50,            # also keep this many of the model's own guesses per crop, before any
                                       # list, in working/: so `cehbio apply-list` can change the list later
        "species_list": "",            # CSV with a 'species' column (see species_lists.py)
        "species_list_action": "",     # remove = guesses only from the list; reweight = weight the scores.
                                       # Empty: remove for country models, reweight for hierarchical
        "species_list_weights": "",    # reweight: expected that month, on the list, not on the list.
                                       # Empty: 1,0.5,0.1 for country models, 1,0.5,0.01 for hierarchical
        "species_list_unlikely": "flag",  # species marked unlikely that month: flag (top guess) | remove
        "species_sure_score": None,    # a score from your expert checks: adds species_sure (True when the top score is at least
                                       # this) and track_species_sure. Below it: check, or report genus/family
        "mask": "",                    # black-and-white image: black = ignore (see cehbio mask)
        "mask_overlap": 0.5,           # ignore a box when this much of it is in the black area
        "mask_site": "",               # for a masks.json with several sites: which one (default: by folder)
        "ring_light": "",              # auto = find the ring light in each night's photos (LepiSense, AMI-mini),
                                       # or a <deployment>_ring_light.json to use; "" = off (see ringlight.py)
        "ring_light_action": "remove", # remove boxes on the ring, or flag them (kept, with masked_as)
        "filters": "",                 # YAML file(s) of your own rules (see docs/images.md)
        "save_crops": False,           # also save each crop as a .jpg
        "save_outlines": False,        # each insect's outline + area, length, width (for biomass)
        "save_overlays": False,        # flat-bug's overlay image of each photo (outlines drawn on it)
        "pixels_per_mm": None,         # camera scale: also give outline sizes in mm / mm²
        "tracking": "simple",          # simple = as before (best match in the photo just before);
                                       # careful = one-to-one, allows missed photos, never joins a moth that
                                       # flew off and came back (flags it: possible_same_as), says why
        "track_cost_threshold": 1.0,   # simple: link crops between photos at or below this cost
        "tracking_max_missed": 2,      # careful: photos an insect can be missed in and keep its track
        "tracking_max_move": 1.0,      # careful: how far (body lengths) an insect can move between photos
        "batch_size": 64,
        "device": "auto",              # auto | cuda | cpu
        "deployment_name": "", "lat": None, "lon": None,
    }

    def check_installed(self) -> None:
        for mod in ("torch", "torchvision", "timm", "flat_bug", "PIL", "cv2"):
            require(mod, self.extra)

    # ---------------------------------------------------------------- chunking by night
    def group_files(self, keys, device=None, timestamp_pattern=None):
        nights: dict[str, list[tuple]] = {}
        for k in keys:
            dt = image_datetime(k, device, timestamp_pattern)
            nights.setdefault(recording_session(dt) or "~undated", []).append((dt or datetime.max, Path(k).name, k))
        return [[k for *_, k in sorted(v)] for _, v in sorted(nights.items())]

    # ---------------------------------------------------------------- models
    _loaded: dict = {}

    def _models(self, params: dict):
        no_compiler_fallback()
        import torch
        from ... import modelstore
        from ...settings import Settings
        from . import nets

        dev = params.get("device", "auto")
        dev = ("cuda" if torch.cuda.is_available() else "cpu") if dev == "auto" else dev
        if dev == "cuda":
            dev = "cuda:0"      # flat-bug compares device names exactly
        ml = model_list()
        det_name = resolve(params.get("detector"), "detector", ml)
        bin_name = resolve(params.get("binary_model"), "binary", ml)
        ord_name = resolve(params.get("order_model"), "order", ml)
        from . import species as SP
        species = species_model_name(params, ml)
        key = (dev, det_name, bin_name, ord_name, species, params.get("detector_score_threshold"),
               params.get("detector_min_size"), params.get("detector_precision"),
               SP.extra_views(params), params.get("species_threads"))
        if self._loaded.get("key") == key:
            return self._loaded
        settings = Settings.load()
        get = lambda m, part: modelstore.fetch(settings, ml, m, part)  # noqa: E731
        print(f"Loading models on {dev}: {det_name}, {bin_name}, {ord_name}, {species or 'no species model'}",
              flush=True)
        loaded = {"key": key, "device": dev}
        fb_default = nets.flatbug_default_model()
        if fb_default not in {f["name"] for m in ml["models"].values() for f in m["files"].values()}:
            print(f"NOTE: the installed flat-bug offers a newer detector ({fb_default}) than this model list. "
                  f"Run `cehbio update` to get the newest model list.", flush=True)
        loaded["detector"] = nets.load_flatbug(get(det_name, "weights"), dev, params.get("detector_score_threshold"),
                                               params.get("detector_min_size"),
                                               params.get("detector_precision") or "float32")
        loaded["binary"], loaded["binary_labels"], loaded["binary_transform"] = nets.load_binary(
            get(bin_name, "weights"), get(bin_name, "labels"), dev, ml["models"][bin_name].get("kind", ""))
        loaded["order"], loaded["order_labels"], loaded["order_table"] = nets.load_order(
            get(ord_name, "weights"), get(ord_name, "labels"), dev)
        if species and species not in ml["models"]:
            raise SystemExit(f"Unknown species model '{species}'. See: cehbio models")
        entry = ml["models"][species] if species else {}
        if entry.get("licence", "").lower().find("non-commercial") >= 0 and entry.get("kind") == "mambo":
            print(f"NOTE: {entry.get('title', species)} is licensed {entry['licence']}: NON-COMMERCIAL use only.",
                  flush=True)
        loaded["species"] = SP.load(species, entry, get, dev, params, modelstore.cache_dir(settings)) if species else None
        loaded["species_labels"] = loaded["species"].labels if species else []
        loaded["provenance"] = {
            "detector": modelstore.describe(ml, det_name),
            "binary": modelstore.describe(ml, bin_name),
            "order": modelstore.describe(ml, ord_name),
            "species": ({**modelstore.describe(ml, species), **loaded["species"].provenance()} if species else None),
            "device": dev,
        }
        if not species:
            print("No species model chosen (--set region=uk, thailand, ...): species columns will be empty.")
        Images._loaded = loaded
        return loaded

    # ---------------------------------------------------------------- the ring light, night by night
    @staticmethod
    def _ring_lights(params, ordered, device_profile, pattern):
        """(rings by night, preview tiles, best box counts, nights to preview) for this part's photos."""
        import numpy as np
        from . import ringlight as RL
        spec = str(params.get("ring_light") or "").strip()
        if not spec:
            return {}, {}, {}, set()
        by_night: dict = {}
        for key, path in ordered:
            by_night.setdefault(recording_session(image_datetime(key, device_profile, pattern)), []).append(path)
        nights = sorted(by_night)
        if spec.lower() == "auto":
            rings = {}
            for n, paths in by_night.items():
                pick = [paths[i] for i in np.linspace(0, len(paths) - 1, min(RL.PHOTOS_PER_NIGHT, len(paths)))
                        .round().astype(int)]
                ims = []
                for p in dict.fromkeys(pick):
                    try:
                        ims.append(open_photo(p)[0])
                    except Exception:  # noqa: BLE001 - an unreadable photo just isn't used
                        pass
                r = RL.night_ring(ims)
                if r:
                    rings[n] = r
            n_found = len(rings)
            rings = RL.fill(rings, nights)
            print(f"Ring light: found in the photos on {n_found} of {len(nights)} nights"
                  + ("" if n_found == len(nights) else "; the others use the nearest night's")
                  + ("" if rings else ". Not found at all here: nothing is masked for these nights"), flush=True)
        else:
            rings = RL.load(spec)
            print(f"Ring light: from {spec}", flush=True)
        preview, last = set(), None                   # the first night, and each night the ring moved
        for n in nights:
            r = RL.for_night(rings, n)
            if r and (last is None or abs(r["x"] - last["x"]) + abs(r["y"] - last["y"]) > 0.13 * r["r"]):
                preview.add(n)
                last = r
        return rings, {}, {}, preview

    # ---------------------------------------------------------------- one chunk
    def process(self, files, chunk, params, workdir):
        no_compiler_fallback()
        import cv2
        import numpy as np
        import torch
        from PIL import Image

        from . import filters as F
        from . import nets, outline, tracking
        from . import ringlight as RL
        from ... import devices

        print(NOTICE, flush=True)
        M = self._models(params)
        dev, top_n = M["device"], int(params["top_n"])
        device_profile = devices.get(chunk["device"]) if chunk.get("device") else None
        pattern = chunk.get("timestamp_pattern")
        mask = F.load_mask(params.get("mask"), params["mask_overlap"], params.get("mask_site")
                           or chunk.get("deployment_id"))
        rules = F.load_rules(params.get("filters"))
        thr, cap, bs = float(params["box_threshold"]), int(params["max_crops_per_image"]), int(params["batch_size"])
        from ...species_lists import SpeciesList, keep_unlikely, list_vector, norm, rank_by_vector
        from . import species as SP
        hier = SP.approach(params) == "hierarchical"
        want_fp = hier or tracking_method(params) == "careful"     # careful tracking uses any model's fingerprint
        slist, list_vecs = None, {}
        action, weights = SP.list_settings(params)
        after_rows, fp_keys, fps, used_rows, bank_rows = [], [], [], [], []
        n_keep = max(int(params.get("keep_guesses") or 0), 0)
        guesses: list[dict] = []
        HY = SP.Hierarchy.for_model(params, M["species"]) if hier and M["species"] is not None else None
        list_file = params.get("species_list") or (HY.species_list if HY else None)
        if HY is not None:
            print(f"Hierarchical: {M['species'].name}, {HY.describe()}; report at species from a score of {HY.cut:g}",
                  flush=True)
            if list_file and not params.get("species_list"):
                print("Species list: the country pack's", flush=True)
            elif not list_file:
                print("TIP: give a species list (--set species_list=...): without one, species from anywhere in the "
                      "world can be named.", flush=True)
        if list_file and M["species"] is not None:
            slist = SpeciesList(list_file)
            with_unlikely = keep_unlikely(params)
            label_names = [norm(lab) for lab in M["species_labels"]]
            how = ("reweighted: " + "/".join(f"{w:g}" for w in weights) + " for expected that month / on the list"
                   " / not on the list" if action == "reweight" else "only species on the list")
            print(f"Species list: {slist.describe()} ({how})", flush=True)

        def list_vec(month):
            if slist is None:
                return None
            m = month if slist.monthly else None
            if m not in list_vecs:
                list_vecs[m] = list_vector(label_names, slist, m, action, with_unlikely, weights)
            return list_vecs[m]
        crop_dir = workdir / "keep" / "crops"
        overlay_dir = workdir / "keep" / "overlays"
        if params.get("save_overlays"):
            overlay_dir.mkdir(parents=True, exist_ok=True)
        want_outlines, ppm = bool(params.get("save_outlines")), params.get("pixels_per_mm")
        species_cols = ([f"regional_species_rank_{i + 1}_name" for i in range(top_n)]
                        + [f"regional_species_rank_{i + 1}_confidence" for i in range(top_n)])
        report_cols = HY.columns if HY is not None else []
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        fixed = {"bucket_name": chunk.get("bucket_code", ""), "deployment_name": params.get("deployment_name") or "",
                 "deployment_id": chunk.get("deployment_id", ""), "latitude": params.get("lat"),
                 "longitude": params.get("lon"), "analysis_datetime": now}

        ordered = sorted(files, key=lambda kp: (image_datetime(kp[0], device_profile, pattern) or datetime.max,
                                                Path(kp[0]).name))
        rings, ring_tiles, ring_best, preview_nights = self._ring_lights(params, ordered, device_profile, pattern)
        ring_flag = str(params.get("ring_light_action", "remove")) == "flag"
        rows, none, failed = [], [], []
        previous, previous_name = [], None
        if str(dev).startswith("cpu"):
            print("Detecting insects on the CPU: this can take a minute or more per photo.", flush=True)
        for n_done, (key, path) in enumerate(ordered, start=1):
            started = datetime.now()
            dt = image_datetime(key, device_profile, pattern)
            meta = {"source_key": key, "filename": Path(key).name, "image_path": key,
                    "image_datetime": dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "",
                    "recording_session": recording_session(dt)}
            try:
                image, repaired = open_photo(path)
                det_input = path
                if repaired:                                   # the detector reads the file: give it a whole one
                    det_input = Path(path).with_name("_repaired_" + Path(path).name)
                    image.save(det_input, quality=95)
                    print(f"[note] {Path(key).name}: the end of the photo file is missing; read what was there "
                          f"(marked photo_repaired)", flush=True)
                meta["photo_repaired"] = repaired
                if params.get("enhance_contrast"):
                    enhanced = nets.enhance(det_input, Path(path).with_name("_enhanced_" + Path(path).name))
                    if det_input != path:
                        Path(det_input).unlink(missing_ok=True)
                    det_input = enhanced
                overlay = overlay_dir / f"{Path(key).stem}_overlay.jpg" if params.get("save_overlays") else None
                try:
                    boxes = nets.detect_flatbug(M["detector"], det_input, overlay)
                except Exception as first:  # noqa: BLE001 - the detector is stricter than PIL: retry a clean copy
                    clean = Path(path).with_name("_resaved_" + Path(path).name)
                    image.save(clean, quality=95)
                    try:
                        boxes = nets.detect_flatbug(M["detector"], clean, overlay)
                        print(f"[note] {Path(key).name}: detector could not read it ({first}); used a re-saved copy")
                    finally:
                        clean.unlink(missing_ok=True)
                if det_input != path:
                    Path(det_input).unlink(missing_ok=True)
                if n_done <= 5 or n_done % 50 == 0 or n_done == len(ordered):
                    secs = (datetime.now() - started).total_seconds()
                    print(f"  photo {n_done}/{len(ordered)}: {Path(key).name}, {len(boxes)} boxes ({secs:.0f} s)",
                          flush=True)
            except Exception as e:  # noqa: BLE001
                failed.append({**{k: meta[k] for k in ("source_key", "filename", "image_datetime")},
                               "status": "failed", "error": f"{type(e).__name__}: {e}"})
                previous, previous_name = [], None
                continue
            W, H = image.size
            blur = float(cv2.Laplacian(np.array(image), cv2.CV_64F).var())

            # 1-3: threshold, mask, detection-stage filters, cap
            photo_mask = mask.for_photo(key) if isinstance(mask, F.SiteMasks) else mask
            kept, n_masked, n_removed, n_ring, on_ring = [], 0, 0, 0, []
            ring = RL.for_night(rings, meta["recording_session"]) if rings else None
            for i, (x0, y0, x1, y1, score, label, poly) in enumerate(boxes):
                if score < thr:
                    continue
                crop = {"crop_status": f"crop_{i + 1}", "x_min": x0, "y_min": y0, "x_max": x1, "y_max": y1,
                        "box_score": score, "box_label": label, "filename": meta["filename"]}
                if want_outlines:
                    crop.update(outline.columns(poly, ppm) if poly else {})
                if photo_mask is not None and photo_mask.ignored((x0, y0, x1, y1), W, H):
                    n_masked += 1
                    continue
                on = RL.part((x0, y0, x1, y1), ring) if ring else None
                if on:
                    n_ring += 1
                    on_ring.append((x0, y0, x1, y1))
                    if not ring_flag:
                        continue
                    crop["masked_as"] = on
                remove, names = F.apply(rules, "detection", crop, W, H)
                if remove:
                    n_removed += 1
                    continue
                crop["filters"] = names
                kept.append(crop)
            n_over = max(0, len(kept) - cap)
            if n_over:
                keep_idx = sorted(sorted(range(len(kept)), key=lambda j: -kept[j]["box_score"])[:cap])
                kept = [kept[j] for j in keep_idx]
            counts = {"n_boxes_detected": len(boxes), "n_boxes_masked": n_masked, "n_boxes_ring_light": n_ring,
                      "n_boxes_removed_by_filters": n_removed, "n_boxes_over_cap": n_over}
            night = meta["recording_session"]
            rank = (bool(on_ring), len(boxes))           # a busy photo that shows what's removed
            if night in preview_nights and rank > ring_best.get(night, (False, -1)):
                ring_best[night] = rank
                ring_tiles[night] = RL.tile(image, ring, [(c["x_min"], c["y_min"], c["x_max"], c["y_max"])
                                                          for c in kept if not c.get("masked_as")], on_ring,
                                            f"{chunk.get('deployment_id', '')} night {night}: "
                                            f"{len(on_ring)} on the ring, {len(kept)} kept")

            # 4-6: classify in batches
            current = []
            if kept:
                pil_crops = [image.crop((c["x_min"], c["y_min"], c["x_max"], c["y_max"])) for c in kept]
                tensors = torch.stack([nets.CROP_TRANSFORM(p) for p in pil_crops])
                btf = M["binary_transform"]
                bin_tensors = torch.stack([btf(p) for p in pil_crops]) if btf else tensors
                ord_tensors = (tensors if params.get("order_input") == "amber-300"
                               else torch.stack([nets.order_transform(p) for p in pil_crops]))
                for s in range(0, len(kept), bs):
                    batch = tensors[s:s + bs].to(dev)
                    pb = nets.classify(M["binary"], bin_tensors[s:s + bs].to(dev))
                    po = nets.order_scores(M["order"], ord_tensors[s:s + bs].to(dev), M["order_table"])
                    for j in range(len(batch)):
                        c = kept[s + j]
                        c["class_name"] = M["binary_labels"][int(pb[j].argmax())]
                        c["class_confidence"] = float(pb[j].max())
                        c.update(po[j])
                    if M["species"] is not None:
                        want = [j for j in range(len(batch)) if kept[s + j]["class_name"] == "moth"
                                or "Lepidoptera" in kept[s + j]["order_name"]]
                        if want:
                            probs, emb, fp = M["species"].scores([pil_crops[s + j] for j in want], fingerprints=want_fp)
                            for w_i, j in enumerate(want):
                                labels = M["species_labels"]
                                vec = list_vec(dt.month if dt else None)
                                top = rank_by_vector(labels, probs[w_i], vec, action, top_n)
                                top += [(None, None)] * (top_n - len(top))
                                kept[s + j]["_species"] = [n for n, _ in top] + [v for _, v in top]
                                kept[s + j]["_embedding"] = emb[w_i]
                                if fp is not None:
                                    kept[s + j]["_fp"] = fp[w_i]
                                if hier:          # the guesses after the list, for the ladder and the bank
                                    kept[s + j]["_after"] = rank_by_vector(labels, probs[w_i], vec, action, 50)
                            bk = HY.bank(fp) if HY is not None else None
                            if bk is not None:
                                for w_i, j in enumerate(want):
                                    kept[s + j]["_bank"] = (bk[0][w_i], float(bk[1][w_i]), bool(bk[2][w_i]),
                                                            float(bk[3][w_i]))
                                if n_keep:
                                    own = np.argsort(-probs[w_i], kind="stable")[:n_keep]
                                    kept[s + j]["_guesses"] = [(labels[g], float(probs[w_i][g])) for g in own]
                for c, pc in zip(kept, pil_crops):
                    names = c.pop("filters")
                    own_guesses = c.pop("_guesses", None)
                    after, fp_one, bank_one = c.pop("_after", None), c.pop("_fp", None), c.pop("_bank", None)
                    sp = c.pop("_species", [None] * top_n * 2)     # not a moth: no species guesses
                    c.update(dict(zip(species_cols, sp)))
                    if slist is not None:
                        c["rank_1_unlikely_this_month"] = bool(sp[0]) and norm(sp[0]) in slist.unlikely(
                            dt.month if dt else None)
                    rm_o, n_o = F.apply(rules, "order", c, W, H)
                    rm_s, n_s = F.apply(rules, "species", c, W, H) if M["species"] is not None else (False, [])
                    if rm_o or rm_s:
                        counts["n_boxes_removed_by_filters"] += 1
                        continue
                    c["filters"] = ";".join(names + n_o + n_s)
                    if report_cols:
                        c.update(dict.fromkeys(report_cols))
                        if after:
                            votes, nearest, flagged, nscore = bank_one or ({}, None, False, None)
                            *rep, used = HY.crop(dict(after), votes, flagged)
                            c.update(dict(zip(SP.REPORT_COLUMNS, rep)))
                            ck = {"image_path": key, "crop_status": c["crop_status"]}
                            if HY.pack is not None:
                                c["possible_new_species"] = flagged
                                bank_rows.extend({**ck, "label": lab, "share": v, "nearest_similarity": nearest,
                                                  "new_species_score": nscore, "possible_new_species": flagged}
                                                 for lab, v in (votes or {"": 0.0}).items())
                            after_rows.extend({**ck, "rank": r + 1, "species": g, "score": v}
                                              for r, (g, v) in enumerate(after))
                            used_rows.extend({**ck, "species": g, "score": v} for g, v in used.items())
                    if fp_one is not None:
                        fp_keys.append((key, c["crop_status"]))
                        fps.append(fp_one)
                    if own_guesses:
                        guesses.extend({"image_path": key, "crop_status": c["crop_status"], "rank": r + 1,
                                        "species": g, "score": v} for r, (g, v) in enumerate(own_guesses))
                    c["crop_bluriness"] = float(cv2.Laplacian(np.array(pc), cv2.CV_64F).var())
                    c["crop_area"] = (c["x_max"] - c["x_min"]) * (c["y_max"] - c["y_min"])
                    c["cropped_image_path"] = ""
                    if params.get("save_crops"):
                        crop_dir.mkdir(parents=True, exist_ok=True)
                        out = crop_dir / f"{Path(key).stem}_{c['crop_status']}.jpg"
                        pc.save(out)
                        c["cropped_image_path"] = f"crops/{out.name}"
                    current.append(c)

            # 7: best match in the previous photo
            for_tracking = []
            for c in current:
                emb = c.pop("_embedding", None)
                box = [c["x_min"], c["y_min"], c["x_max"], c["y_max"]]
                me = {"embedding": emb, "box": box, "image_size": (W, H), "crop": c["crop_status"]} if emb is not None else None
                c.update(tracking.best_match(previous, previous_name, me, c["crop_status"]))
                if me is not None:
                    for_tracking.append(me)
                rows.append({**meta, **fixed, "image_bluriness": blur, **c, **counts})
            previous, previous_name = for_tracking, meta["filename"]
            if not current:
                none.append({"source_key": key, "filename": meta["filename"], "status": "no_detections",
                             "image_datetime": meta["image_datetime"], "recording_session": meta["recording_session"],
                             "image_bluriness": blur, "photo_repaired": meta["photo_repaired"], **counts})

        cols = (["source_key", "filename", "image_path", "image_datetime", "bucket_name", "deployment_name",
                 "deployment_id", "latitude", "longitude", "analysis_datetime", "recording_session", "image_bluriness",
                 "crop_status", "crop_bluriness", "crop_area", "cropped_image_path", "box_score", "box_label",
                 "x_min", "y_min", "x_max", "y_max", "class_name", "class_confidence", "order_name",
                 "order_confidence", "order_score", "order_sure"] + species_cols + report_cols + tracking.MATCH_COLUMNS
                + ["filters", "n_boxes_detected", "n_boxes_masked", "n_boxes_ring_light", "n_boxes_removed_by_filters",
                   "n_boxes_over_cap", "photo_repaired"] + (["masked_as"] if ring_flag else [])
                + (["outline_area_px", "outline_length_px", "outline_width_px"]
                   + (["outline_area_mm2", "outline_length_mm", "outline_width_mm"] if ppm else []) + ["outline"]
                   if want_outlines else []))
        det = pd.DataFrame(rows, columns=cols)
        prov = {**M["provenance"], "box_threshold": thr, "max_crops_per_image": cap,
                "detector_settings": {k: params.get(k) for k in ("detector_score_threshold", "detector_min_size",
                                                                  "enhance_contrast", "detector_precision")},
                "order_input": params.get("order_input"),
                "species_list": str(list_file) if list_file else None,
                "species_list_action": action if list_file else None,
                "species_list_weights": list(weights) if list_file and action == "reweight" else None,
                **({"species_approach": "hierarchical", "report_score": HY.cut,
                    "look_alikes": bool(HY.rules.members),
                    "country_pack": ({"name": HY.pack.name, "folder": str(HY.pack.folder), "made": HY.pack.meta.get("made"),
                                      "photos": HY.pack.meta.get("photos")} if HY.pack is not None else None)}
                   if HY is not None else {}),
                "mask": getattr(mask, "path", None), "n_filters": len(rules), "notice": NOTICE,
                "ring_light": params.get("ring_light") or None}
        if guesses:
            gdir = workdir / "keep"
            gdir.mkdir(parents=True, exist_ok=True)
            g = pd.DataFrame(guesses)
            g["rank"] = g["rank"].astype("int16")
            g["score"] = g["score"].astype("float32")
            g.to_parquet(gdir / "species_guesses.parquet", index=False)
        if after_rows:
            gdir = workdir / "keep"
            gdir.mkdir(parents=True, exist_ok=True)
            a = pd.DataFrame(after_rows)
            a["rank"] = a["rank"].astype("int16")
            a["score"] = a["score"].astype("float32")
            a.to_parquet(gdir / "species_scores.parquet", index=False)
            u = pd.DataFrame(used_rows)
            u["score"] = u["score"].astype("float32")
            u.to_parquet(gdir / "report_votes.parquet", index=False)
            if bank_rows:
                pd.DataFrame(bank_rows).to_parquet(gdir / "bank_votes.parquet", index=False)
        if fps:
            SP.write_fingerprints(workdir / "keep" / "fingerprints.npz", fp_keys, fps, M["species"].name)
        if rings:
            keep = workdir / "keep" / "ring_light"
            keep.mkdir(parents=True, exist_ok=True)
            nights_here = {meta_n for meta_n in (recording_session(image_datetime(k, device_profile, pattern))
                                                 for k, _ in ordered)}
            (keep / "rings.json").write_text(json.dumps({n: r for n, r in rings.items() if n in nights_here},
                                                        indent=1))
            for n, im in ring_tiles.items():
                im.save(keep / f"{n or 'unknown'}.jpg", quality=80)
        try:
            from importlib.metadata import version
            prov["packages"] = {p: version(p) for p in ("torch", "torchvision", "timm", "flat-bug")}
        except Exception:  # noqa: BLE001
            pass
        return ChunkResult(det, none, failed, prov)

    # ---------------------------------------------------------------- after combining: tracks
    def after_combine(self, ddir, deployment, detections, files, params):
        from .tracking import NO_DETECTION, with_empty_photos
        rows = with_empty_photos(detections, files)
        if not len(rows):
            return {}
        ready, tracks = make_tracks(rows, params, Path(ddir), deployment)
        how = ready.attrs.get("tracking") or {"method": "simple",
                                             "track_cost_threshold": float(params.get("track_cost_threshold", 1.0))}
        from . import relist, tracking
        from . import species as SP
        ready, tracks = tracking.add_sure(ready, tracks, params.get("species_sure_score"))
        relist.join_guesses(Path(ddir), deployment)
        if SP.approach(params) == "hierarchical" and "report_name" in ready:
            relist.join_parts(Path(ddir), deployment, "species_scores.parquet")
            relist.join_parts(Path(ddir), deployment, "bank_votes.parquet", unique=False)
            used = relist.join_parts(Path(ddir), deployment, "report_votes.parquet", unique=False)
            relist.join_fingerprints(Path(ddir), deployment)
            if used is not None:
                H = SP.Hierarchy.for_run(params)
                ready, tracks = SP.add_track_reports(ready, tracks, pd.read_parquet(used), H.tree, H.cut, H.rules)
        ready.to_parquet(ddir / f"{deployment}_analysis_ready.parquet", index=False)
        tracks.to_parquet(ddir / f"{deployment}_tracks.parquet", index=False)
        n_crops = int((ready["crop_status"] != NO_DETECTION).sum())
        from . import ringlight
        return {"n_crops": n_crops, "n_tracks": int(len(tracks)),
                "n_single_image_tracks": int(tracks["is_single_image_track"].sum()) if len(tracks) else 0,
                "tracking": how,
                "outputs": [f"{deployment}_analysis_ready.parquet", f"{deployment}_tracks.parquet"],
                **ringlight.after_combine(Path(ddir), deployment), "notice": NOTICE}
