"""cehbio tracks: choose the tracking method of a finished moth run, and check tracking by eye.

  cehbio tracks redo   --project P --deployment D --set tracking=careful     track again (seconds: no models)
  cehbio tracks review --project P --deployment D                            clips to check, as a review sheet
  cehbio tracks score  <review folder>                                       how often each method was right

review compares the two methods (simple and careful) on the same photos. Most of their links agree; it
makes a short clip of each place where they don't (and some where they agree, to catch mistakes both make):
the photos side by side, "A" on the left and "B" on the right. Which method is A changes from clip to clip
and is kept in _key/, so you don't know which is which while you look. In each clip the insect asked about
is outlined in orange in its last photo, and in the earlier photos each method outlines in orange the insect
it thinks is the same one (none: it thinks this is a new insect). You write in review.csv which was right.

Careful tracking needs fingerprints: run with --set tracking=careful (or species_approach=hierarchical).
A run without them is compared using place and size only.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np
import pandas as pd

from . import tracking as T

ANSWERS = {"a": "A", "b": "B", "both": "both", "neither": "neither", "unsure": "unsure", "": ""}
ORANGE, OTHERS = "#E69F00", ["#56B4E9", "#009E73", "#F0E442", "#CC79A7", "#ffffff", "#0072B2"]


# ------------------------------------------------------------------ a finished run
def _run(settings, project: str, deployment: str):
    from ... import pipelines, runner
    p = pipelines.get("images")
    rp = runner.paths(settings, p, project, deployment)
    det_f, files_f = rp.root / f"{deployment}_detections.parquet", rp.root / f"{deployment}_files.csv"
    if not det_f.exists() or not files_f.exists():
        raise SystemExit(f"No finished moth run for {deployment} in {rp.root}. `cehbio status` lists runs.")
    params = runner.load_run_params(settings, p, project, deployment)
    return p, rp, params, pd.read_parquet(det_f), pd.read_csv(files_f, low_memory=False)


def _set(pairs) -> dict:
    out = {}
    for kv in pairs or []:
        if "=" not in kv:
            raise SystemExit(f"--set needs NAME=VALUE, not '{kv}'")
        k, v = kv.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def redo(settings, project: str, deployment: str, overrides: dict) -> dict:
    """Track a finished run again (e.g. with the other method), without the models."""
    from . import tracking_method
    p, rp, saved, det, files = _run(settings, project, deployment)
    params = {**saved, **overrides}
    tracking_method(params)
    before = None
    tf = rp.root / f"{deployment}_tracks.parquet"
    if tf.exists():
        before = len(pd.read_parquet(tf, columns=["track_id"]))
    qa = p.after_combine(rp.root, deployment, det, files, params) or {}
    qf = rp.root / f"{deployment}_qa.json"
    old = json.loads(qf.read_text()) if qf.exists() else {}
    old.update({k: v for k, v in qa.items() if k != "outputs"})
    qf.write_text(json.dumps(old, indent=1, default=str))
    if rp.params.exists():                                   # remember the choice for later steps
        j = json.loads(rp.params.read_text())
        j["params"].update({k: v for k, v in overrides.items() if k.startswith("track")})
        rp.params.write_text(json.dumps(j, indent=1, default=str))
    m = qa.get("tracking", {}).get("method", "simple")
    print(f"Tracked again ({m}): {qa.get('n_tracks', 0):,} tracks"
          + (f" (was {before:,})" if before is not None else "") + f" from {qa.get('n_crops', 0):,} insects.\n"
          f"Updated in {rp.root}: {deployment}_analysis_ready.parquet and _tracks.parquet. If you made videos or "
          f"reports from this run, make them again.")
    return qa


# ------------------------------------------------------------------ comparing the methods
def links(ready: pd.DataFrame) -> dict:
    """{(photo, crop): (photo, crop) of the same track's previous crop, or None for a track's first}."""
    d = ready[ready["crop_status"] != T.NO_DETECTION].copy()
    d["photo"] = d["image_path"].astype(str).map(lambda k: Path(k.replace("\\", "/")).name)
    d = d.sort_values(["image_datetime", "photo", "crop_status"], kind="mergesort")
    out, last = {}, {}
    for photo, crop, tid in zip(d["photo"], d["crop_status"], d["track_id"]):
        key = (photo, crop)
        out[key] = last.get(tid) if pd.notna(tid) else None
        if pd.notna(tid):
            last[tid] = key
    return out


def compare(rows: pd.DataFrame, params: dict, ddir: Path, deployment: str):
    """Both methods on the same crops: (simple ready, careful ready, one row per crop with both links)."""
    from . import make_tracks
    simple, _ = T.build_tracks(rows, float(params.get("track_cost_threshold", 1.0)))
    careful, _ = make_tracks(rows, {**params, "tracking": "careful"}, ddir, deployment)
    ls, lc = links(simple), links(careful)
    c = pd.DataFrame([(k[0], k[1], ls.get(k), lc.get(k)) for k in lc], columns=["photo", "crop", "simple", "careful"])
    c["agree"] = [a == b for a, b in zip(c["simple"], c["careful"])]
    return simple, careful, c


def _boxes(ready: pd.DataFrame) -> pd.DataFrame:
    d = ready[ready["crop_status"] != T.NO_DETECTION].copy()
    d["photo"] = d["image_path"].astype(str).map(lambda k: Path(k.replace("\\", "/")).name)
    return d


def _pick(c: pd.DataFrame, n: int, agree_share: float, seed: int) -> pd.DataFrame:
    rng = random.Random(seed)
    dis = c[~c["agree"]].index.tolist()
    linked = c[c["agree"] & c["simple"].notna()].index.tolist()
    new = c[c["agree"] & c["simple"].isna()].index.tolist()
    n_dis = min(len(dis), max(n - round(n * agree_share), n - len(linked) - len(new)))
    n_ag = n - n_dis
    pick = rng.sample(dis, n_dis) + rng.sample(linked, min(len(linked), round(n_ag * 2 / 3)))
    pick += rng.sample(new, min(len(new), n - len(pick)))
    rng.shuffle(pick)
    return c.loc[pick].assign(kind=lambda x: np.where(x["agree"], "agree", "disagree"))


# ------------------------------------------------------------------ the clips
def _frames_for(case, order: list[str]) -> list[str]:
    """The photos to show: from the earliest one either method links to (or the photo before) to the next."""
    i = order.index(case.photo)
    earlier = [order.index(k[0]) for k in (case.simple, case.careful) if isinstance(k, tuple) and k[0] in order]
    start = min(earlier + [i - 1])
    start = max(0, min(start, i - 1)) if i > 0 else 0
    if i - start > 4:
        start = i - 4
    end = min(len(order) - 1, i + 1)
    return order[start:end + 1]


def _region(case, frames, boxes_by_photo, img_size) -> tuple[float, float, float, float]:
    """A square around the insect asked about and the ones it's linked to, at least 4 body lengths wide."""
    pts = []
    for photo, crop in [(case.photo, case.crop)] + [k for k in (case.simple, case.careful) if isinstance(k, tuple)]:
        g = boxes_by_photo.get(photo)
        if g is not None:
            r = g[g["crop_status"] == crop]
            if len(r):
                pts.append(r.iloc[0][["x_min", "y_min", "x_max", "y_max"]].to_numpy(float))
    b = np.array(pts)
    x0, y0, x1, y1 = b[:, 0].min(), b[:, 1].min(), b[:, 2].max(), b[:, 3].max()
    t = pts[0]
    side = max(x1 - x0, y1 - y0, 4 * max(t[2] - t[0], t[3] - t[1])) * 1.15 + 40
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = img_size
    side = min(side, w, h)
    cx, cy = min(max(cx, side / 2), w - side / 2), min(max(cy, side / 2), h - side / 2)
    return cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2


