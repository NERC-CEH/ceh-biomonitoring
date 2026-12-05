"""Careful tracking (--set tracking=careful), on made-up photos: no models needed."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from ceh_biomonitoring.pipelines import images
from ceh_biomonitoring.pipelines.images import careful
from ceh_biomonitoring.pipelines.images import tracking as T

RNG = np.random.default_rng(1)
LOOKS = {k: RNG.normal(size=64) for k in "ABCD"}       # a fingerprint per individual


def _night(spec):
    """spec: one list per photo of (crop name, individual or None, x, y, w). Photos 5 minutes apart."""
    rows, fps = [], {}
    for i, crops in enumerate(spec):
        path = f"photo_{i:02d}.jpg"
        when = pd.Timestamp("2026-07-01 22:00") + pd.Timedelta(minutes=5 * i)
        if not crops:
            rows.append({"image_path": path, "image_datetime": when, "crop_status": T.NO_DETECTION})
        for name, who, x, y, w in crops:
            rows.append({"image_path": path, "image_datetime": when, "crop_status": name, "x_min": x, "y_min": y,
                         "x_max": x + w, "y_max": y + w, "class_name": "moth"})
            if who:
                fps[(path, name)] = LOOKS[who] + RNG.normal(scale=0.05, size=64)
    return pd.DataFrame(rows), fps


def _tracks(ready, crop_names):
    r = ready.set_index(["image_path", "crop_status"])
    return [r.loc[k, "track_id"] for k in crop_names]


def test_two_moths_side_by_side_stay_apart():
    spec = [[("c0", "A", 100, 100, 50), ("c1", "B", 160, 100, 50)] for _ in range(4)]
    ready, tracks = careful.build_tracks(*_night(spec))
    assert len(tracks) == 2
    a = _tracks(ready, [(f"photo_{i:02d}.jpg", "c0") for i in range(4)])
    assert len(set(a)) == 1 and "Same insect" in ready["tracking_why"].iloc[-1]


def test_a_missed_photo_keeps_the_track():
    spec = [[("c0", "A", 100, 100, 50)], [("c0", "A", 102, 101, 50)], [], [("c0", "A", 103, 100, 50)]]
    ready, tracks = careful.build_tracks(*_night(spec))
    assert len(tracks) == 1
    last = ready[ready["image_path"] == "photo_03.jpg"].iloc[0]
    assert last["tracking_decision"] == "linked_after_missed_photos" and "1 photo missed" in last["tracking_why"]
    # the simple method splits it in two
    _, simple = T.build_tracks(_with_simple_matches(*_night(spec)), 1.0)
    assert len(simple) == 2


def test_a_moth_that_flies_off_and_back_is_new_but_flagged():
    spec = [[("c0", "A", 100, 100, 50)], [("c0", "A", 101, 100, 50)], [], [],
            [("c0", "A", 600, 400, 50)]]
    ready, tracks = careful.build_tracks(*_night(spec))
    assert len(tracks) == 2                                          # counted as new: it can't be known
    back = ready[ready["image_path"] == "photo_04.jpg"].iloc[0]
    first = ready[ready["image_path"] == "photo_00.jpg"].iloc[0]["track_id"]
    assert back["possible_same_as"] == first and "may be the same moth" in back["tracking_why"]


def test_two_crops_never_join_one_track():
    # one moth, then two: the simple method can put both in its track, the careful one never does
    spec = [[("c0", "A", 100, 100, 50)], [("c0", "A", 100, 100, 50), ("c1", "B", 130, 100, 50)]]
    ready, tracks = careful.build_tracks(*_night(spec))
    second = ready[ready["image_path"] == "photo_01.jpg"]
    assert second["track_id"].nunique() == 2 and len(tracks) == 2


def test_an_insect_without_fingerprint_is_tracked_by_place_only_and_more_strictly():
    spec = [[("c0", None, 100, 100, 50)], [("c0", None, 105, 100, 50)], [("c0", None, 160, 100, 50)]]
    ready, tracks = careful.build_tracks(*_night(spec))
    assert len(tracks) == 2                    # 0.1 body lengths: linked; 0.8 (over half of 1): new
    assert "place and size only" in ready.iloc[1]["tracking_why"]


def test_a_different_looking_moth_in_the_same_place_is_new():
    spec = [[("c0", "A", 100, 100, 50)] for _ in range(25)] + [[("c0", "C", 100, 100, 50)]]
    ready, tracks = careful.build_tracks(*_night(spec))
    assert len(tracks) == 2 and "looks different" in ready.iloc[-1]["tracking_why"]
    assert ready.attrs["tracking"]["sure_links_used"] >= 20


def test_the_setting():
    assert images.tracking_method({}) == "simple" and images.tracking_method({"tracking": "Careful"}) == "careful"
    with pytest.raises(SystemExit):
        images.tracking_method({"tracking": "magic"})
    assert careful.settings({"tracking_max_missed": "3"})["max_missed"] == 3


def _with_simple_matches(rows, fps):
    """The simple method's per-crop best matches, as the run works them out."""
    rows = rows.copy()
    previous, prev_name = [], None
    out = []
    for path, g in rows.groupby("image_path", sort=True):
        cur = []
        for _, r in g.iterrows():
            if r["crop_status"] == T.NO_DETECTION:
                out.append({**r, **{k: None for k in T.MATCH_COLUMNS}})
                continue
            me = {"embedding": fps.get((path, r["crop_status"]), np.ones(64)), "crop": r["crop_status"],
                  "box": [r["x_min"], r["y_min"], r["x_max"], r["y_max"]], "image_size": (1000, 800)}
            out.append({**r, **T.best_match(previous, prev_name, me, r["crop_status"])})
            cur.append(me)
        previous, prev_name = cur, path
    return pd.DataFrame(out)


