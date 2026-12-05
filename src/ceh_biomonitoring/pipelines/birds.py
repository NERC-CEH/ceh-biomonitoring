"""Birds: BirdNET or Perch on audible recordings. Choose with  model: birdnet | perch.

Licences (matter for commercial projects):
  BirdNET weights and its location filter: CC BY-NC-SA 4.0, NON-COMMERCIAL use only.
  Perch v2: Apache 2.0, fine for commercial use.

BirdNET  the official BirdNET-Analyzer, with its own optional location/week filter.
Perch    Google's Perch v2: 5 s windows at 32 kHz. By default each window's top species and score
         are reported with no cut-off: choose a threshold for your own sites and check it against
         recordings you have listened to. Scores can be saved so you can re-threshold later
         without re-running the model.

Species list (both models): species on it are reported as usual. Species NOT on it are flagged by default
(in_species_list = False), not removed: reports and site lists leave them out unless an expert confirms
them, so a real rare visitor can still come to light. species_list_action=remove drops them instead.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd

from .base import ChunkResult, Pipeline, require

BIRDNET_COLUMNS = ["source_key", "filename", "start_time", "end_time", "species_name", "common_name", "confidence"]
PERCH_COLUMNS = ["source_key", "filename", "start_time", "end_time", "species_name", "logit"]


PERCH_GPU = "google/bird-vocalization-classifier/tensorFlow2/perch_v2"
PERCH_CPU = "google/bird-vocalization-classifier/tensorFlow2/perch_v2_cpu"
BIRDNET_CPUS = 8                   # BirdNET runs on CPUs (TensorFlow Lite) and uses several at once


def perch_handle(params: dict, gpu: bool) -> str:
    """Which Perch v2 to download: Google publishes the same model for GPUs and for CPUs (perch-hoplite
    picks the same way), so results don't depend on which one ran."""
    h = params.get("perch_kaggle_handle") or "auto"
    return (PERCH_GPU if gpu else PERCH_CPU) if h == "auto" else h



def _threads_arg(analyze) -> str:
    """BirdNET-Analyzer 2.x calls the number of CPU threads `threads`; 3.0 calls it `n_workers`."""
    import inspect
    return "n_workers" if "n_workers" in inspect.signature(analyze).parameters else "threads"