def _panel(im, region, photo, ready_boxes, target_track, asked, side, title, i, n):
    from PIL import Image, ImageDraw

    from ...videos import draw as D
    x0, y0, x1, y1 = region
    k = side / (x1 - x0)
    p = im.crop((round(x0), round(y0), round(x1), round(y1))).resize((side, side), Image.LANCZOS)
    canvas = Image.new("RGB", (side, side + 30), D.NAVY)
    canvas.paste(p, (0, 30))
    d = ImageDraw.Draw(canvas, "RGBA")
    D.bar(d, side, 0, 30, title, f"photo {i} of {n}", size=15)
    g = ready_boxes.get(photo)
    if g is not None:
        others = {}
        for _, r in g.iterrows():
            bx = ((r["x_min"] - x0) * k, (r["y_min"] - y0) * k + 30, (r["x_max"] - x0) * k, (r["y_max"] - y0) * k + 30)
            if bx[2] < 0 or bx[0] > side or bx[3] < 30 or bx[1] > side + 30:
                continue
            mine = pd.notna(r["track_id"]) and r["track_id"] == target_track
            if (photo, r["crop_status"]) == asked:
                d.rectangle(bx, outline=ORANGE, width=5)
                D.label(d, (bx[0], bx[1]), "this one", ORANGE, size=14)
            elif mine:
                d.rectangle(bx, outline=ORANGE, width=4)
            else:
                colour = others.setdefault(r["track_id"], OTHERS[len(others) % len(OTHERS)])
                d.rectangle(bx, outline=colour, width=2)
    return canvas