def test_review_compares_the_methods_and_scores_the_answers(tmp_path, monkeypatch):
    from PIL import Image

    from ceh_biomonitoring.pipelines.images import trackreview as R
    # one moth missed in photo 2: simple splits it, careful doesn't
    spec = [[("c0", "A", 100, 100, 50)], [("c0", "A", 102, 101, 50)], [], [("c0", "A", 103, 100, 50)]]
    rows, fps = _night(spec)
    rows = _with_simple_matches(rows, fps)
    monkeypatch.setattr(images, "make_tracks", lambda r, p, d, dep: careful.build_tracks(r, fps, p))
    simple, careful_ready, c = R.compare(rows, {}, tmp_path, "dep")
    assert (~c["agree"]).sum() == 1
    case = c[~c["agree"]].assign(kind="disagree", night="2026-07-01").iloc[0]
    order = sorted(rows["image_path"].unique())
    times = dict(zip(rows["image_path"], pd.to_datetime(rows["image_datetime"])))
    sets = [("A", R._boxes(simple)), ("B", R._boxes(careful_ready))]
    pic, clip = R.make_case(case, 1, order, times, lambda ph: Image.new("RGB", (800, 600), (40, 40, 40)), sets,
                            tmp_path, side=200, video=False)
    assert (tmp_path / pic).exists() and clip == ""
    # scoring: careful was A and right
    (tmp_path / "_key").mkdir()
    pd.DataFrame([{"case": 1, "picture": pic, "answer": "a"}, {"case": 2, "picture": "", "answer": "both"}]
                 ).to_csv(tmp_path / "review.csv", index=False)
    pd.DataFrame([{"case": 1, "A": "careful", "B": "simple", "kind": "disagree", "careful_link": "x"},
                  {"case": 2, "A": "simple", "B": "careful", "kind": "agree", "careful_link": "y"}]
                 ).to_csv(tmp_path / "_key" / "answer_key.csv", index=False)
    s = R.score(tmp_path).set_index("cases")
    assert s.loc["where the methods disagree", "careful right"] == "100%"
    assert s.loc["where the methods disagree", "simple right"] == "0%"
    assert s.loc["all", "careful right"] == "100%"
