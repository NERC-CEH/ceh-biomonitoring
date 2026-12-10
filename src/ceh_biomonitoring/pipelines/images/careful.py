"""Careful tracking (--set tracking=careful): following each insect through a night's photos, cautiously.

The simple method (tracking.py, the default) links each crop to its cheapest match in the photo just before.
Two crops can then join the same insect, and an insect the detector misses in one photo starts again as a
new one (counted twice). This method:

  1. matches one-to-one: all of a photo's crops are matched with the open tracks together (the Hungarian
     method), so two insects never join one track;
  2. allows missed photos: a track stays open for up to tracking_max_missed photos (default 2) without
     its insect, so a missed detection doesn't split it;
  3. links only what is safe: the insect must be in about the same place (moved at most tracking_max_move
     body lengths, default 1), about the same size (at most 2 times bigger or smaller) and look the same.
     A track seen in the photo just before is preferred to one that missed photos.
     "Look the same" uses the species model's fingerprint (any model: the country models' or MAMBO's), with
     a limit worked out from the run's own photos: the difference that 95% of sure links (a crop that hasn't
     moved between two photos) stay under, doubled for an insect that hasn't moved (its box may be cut a
     little differently). Insects without a fingerprint (not moths) need to be closer still (half the move);
  4. never joins an insect that flew off and came back: moths of one species can look identical, so it
     can't be known. A new track that looks like one seen in the last 30 minutes gets possible_same_as =
     that track, so the count stays honest and the doubt is visible;
  5. says why: tracking_why for every crop.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from .tracking import NO_DETECTION, summarise

DEFAULTS = {"max_missed": 2, "max_move": 1.0, "max_size": 2.0, "max_gap_minutes": 60, "return_minutes": 30,
            "missed_cost": 1.0, "still": 0.25, "still_look": 2.0,
            "look_quantile": 0.95, "look_default": 0.3, "look_min": 0.02, "look_max": 0.6}
COLUMNS = ["tracking_method", "previous_image", "best_match_crop", "total_cost", "photos_missed", "move_cost",
           "size_cost", "look_cost", "tracking_why", "possible_same_as"]


def settings(params: dict) -> dict:
    s = dict(DEFAULTS)
    for k, p in (("max_missed", "tracking_max_missed"), ("max_move", "tracking_max_move")):
        if params.get(p) not in (None, ""):
            s[k] = type(DEFAULTS[k])(params[p])
    return s


def _box(r) -> np.ndarray:
    return np.array([r["x_min"], r["y_min"], r["x_max"], r["y_max"]], dtype=float)


def _centre(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _area(b):
    return max(b[2] - b[0], 1.0) * max(b[3] - b[1], 1.0)


def _body(b):
    return math.hypot(b[2] - b[0], b[3] - b[1])


def move(b1, b2) -> float:
    """How far the centre moved, in body lengths (the diagonal of the bigger box)."""
    return math.dist(_centre(b1), _centre(b2)) / max(_body(b1), _body(b2), 1.0)


def size(b1, b2) -> float:
    """How much bigger or smaller, as a ratio of at least 1."""
    a1, a2 = _area(b1), _area(b2)
    return max(a1, a2) / min(a1, a2)


def _unit(fp) -> np.ndarray:
    """A fingerprint (stored as (vector as kept, its length)) as a unit vector, made only when it's compared."""
    v, n = fp
    return np.asarray(v, dtype=np.float32) / n


def _look(fp, recent) -> float | None:
    """1 - the best cosine similarity with the track's last few fingerprints (a moth turning changes it)."""
    if fp is None or not recent:
        return None
    u = _unit(fp)
    return float(1 - max(float(np.dot(u, _unit(r))) for r in recent))


def look_limit(frames: list[list[dict]], s: dict) -> tuple[float, int]:
    """From the run's own photos: the look difference that 95% of sure links stay under (not 99%: a moth swapped
    for another in the same spot would count as a sure link). A sure link: a crop
    whose box hardly changed (overlap 70%+) between two photos in a row, one-to-one."""
    def overlap(a, b):
        w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
        h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
        i = w * h
        return i / (_area(a) + _area(b) - i)

    d = []
    for prev, cur in zip(frames, frames[1:]):
        for c in cur:
            if c["fp"] is None:
                continue
            ov = [(overlap(p["box"], c["box"]), p) for p in prev if p["fp"] is not None]
            ov = [o for o in ov if o[0] >= 0.7]
            if len(ov) == 1:
                d.append(1 - float(np.dot(_unit(ov[0][1]["fp"]), _unit(c["fp"]))))
    if len(d) < 20:
        return s["look_default"], len(d)
    return float(np.clip(np.quantile(d, s["look_quantile"]), s["look_min"], s["look_max"])), len(d)