def make_case(case, n_case, order, times, media_get, boxes_sets, out_dir: Path, side: int = 400,
              video: bool = True) -> tuple[str, str]:
    """One case: a picture (every photo, A above B) and, if possible, a short clip. (picture, clip) names."""
    from PIL import Image, ImageDraw

    from ...videos import draw as D
    frames = _frames_for(case, order)
    ims = {}
    for ph in frames:
        try:
            ims[ph] = media_get(ph)
        except Exception:  # noqa: BLE001
            pass
    if case.photo not in ims:
        return "", ""
    size = ims[case.photo].size
    by_photo = {k: g for k, g in boxes_sets[0][1].groupby("photo")}
    region = _region(case, frames, by_photo, size)
    asked = (case.photo, case.crop)
    rows = []
    for title, ready_boxes in boxes_sets:
        bp = {k: g for k, g in ready_boxes.groupby("photo")}
        t = bp.get(case.photo)
        tid = t[t["crop_status"] == case.crop]["track_id"].iloc[0] if t is not None else None
        rows.append([_panel(ims[ph], region, ph, bp, tid, asked, side, f"{title}  ·  {times[ph]:%H:%M:%S}",
                            i + 1, len(frames)) for i, ph in enumerate(frames) if ph in ims])
    w = side * len(rows[0]) + 6 * (len(rows[0]) - 1)
    sheet = Image.new("RGB", (w, (side + 30) * 2 + 6 + 70), D.NAVY)
    d = ImageDraw.Draw(sheet)
    D.bar(d, w, 0, 36, f"Case {n_case}: is the orange insect in the earlier photos the same as 'this one'? "
                       f"No orange earlier = a new insect.", size=15)
    for r_i, row in enumerate(rows):
        for c_i, panel in enumerate(row):
            sheet.paste(panel, (c_i * (side + 6), 36 + r_i * (side + 36)))
    D.bar(d, w, sheet.height - 28, 28, "A = top row, B = bottom row  ·  answer in review.csv: A, B, both, "
                                       "neither or unsure", size=13)
    pic = out_dir / f"case_{n_case:03d}.png"
    sheet.save(pic)
    clip = ""
    if video:
        try:
            from ...videos.encode import Video
            out = out_dir / f"case_{n_case:03d}.mp4"
            vw = side * 2 + 6
            with Video(out, vw - vw % 2, side + 30, 1.0) as v:
                for _ in range(2):                             # twice round
                    for a, b in zip(*rows):
                        fr = Image.new("RGB", (vw - vw % 2, side + 30), D.NAVY)
                        fr.paste(a, (0, 0))
                        fr.paste(b, (side + 6, 0))
                        v.add(np.asarray(fr))
            clip = out.name
        except Exception:  # noqa: BLE001 - no video library: the picture is enough
            clip = ""
    return pic.name, clip