class Birds(Pipeline):
    name = "birds"
    title = "Birds with BirdNET or Perch (audible recordings)"
    extra = "birds"
    data_type = "audible_recordings"
    extensions = (".wav", ".flac", ".mp3")
    key_field = "audio_keys"
    media = ("audio",)
    def wants_gpu(self, params: dict) -> bool:
        return str(params.get("model", "birdnet")).lower() == "perch"

    def wants_cpus(self, params: dict) -> int:
        return BIRDNET_CPUS if str(params.get("model", "birdnet")).lower() == "birdnet" else 1

    defaults = {
        "model": "birdnet",          # birdnet | perch
        # BirdNET
        "lat": None, "lon": None,    # deployment location: BirdNET uses it for its geo model
        "week": None,                # 1-48; empty = year-round
        "min_conf": 0.25,
        "overlap": 0.0,
        # Perch
        "perch_model": "",           # folder with the Perch saved model; empty = download from Kaggle
        "perch_kaggle_handle": "auto",     # auto: Google's GPU version of Perch v2 when TensorFlow sees a GPU, else the CPU one
        "hop_seconds": 5.0,          # step between windows; 5 = no overlap
        "logit_threshold": None,     # empty = report each window's top species; set a number to filter
        "top_n": 1,                  # species per window when no threshold is set
        "species_list": "",          # CSV with a 'species' column (optionally 'month'): the species expected at the site
        "species_list_action": "flag",    # species not on the list: flag (in_species_list = False; never counted
                                          # unless an expert confirms them) | remove (not reported)
        "species_list_unlikely": "flag",  # species the list marks unlikely that month: flag (unlikely_this_month) | remove
        "save_scores": False,        # keep per-window scores + embeddings (.npz) to re-threshold later
    }

    def check_installed(self) -> None:
        require("tensorflow", self.extra)
        require("soundfile", self.extra)

    # ------------------------------------------------------------------ dispatch
    def process(self, files, chunk, params, workdir):
        model = str(params.get("model", "birdnet")).lower()
        if model == "birdnet":
            return self._birdnet(files, chunk, params, workdir)
        if model == "perch":
            return self._perch(files, chunk, params, workdir)
        raise SystemExit(f"Unknown bird model '{model}': use birdnet or perch")

    # ------------------------------------------------------------------ BirdNET
    def _birdnet(self, files, chunk, params, workdir):
        """Official BirdNET-Analyzer. Recordings are analysed in groups that share a species list: one
        group per month with a monthly list, one per BirdNET week when its own location filter follows
        each recording's date, otherwise all together (one call uses all the job's CPUs)."""
        require("birdnet_analyzer", self.extra)
        import shutil
        print("NOTE: BirdNET's model and location filter are licensed CC BY-NC-SA 4.0: NON-COMMERCIAL use only. "
              "For commercial work use model: perch.", flush=True)
        from birdnet_analyzer.analyze import analyze  # type: ignore
        from ..species_lists import SpeciesList, birdnet_week, file_date, flag_unlikely, keep_unlikely

        lat = params.get("lat", chunk.get("lat"))
        lon = params.get("lon", chunk.get("lon"))
        from ..species_lists import bird_list_action
        slist = SpeciesList(params["species_list"]) if params.get("species_list") else None
        flag = slist is not None and bird_list_action(params) == "flag"
        geo = slist is None and lat is not None and lon is not None
        fixed_week = int(params["week"]) if params.get("week") else None

        # which group each recording belongs to
        groups: dict = {}
        for key, path in files:
            d = file_date(key, chunk)
            if flag:                      # every species; flagged against each recording's month below
                g = ("all", None)
            elif slist is not None:
                g = ("month", d.month if (d and slist.monthly) else None)
            elif geo:
                g = ("week", fixed_week if fixed_week else birdnet_week(d))
            else:
                g = ("all", None)
            groups.setdefault(g, []).append((key, path))

        out_dir = workdir / "birdnet_results"
        threads = int(os.environ.get("SLURM_CPUS_PER_TASK") or os.cpu_count() or 1)
        used = []
        for (kind, value), members in sorted(groups.items(), key=lambda kv: str(kv[0])):
            audio_dir = workdir / f"audio_{kind}_{value if value is not None else 'any'}"
            audio_dir.mkdir(parents=True, exist_ok=True)
            for _, path in members:
                if path.parent != audio_dir:
                    shutil.move(str(path), audio_dir / path.name)
            kwargs = {"min_conf": float(params["min_conf"]), "overlap": float(params["overlap"]), "rtype": "csv",
                      _threads_arg(analyze): threads}
            if kind == "month":
                kwargs["slist"] = str(self._birdnet_slist(slist, value, workdir, keep_unlikely(params)))
            elif kind == "week":
                kwargs.update(lat=float(lat), lon=float(lon), week=int(value))
            analyze(str(audio_dir), str(out_dir), **kwargs)
            used.append({kind: value, "files": len(members)})

        frames, none, failed = [], [], []
        for key, path in files:
            res = out_dir / f"{path.stem}.BirdNET.results.csv"
            if not res.exists():
                failed.append({"source_key": key, "filename": path.name, "status": "failed",
                               "error": "BirdNET wrote no results file"})
                continue
            df = pd.read_csv(res)
            if df.empty:
                none.append({"source_key": key, "filename": path.name, "status": "no_detections"})
                continue
            df = df.rename(columns={"Start (s)": "start_time", "End (s)": "end_time", "Scientific name": "species_name",
                                    "Common name": "common_name", "Confidence": "confidence"}).drop(columns=["File"], errors="ignore")
            df.insert(0, "filename", path.name)
            df.insert(0, "source_key", key)
            frames.append(df)
        det = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=BIRDNET_COLUMNS)
        if slist is not None:
            det = self._flag_off_list(det, slist, chunk, keep_unlikely(params))
            det = flag_unlikely(det, slist, chunk)
        try:
            from importlib.metadata import version
            models = {"birdnet-analyzer": version("birdnet-analyzer")}
        except Exception:  # noqa: BLE001
            models = {}
        models.update({"geo_model": geo, "species_list": params.get("species_list") or None,
                       "species_list_kind": slist.describe() if slist else None,
                       "species_list_action": ("flag" if flag else "remove") if slist else None, "groups": used,
                       "licence": "CC BY-NC-SA 4.0"})
        return ChunkResult(det, none, failed, models)

    @staticmethod
    def _flag_off_list(det, slist, chunk, with_unlikely: bool):
        """in_species_list: is the species on the list in the recording's month? Species the list marks
        unlikely count as on it (they have their own flag), unless species_list_unlikely=remove, which
        drops them."""
        from ..species_lists import file_month, norm
        if det is None or len(det) == 0:
            if det is not None:
                det["in_species_list"] = pd.Series(dtype=bool)
            return det
        month = {k: (file_month(k, chunk) if slist.monthly else None) for k in det["source_key"].dropna().unique()}
        names = det["species_name"].map(norm).to_numpy()
        months = det["source_key"].map(month).to_numpy()
        months = [None if (m is None or pd.isna(m)) else int(m) for m in months]
        if not with_unlikely:
            keep = np.array([n not in slist.unlikely(m) for n, m in zip(names, months)], bool)
            det, names, months = det[keep].copy(), names[keep], [m for m, k in zip(months, keep) if k]
        det["in_species_list"] = [n in slist.allowed(m, True) for n, m in zip(names, months)]
        return det

    @staticmethod
    def _birdnet_slist(slist, month, workdir: Path, unlikely: bool = True) -> Path:
        """BirdNET's own species-list file ('Scientific_Common' lines) for one month of our list."""
        import birdnet_analyzer.config as cfg
        from ..species_lists import norm
        wanted = slist.allowed(month, unlikely)
        lines = [l.strip() for l in open(cfg.BIRDNET_LABELS_FILE, encoding="utf-8") if l.strip()]
        keep = [l for l in lines if norm(l.split("_")[0]) in wanted]
        if not keep:
            raise SystemExit(f"None of the species in {slist.path} ({'month ' + str(month) if month else 'all year'}) "
                             f"are in BirdNET's list")
        out = workdir / f"birdnet_species_list_{month or 'all'}.txt"
        out.write_text("".join(line + "\n" for line in keep), encoding="utf-8")
        print(f"Species list {'for month ' + str(month) if month else '(all year)'}: {len(keep)} of BirdNET's species",
              flush=True)
        return out

    # ------------------------------------------------------------------ Perch
    _net = None
    _labels = None

    def _load_perch(self, params):
        if self._net is not None:
            return
        os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
        import tensorflow as tf

        folder = params.get("perch_model")
        gpu = bool(tf.config.list_physical_devices("GPU"))
        if not gpu and (os.environ.get("CUDA_VISIBLE_DEVICES") or os.environ.get("SLURM_JOB_GPUS")):
            import socket
            if tf.test.is_built_with_cuda():
                print(f"WARNING: this job was given a GPU on {socket.gethostname()}, but CUDA couldn't use it there, "
                      "so Perch runs on the CPU (slower, same results). That node's GPU may have a problem: if it "
                      "keeps happening on the same node, tell the cluster's helpdesk which one.", flush=True)
            else:
                print("WARNING: this job has a GPU but this TensorFlow can't use GPUs, so Perch runs on the CPU "
                      "(slower, same results). Reinstall with the gpu option:  ./install.sh birds gpu", flush=True)
        self._device = "GPU" if gpu else "CPU"
        if not folder:
            require("kagglehub", self.extra)
            import kagglehub
            self._handle = perch_handle(params, gpu)
            folder = kagglehub.model_download(self._handle)
        folder = Path(folder)
        self._net = tf.saved_model.load(str(folder)).signatures["serving_default"]
        labels = next(iter(folder.rglob("labels.csv")), None)
        if labels is None:
            raise SystemExit(f"No labels.csv found under {folder}")
        self._labels = pd.read_csv(labels).iloc[:, 0].astype(str).to_numpy()
        self._model_dir = str(folder)

    def _perch(self, files, chunk, params, workdir):
        import soundfile as sf
        import tensorflow as tf
        from scipy.signal import resample_poly

        self._load_perch(params)
        sr_model, win, batch = 32_000, 160_000, 32
        hop = int(float(params["hop_seconds"]) * sr_model)
        thr = None if params.get("logit_threshold") in (None, "") else float(params["logit_threshold"])
        top_n = max(1, int(params.get("top_n") or 1))
        from ..species_lists import SpeciesList, bird_list_action, file_month, flag_unlikely, keep_unlikely, norm
        slist = SpeciesList(params["species_list"]) if params.get("species_list") else None
        with_unlikely = keep_unlikely(params)
        flag = slist is not None and bird_list_action(params) == "flag"
        label_names = [norm(lab) for lab in self._labels]
        masks: dict = {}

        def masks_for(key):
            """(on the list, may be reported) for each Perch label, in this recording's month."""
            m = file_month(key, chunk) if (slist and slist.monthly) else None
            if m not in masks:
                if slist is None:
                    on = np.ones(len(label_names), bool)
                    masks[m] = (on, on)
                else:
                    on = np.array([lab in slist.allowed(m, with_unlikely) for lab in label_names], bool)
                    if flag:          # every label, less those the list marks unlikely if they're to be removed
                        gone = slist.unlikely(m) if not with_unlikely else set()
                        may = np.array([lab not in gone for lab in label_names], bool)
                    else:
                        may = on
                    masks[m] = (on, may)
            return masks[m]

        rows, none, failed = [], [], []
        score_dir = workdir / "keep" / "perch_scores"   # anything under keep/ is saved with the outputs
        for key, path in files:
            try:
                x, sr = sf.read(path, dtype="float32")
                x = x.mean(axis=1) if x.ndim > 1 else x
                if sr != sr_model:
                    g = np.gcd(sr, sr_model)
                    x = resample_poly(x, sr_model // g, sr // g).astype(np.float32)
                starts = np.arange(0, max(len(x) - win, 0) + 1, hop)
                logits, emb = [], []
                for i in range(0, len(starts), batch):
                    audio = np.stack([np.pad(x[s:s + win], (0, max(0, win - len(x[s:s + win]))))
                                      for s in starts[i:i + batch]])
                    res = self._net(inputs=tf.constant(audio))
                    logits.append(res["label"].numpy())
                    emb.append(res["embedding"].numpy().astype(np.float16))
                lab = np.concatenate(logits) if logits else np.zeros((0, len(self._labels)), np.float32)
                on, may = masks_for(key)

                def picks(mask):
                    kept = np.where(mask[None, :], lab, -np.inf)
                    if thr is not None:                   # your own cut-off
                        return np.nonzero(kept >= thr)
                    # no cut-off: each window's top species
                    order = np.argsort(-kept, axis=1)[:, :top_n] if len(kept) else np.zeros((0, top_n), int)
                    return np.repeat(np.arange(len(order)), order.shape[1]), order.reshape(-1)

                w_idx, c_idx = picks(on)                  # species on the list: as without flagging
                if flag:                                  # + what Perch says with no list, where that's off it
                    wo, co = picks(may)
                    off = ~on[co]
                    w_idx, c_idx = np.r_[w_idx, wo[off]].astype(int), np.r_[c_idx, co[off]].astype(int)
                for w, c in zip(w_idx, c_idx):
                    if not np.isfinite(lab[w, c]):
                        continue
                    s = starts[w] / sr_model
                    row = {"source_key": key, "filename": path.name, "start_time": float(s),
                           "end_time": float(s + win / sr_model), "species_name": self._labels[c],
                           "logit": float(lab[w, c])}
                    if slist is not None:
                        row["in_species_list"] = bool(on[c])
                    rows.append(row)
                if len(w_idx) == 0:
                    none.append({"source_key": key, "filename": path.name, "status": "no_detections",
                                 "windows": int(len(starts))})
                if params.get("save_scores"):
                    score_dir.mkdir(parents=True, exist_ok=True)
                    np.savez_compressed(score_dir / f"{path.stem}.npz", source_key=key,
                                        starts_s=(starts / sr_model).astype(np.float32),
                                        logits=lab.astype(np.float16), embedding=np.concatenate(emb) if emb else np.zeros((0, 0)))
            except Exception as e:  # noqa: BLE001
                failed.append({"source_key": key, "filename": path.name, "status": "failed", "error": str(e)})
        det = pd.DataFrame(rows, columns=PERCH_COLUMNS + (["in_species_list"] if slist is not None else []))
        if flag and len(det):
            det = det.sort_values(["source_key", "start_time", "logit"], ascending=[True, True, False],
                                  kind="stable").reset_index(drop=True)
        if slist is not None:
            det = flag_unlikely(det, slist, chunk)
        return ChunkResult(det, none, failed, {"perch_model": getattr(self, "_model_dir", ""),
                                                "perch_kaggle_handle": getattr(self, "_handle", None),
                                                "device": getattr(self, "_device", None),
                                                "hop_seconds": params["hop_seconds"],
                                                "logit_threshold": thr, "top_n": None if thr is not None else top_n,
                                                "species_list": params.get("species_list") or None,
                                                "species_list_kind": slist.describe() if slist else None,
                                                "species_list_action": ("flag" if flag else "remove") if slist else None,
                                                "licence": "Apache 2.0"})