def _match(cost: np.ndarray) -> list[tuple[int, int]]:
    """One-to-one pairs with the lowest total cost (np.inf: not allowed)."""
    if not cost.size:
        return []
    big = 1e6
    c = np.where(np.isfinite(cost), cost, big)
    try:
        from scipy.optimize import linear_sum_assignment
        rows, cols = linear_sum_assignment(c)
        pairs = list(zip(rows.tolist(), cols.tolist()))
    except ImportError:                                   # no SciPy: cheapest pairs first (nearly always the same)
        pairs, used_r, used_c = [], set(), set()
        for flat in np.argsort(c, axis=None, kind="stable"):
            r, k = divmod(int(flat), c.shape[1])
            if r not in used_r and k not in used_c:
                pairs.append((r, k))
                used_r.add(r)
                used_c.add(k)
    return [(r, k) for r, k in pairs if c[r, k] < big]


def build_tracks(df: pd.DataFrame, fingerprints: dict | None = None, params: dict | None = None
                 ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Give every crop a track_id, carefully. fingerprints: {(image file name, crop_status): vector}, from
    any species model (none: place and size only). Returns (analysis_ready rows, one row per track)."""
    s = settings(params or {})
    fingerprints = fingerprints or {}
    df = df.copy()
    df["image_datetime"] = pd.to_datetime(df["image_datetime"], errors="coerce")
    df["crop_status"] = df["crop_status"].fillna("").astype(str)
    df = df.sort_values(["image_datetime", "image_path", "crop_status"], kind="mergesort").reset_index(drop=True)
    for c in COLUMNS + ["track_id", "tracking_decision"]:
        df[c] = pd.NA
    df = df.drop(columns=[c for c in ("cnn_cost", "iou_cost", "box_ratio_cost", "dist_ratio_cost") if c in df])
    df["tracking_method"] = "careful"
    df = df.astype({c: "object" for c in COLUMNS + ["track_id", "tracking_decision"]})

    # the photos in order, each with its crops
    frames: list[list[dict]] = []
    times: list = []
    names: list[str] = []
    for path, g in df.groupby("image_path", sort=False):
        crops = []
        for i, r in g.iterrows():
            if r["crop_status"] == NO_DETECTION:
                continue
            fp = fingerprints.get((Path(str(path)).name, r["crop_status"]))
            if fp is not None:     # kept as given (no copy) with its length; unit vector made when compared
                fp = (fp, float(np.linalg.norm(np.asarray(fp, dtype=np.float32))) + 1e-9)
            crops.append({"row": i, "box": _box(r), "fp": fp, "crop": r["crop_status"]})
        frames.append(crops)
        times.append(g["image_datetime"].iloc[0])
        names.append(Path(str(path)).name)
    limit, n_sure = look_limit(frames, s)
    max_size = math.log(s["max_size"])

    tracks: list[dict] = []       # open and recently closed: id, box, last frame, last time, recent fingerprints
    counter = 0
    out: dict[int, dict] = {}
    for f, crops in enumerate(frames):
        t = times[f]

        def minutes(tr):
            return ((t - tr["time"]).total_seconds() / 60) if pd.notna(t) and pd.notna(tr["time"]) else 0.0

        open_ = [tr for tr in tracks if f - tr["frame"] - 1 <= s["max_missed"]
                 and minutes(tr) <= s["max_gap_minutes"]]
        cost = np.full((len(open_), len(crops)), np.inf)
        parts = {}
        for a, tr in enumerate(open_):
            for b, c in enumerate(crops):
                mv, sz = move(tr["box"], c["box"]), math.log(size(tr["box"], c["box"]))
                lk = _look(c["fp"], tr["fps"])
                max_mv = s["max_move"] if lk is not None else s["max_move"] / 2
                lim = min(limit * (s["still_look"] if mv <= s["still"] else 1.0), s["look_max"])  # still: box may differ
                parts[a, b] = (mv, sz, lk, max_mv, lim)
                if mv > max_mv or sz > max_size or (lk is not None and lk > lim):
                    continue
                cost[a, b] = (mv / max_mv + sz / max_size + (lk / lim if lk is not None else 0.5)
                              + s["missed_cost"] * (f - tr["frame"] - 1))     # the track seen last wins a tie
        pairs = _match(cost)
        matched = {b: a for a, b in pairs}
        taken = {open_[a]["id"] for a, _ in pairs}
        for b, c in enumerate(crops):
            if b in matched:
                a = matched[b]
                tr = open_[a]
                mv, sz, lk, max_mv, lim = parts[a, b]
                missed = f - tr["frame"] - 1
                alt = sorted(x for x in list(cost[a, :]) + list(cost[:, b]) if np.isfinite(x))
                close_call = len(alt) > 2 and alt[2] - alt[0] < 0.1     # the pair itself is counted twice
                why = (f"Same insect as in {tr['name']}: moved {mv:.1f} body lengths (up to {max_mv:g}), "
                       f"{math.exp(sz):.1f}x the size (up to {s['max_size']:g})"
                       + (f", looks the same ({lk:.2f}; same-insect limit {lim:.2f}"
                          + (", doubled as it hasn't moved" if lim > limit else "") + ")" if lk is not None
                          else ", no fingerprint (not a moth): place and size only")
                       + (f"; {missed} photo{'s' if missed != 1 else ''} missed in between" if missed else "")
                       + ("; a close call with another insect nearby" if close_call else "") + ".")
                out[c["row"]] = {"track_id": tr["id"], "tracking_decision": "linked_after_missed_photos" if missed
                                 else "linked_to_previous_track", "previous_image": tr["path"],
                                 "best_match_crop": tr["crop"], "total_cost": round(float(cost[a, b]), 4),
                                 "photos_missed": missed, "move_cost": round(mv, 3), "size_cost": round(sz, 3),
                                 "look_cost": None if lk is None else round(lk, 4), "tracking_why": why}
                tr.update(box=c["box"], frame=f, time=t, name=names[f], path=names[f], crop=c["crop"])
                if c["fp"] is not None:
                    tr["fps"] = (tr["fps"] + [c["fp"]])[-3:]
            else:
                tid = f"Track_{counter:06d}"
                counter += 1
                why, same_as = _new_why(c, open_, parts, b, s, limit, tracks, taken, f, minutes)
                out[c["row"]] = {"track_id": tid, "tracking_decision": "new_track", "photos_missed": None,
                                 "tracking_why": why, "possible_same_as": same_as}
                tracks.append({"id": tid, "box": c["box"], "frame": f, "time": t, "name": names[f],
                               "path": names[f], "crop": c["crop"], "fps": [c["fp"]] if c["fp"] is not None else []})
        tracks = [tr for tr in tracks if minutes(tr) <= max(s["return_minutes"], s["max_gap_minutes"])
                  or f - tr["frame"] <= s["max_missed"]]
    for i, v in out.items():
        for k, x in v.items():
            df.at[i, k] = x
    none = df["crop_status"] == NO_DETECTION
    df.loc[none, "tracking_decision"] = "no_detection"
    df.loc[none, "track_id"] = pd.NA
    df.attrs["tracking"] = {"method": "careful", "look_limit": round(limit, 4), "sure_links_used": n_sure, **s}
    ready, summary = summarise(df)
    ready.attrs = df.attrs
    return ready, summary


def _new_why(c, open_, parts, b, s, limit, tracks, taken, f, minutes) -> tuple[str, str | None]:
    """Why a crop starts a new track, and an earlier track it may be (it can't be known)."""
    if not open_:
        why = "New insect: the first photo of the night, or nothing seen in the photos just before."
    else:
        near = min(range(len(open_)), key=lambda a: parts[a, b][0])
        mv, sz, lk, max_mv, lim = parts[near, b]
        bits = []
        if mv > max_mv:
            bits.append(f"moved {mv:.1f} body lengths (up to {max_mv:g})")
        if sz > math.log(s["max_size"]):
            bits.append(f"{math.exp(sz):.1f}x the size (up to {s['max_size']:g})")
        if lk is not None and lk > lim:
            bits.append(f"looks different ({lk:.2f}; same-insect limit {lim:.2f})")
        why = (f"New insect: the nearest insect from the photos just before ({open_[near]['id']}) "
               + (("is too far off: " + ", ".join(bits)) if bits else "was matched with another crop") + ".")
    same_as = None
    if c["fp"] is not None:
        best = None
        for tr in tracks:
            if tr["id"] in taken or tr["frame"] >= f or not tr["fps"] or minutes(tr) > s["return_minutes"]:
                continue
            lk = _look(c["fp"], tr["fps"])
            if lk is not None and lk <= limit and (best is None or lk < best[0]):
                best = (lk, tr)
        if best is not None:
            same_as = best[1]["id"]
            why += (f" It looks like {same_as} ({best[0]:.2f}), last seen {minutes(best[1]):.0f} minutes before: "
                    f"it may be the same moth back again, but moths can look identical, so it is counted as new.")
    return why, same_as