def review(settings, project: str, deployment: str, nights=None, n_nights: int = 3, cases: int = 60,
           agree_share: float = 0.25, out=None, source_root=None, bucket=None, seed: int = 1,
           video: bool = True) -> Path:
    """Make a review set: clips of where the two methods disagree (and some where they agree)."""
    from ...reporting.data import night_of
    from ...validation.media import Media
    _, rp, params, det, files = _run(settings, project, deployment)
    rows = T.with_empty_photos(det, files)
    simple, careful, c = compare(rows, params, rp.root, deployment)
    b_simple, b_careful = _boxes(simple), _boxes(careful)
    photos = (careful.drop_duplicates("image_path")[["image_path", "image_datetime"]]
              .assign(photo=lambda x: x["image_path"].astype(str).map(lambda k: Path(k.replace("\\", "/")).name)))
    photos["image_datetime"] = pd.to_datetime(photos["image_datetime"], errors="coerce")
    photos = photos.sort_values(["image_datetime", "photo"]).reset_index(drop=True)
    photos["night"] = night_of(photos["image_datetime"])
    c = c.merge(photos[["photo", "night"]], on="photo", how="left")
    busy = c.groupby("night").size().sort_values(ascending=False)
    chosen = list(nights) if nights else busy.index[:n_nights].tolist()
    c = c[c["night"].isin(chosen)].reset_index(drop=True)
    pick = _pick(c, cases, agree_share, seed)
    out = Path(out) if out else rp.root / "tracking_review"
    (out / "_key").mkdir(parents=True, exist_ok=True)
    order = photos["photo"].tolist()
    times = dict(zip(photos["photo"], photos["image_datetime"]))
    src = dict(zip(photos["photo"], photos["image_path"]))
    files_by = files.assign(photo=files["source_key"].astype(str).map(lambda k: Path(k.replace("\\", "/")).name))
    bucket_of = dict(zip(files_by["photo"], files_by.get("bucket_name", pd.Series([None] * len(files_by)))))
    rng = random.Random(seed)
    sheet, key = [], []
    print(f"{len(c):,} insects on {len(chosen)} night(s) ({', '.join(chosen)}): the methods disagree on "
          f"{int((~c['agree']).sum()):,}. Making {len(pick)} cases in {out} ...", flush=True)
    from PIL import Image
    with Media(settings, "images", bucket, source_root) as m:
        cache: dict = {}

        def get(ph):
            if ph not in cache:
                path = m.get({"image_path": src[ph], "source_key": src[ph], "deployment_id": deployment,
                              "bucket": bucket_of.get(ph)})
                cache[ph] = Image.open(path).convert("RGB")
                m.done_with(path)
                if len(cache) > 12:
                    cache.pop(next(iter(cache)))
            return cache[ph]

        for n, case in enumerate(pick.itertuples(), start=1):
            a_is = rng.choice(["simple", "careful"])
            sets = [("A", b_simple if a_is == "simple" else b_careful),
                    ("B", b_careful if a_is == "simple" else b_simple)]
            pic, clip = make_case(case, n, order, times, get, sets, out, video=video)
            if not pic:
                continue
            sheet.append({"case": n, "picture": pic, "clip": clip, "night": case.night,
                          "time": f"{times[case.photo]:%H:%M:%S}", "answer": "", "note": ""})
            key.append({"case": n, "A": a_is, "B": "careful" if a_is == "simple" else "simple", "kind": case.kind,
                        "photo": case.photo, "crop": case.crop, "simple_link": case.simple,
                        "careful_link": case.careful})
            if n % 10 == 0:
                print(f"  {n} of {len(pick)}", flush=True)
    pd.DataFrame(sheet).to_csv(out / "review.csv", index=False)
    pd.DataFrame(key).to_csv(out / "_key" / "answer_key.csv", index=False)
    (out / "README.txt").write_text(INSTRUCTIONS.format(n=len(sheet), deployment=deployment), encoding="utf-8")
    print(f"Done: {len(sheet)} cases. Open {out / 'README.txt'} to start, and fill in {out / 'review.csv'}.")
    return out


INSTRUCTIONS = """Checking the tracking of {deployment}: {n} cases

Each case is a picture (case_NNN.png) and, if your computer could make it, a short clip (case_NNN.mp4) of the
same photos. Each shows a few photos in time order, close up, twice: A in the top row (left in the clip) and
B in the bottom row (right). A and B are two ways of tracking; which is which changes from case to case.

The question is always the same: in the last photos, one insect is marked 'this one' (orange). In the earlier
photos, each way outlines in orange the insect it thinks is the same individual. If there is no orange box
earlier, that way thinks 'this one' is a new insect. Other insects have other colours.

Write in the answer column of review.csv:
  A        A is right and B is wrong
  B        B is right and A is wrong
  both     both are right (often A and B look the same)
  neither  both are wrong
  unsure   you can't tell (e.g. a moth that flew off and came back: we can't know either)
and anything useful in note (e.g. 'two moths touching', 'blurred').

Don't open the _key folder until you've finished. Then: cehbio tracks score "<this folder>"
"""


# ------------------------------------------------------------------ the score
def score(folder) -> pd.DataFrame:
    folder = Path(folder)
    s = pd.read_csv(folder / "review.csv", dtype=str).fillna("")
    k = pd.read_csv(folder / "_key" / "answer_key.csv", dtype=str).fillna("")
    d = s.merge(k, on="case")
    d["answer"] = d["answer"].str.strip().str.lower().map(lambda a: ANSWERS.get(a, "?"))
    bad = d[d["answer"] == "?"]
    if len(bad):
        print(f"NOTE: {len(bad)} answers aren't A, B, both, neither or unsure (cases "
              f"{', '.join(bad['case'].head(10))}): left out.")
    done = d[d["answer"].isin(["A", "B", "both", "neither"])]
    unsure = int((d["answer"] == "unsure").sum())
    rows = []
    for method in ("simple", "careful"):
        right = [(a == "both") or (a in ("A", "B") and r[a] == method) for a, (_, r) in zip(done["answer"],
                                                                                          done.iterrows())]
        done = done.assign(**{f"{method}_right": right})
    for kind in ("disagree", "agree", "all"):
        x = done if kind == "all" else done[done["kind"] == kind]
        if not len(x):
            continue
        rows.append({"cases": {"disagree": "where the methods disagree", "agree": "where they agree",
                               "all": "all"}[kind], "answered": len(x),
                     "simple right": f"{x['simple_right'].mean():.0%}", "careful right": f"{x['careful_right'].mean():.0%}"})
    out = pd.DataFrame(rows)
    # careful's mistakes, by kind: a split counts an insect twice, a wrong join misses one
    cw = done[~done["careful_right"]]
    split = int(cw["careful_link"].eq("").sum())
    print(out.to_string(index=False))
    print(f"\n{len(done)} cases answered, {unsure} unsure, {int((d['answer'] == '').sum())} not answered yet.")
    if len(cw):
        print(f"Careful tracking's mistakes: {split} new tracks that should have been joined (the insect counted "
              f"twice), {len(cw) - split} joins that were wrong.")
    out.to_csv(folder / "score.csv", index=False)
    done.to_csv(folder / "_key" / "answers_with_key.csv", index=False)
    return out


# ------------------------------------------------------------------ the command
def add_command(sub, common) -> None:
    import argparse
    t = sub.add_parser("tracks", parents=[common], help="moths: track a finished run again, or check tracking by eye",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ts = t.add_subparsers(dest="tracks_command", required=True)
    r = ts.add_parser("redo", help="track a finished run again (e.g. --set tracking=careful): no models, seconds")
    r.add_argument("--project", required=True)
    r.add_argument("--deployment", required=True)
    r.add_argument("--set", action="append", metavar="NAME=VALUE",
                   help="tracking=simple|careful, tracking_max_missed=2, tracking_max_move=1, track_cost_threshold=1")
    v = ts.add_parser("review", help="clips of where the two tracking methods disagree, to check by eye")
    v.add_argument("--project", required=True)
    v.add_argument("--deployment", required=True)
    v.add_argument("--night", nargs="+", help="these nights (default: the busiest)")
    v.add_argument("--nights", type=int, default=3, help="how many of the busiest nights (default 3)")
    v.add_argument("--cases", type=int, default=60, help="how many cases (default 60)")
    v.add_argument("--agree-share", type=float, default=0.25,
                   help="share of cases where the methods agree, to catch mistakes both make (default 0.25)")
    v.add_argument("--no-video", action="store_true", help="pictures only")
    v.add_argument("--source-root", nargs="+", help="folder(s) with copies of the photos")
    v.add_argument("--bucket", help="object-store bucket with the photos")
    v.add_argument("--out", help="folder for the review (default: the deployment's tracking_review/)")
    v.add_argument("--seed", type=int, default=1)
    s = ts.add_parser("score", help="how often each method was right, from a filled-in review")
    s.add_argument("folder", help="the review folder (with review.csv)")

    def go(a):
        from ...settings import Settings
        st = Settings.load(getattr(a, "profile", None))
        if a.tracks_command == "redo":
            redo(st, a.project, a.deployment, _set(a.set))
        elif a.tracks_command == "review":
            review(st, a.project, a.deployment, a.night, a.nights, a.cases, a.agree_share, a.out, a.source_root,
                   a.bucket, a.seed, not a.no_video)
        else:
            score(a.folder)
    t.set_defaults(func=go)
