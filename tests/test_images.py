"""Images pipeline: everything that runs without the models (no PyTorch needed)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from ceh_biomonitoring import chunks, devices, modelstore, pipelines
from ceh_biomonitoring.pipelines.images import (image_datetime, model_list, recording_session,
                                                species_model_for)
from ceh_biomonitoring.pipelines.images import filters as F
from ceh_biomonitoring.pipelines.images import tracking as T


def test_nights_and_dates():
    assert recording_session(datetime(2026, 8, 6, 2, 53)) == "2026-08-05"     # before noon: previous night
    assert recording_session(datetime(2026, 8, 6, 21, 0)) == "2026-08-06"
    assert image_datetime("ami-mini-20250428T210338.jpg") == datetime(2025, 4, 28, 21, 3, 38)
    assert image_datetime("dep1/snapshot_images/20240725204340-snapshot.jpg") == datetime(2024, 7, 25, 20, 43, 40)
    lep = devices.get("lepisense")
    assert image_datetime("site/123456789012345-20260806T025318.jpg", lep) == datetime(2026, 8, 6, 2, 53, 18)


def test_whole_nights_go_in_one_chunk_in_time_order():
    p = pipelines.get("images")
    keys = ["20240725230000-snapshot.jpg", "20240726020000-snapshot.jpg", "20240725210000-snapshot.jpg",
            "20240726220000-snapshot.jpg", "no-date.jpg"]
    groups = p.group_files(keys)
    assert groups == [["20240725210000-snapshot.jpg", "20240725230000-snapshot.jpg", "20240726020000-snapshot.jpg"],
                      ["20240726220000-snapshot.jpg"], ["no-date.jpg"]]
    assert chunks.pack(groups, 3) == [groups[0], groups[1] + groups[2]]
    assert chunks.pack([["a"] * 5], 2) == [["a", "a"], ["a", "a"], ["a"]]          # only a huge night is split


def test_region_picks_species_model():
    assert species_model_for("UK") == "moth-species-uk-v3"
    assert species_model_for("costa rica") == "moth-species-costa-rica-v3"
    with pytest.raises(SystemExit):
        species_model_for("atlantis")
    ml = model_list()
    for name, m in ml["models"].items():                       # every file is pinned by a checksum
        for f in m["files"].values():
            assert len(f["sha256"]) == 64 and f["bytes"] > 0, name
        if m["stage"] == "species" and m.get("kind") != "mambo":
            assert set(m["files"]) == {"weights", "labels"} and m["files"]["weights"]["asset"].startswith(name)
    assert "global" not in {species_model_for(r) for r in ("uk", "anguilla")}   # the global model is never a region's
    with pytest.raises(SystemExit):
        species_model_for("global")


def test_costs_match_amber_inferences():
    a = {"embedding": np.array([1.0, 0.0]), "box": [0, 0, 9, 9], "image_size": (100, 100), "crop": "crop_1"}
    b = {"embedding": np.array([1.0, 0.0]), "box": [0, 0, 9, 9], "image_size": (100, 100), "crop": "crop_1"}
    c = T.cost(a, b)
    assert c["total_cost"] == pytest.approx(0.0)
    far = {**b, "box": [80, 80, 89, 89], "embedding": np.array([0.0, 1.0])}
    c = T.cost(a, far)
    assert c["cnn_cost"] == pytest.approx(1.0) and c["iou_cost"] == 1.0
    assert c["dist_ratio_cost"] == pytest.approx(np.hypot(80, 80) / np.hypot(100, 100))
    m = T.best_match([a, {**far, "crop": "crop_2"}], "prev.jpg", b, "crop_1")
    assert m["best_match_crop"] == "crop_1" and m["previous_image"] == "prev.jpg"
    assert T.best_match([], None, b, "crop_3")["best_match_crop"] == T.NO_PREVIOUS
    assert "No embedding" in T.best_match([a], "prev.jpg", None, "crop_4")["best_match_crop"]


def test_tracks_link_across_photos():
    rows = pd.DataFrame([
        {"image_path": "d/1.jpg", "image_datetime": "2026-01-01 21:00:00", "crop_status": "crop_1",
         "previous_image": None, "best_match_crop": T.NO_PREVIOUS, "total_cost": None, "class_name": "moth"},
        {"image_path": "d/2.jpg", "image_datetime": "2026-01-01 21:02:00", "crop_status": "crop_1",
         "previous_image": "1.jpg", "best_match_crop": "crop_1", "total_cost": 0.4, "class_name": "moth"},
        {"image_path": "d/3.jpg", "image_datetime": "2026-01-01 21:04:00", "crop_status": "crop_1",
         "previous_image": "2.jpg", "best_match_crop": "crop_1", "total_cost": 1.6, "class_name": "moth"},
        {"image_path": "d/4.jpg", "image_datetime": "2026-01-01 21:06:00", "crop_status": T.NO_DETECTION},
    ])
    ready, tracks = T.build_tracks(rows, 1.0)
    ids = ready.set_index("image_path")["track_id"]
    assert ids["d/1.jpg"] == ids["d/2.jpg"] != ids["d/3.jpg"] and pd.isna(ids["d/4.jpg"])
    assert list(ready["tracking_decision"]) == ["new_track_missing_tracking", "linked_to_previous_track",
                                                "new_track_cost_above_threshold", "no_detection"]
    assert len(tracks) == 2 and tracks["track_length_images"].max() == 2


def test_filter_rules(tmp_path):
    f = tmp_path / "f.yml"
    f.write_text("""filters:
  - {name: gecko, when: {relative_area_min: 0.02, aspect_min: 2.5}}
  - {name: rig, action: remove, when: {filename_matches: "^ami-mini-", zone: [0.36, 0.18, 0.66, 0.50]}}
  - {name: leaf, stage: order, when: {order_name: [Vegetation]}}
""")
    rules = F.load_rules(str(f))
    gecko = {"x_min": 0, "y_min": 0, "x_max": 300, "y_max": 100, "box_score": 0.9, "filename": "x.jpg"}
    assert F.apply(rules, "detection", gecko, 1000, 1000) == (False, ["gecko"])
    rig = {"x_min": 480, "y_min": 300, "x_max": 520, "y_max": 340, "box_score": 0.9, "filename": "ami-mini-1.jpg"}
    assert F.apply(rules, "detection", rig, 1000, 1000) == (True, ["rig"])
    assert F.apply(rules, "order", {**rig, "order_name": "Vegetation"}, 1000, 1000) == (False, ["leaf"])
    bad = tmp_path / "bad.yml"
    bad.write_text("filters:\n  - {name: x, when: {order_name: [Araneae]}}\n")      # order rule at detection stage
    with pytest.raises(SystemExit):
        F.load_rules(str(bad))


def test_mask(tmp_path):
    from PIL import Image
    a = np.full((100, 200), 255, np.uint8)
    a[:, :50] = 0                                              # left quarter: ignore
    Image.fromarray(a).save(tmp_path / "m.png")
    m = F.Mask(str(tmp_path / "m.png"))
    assert m.ignored((0, 0, 40, 40), 400, 200)                 # mask is rescaled to the photo
    assert not m.ignored((300, 0, 340, 40), 400, 200)
    assert m.ignored((60, 0, 120, 40), 400, 200)               # 2/3 of the box is in the black area
    assert not F.Mask(str(tmp_path / "m.png"), overlap=0.9).ignored((60, 0, 120, 40), 400, 200)


def test_mask_suggest(tmp_path):
    from PIL import Image
    from ceh_biomonitoring.pipelines.images import masktool
    Image.new("RGB", (400, 300)).save(tmp_path / "photo.jpg")
    det = pd.DataFrame([{"source_key": f"{i}.jpg", "x_min": 10, "y_min": 10, "x_max": 60, "y_max": 60}
                        for i in range(10)] + [{"source_key": "0.jpg", "x_min": 300, "y_min": 200,
                                                "x_max": 320, "y_max": 220}])
    det.to_parquet(tmp_path / "det.parquet")
    r = masktool.suggest(tmp_path / "det.parquet", tmp_path / "photo.jpg", tmp_path / "mask.png", 0.5)
    m = F.Mask(r["mask"])
    assert m.ignored((15, 15, 55, 55), 400, 300) and not m.ignored((300, 200, 320, 220), 400, 300)
    assert (tmp_path / "mask_preview.jpg").exists()


def test_modelstore_finds_local_copy_and_checks_it(tmp_path, monkeypatch):
    from ceh_biomonitoring.settings import Settings
    team = tmp_path / "team_models" / "species" / "weights"
    team.mkdir(parents=True)
    (team / "w.pt").write_bytes(b"weights")
    good = hashlib.sha256(b"weights").hexdigest()
    s = Settings.load(profile="local", settings_file=tmp_path / "none.yml",
                      overrides={"models": {"cache_dir": str(tmp_path / "cache"),
                                            "search_dirs": [str(tmp_path / "team_models")]}})
    ml = {"models": {"m": {"files": {"weights": {"name": "w.pt", "bytes": 7, "sha256": good}}}}}
    assert modelstore.fetch(s, ml, "m", "weights") == team / "w.pt"
    modelstore._INDEX.clear()
    ml["models"]["m"]["files"]["weights"]["sha256"] = "0" * 64              # wrong file: not used, not downloadable
    assert modelstore.fetch(s, ml, "m", "weights") is None
    with pytest.raises(SystemExit):
        modelstore.fetch(s, ml, "nope", "weights")


def test_one_species_per_track_outvotes_an_odd_photo():
    """The same moth in 4 photos, named 3 different ways: the track gets the species the photos support most."""
    def row(i, names, scores, track_cost):
        r = {"image_path": f"d/{i}.jpg", "image_datetime": f"2026-01-01 21:0{i}:00", "crop_status": "crop_1",
             "previous_image": f"{i - 1}.jpg" if i > 1 else None,
             "best_match_crop": "crop_1" if i > 1 else T.NO_PREVIOUS, "total_cost": track_cost, "class_name": "moth"}
        for k, (n, s) in enumerate(zip(names, scores), 1):
            r[f"regional_species_rank_{k}_name"], r[f"regional_species_rank_{k}_confidence"] = n, s
        return r
    rows = pd.DataFrame([
        row(1, ["Noctua pronuba", "Noctua comes"], [0.6, 0.3], None),
        row(2, ["Noctua comes", "Noctua pronuba"], [0.45, 0.4], 0.3),     # odd photo
        row(3, ["Noctua pronuba", "Noctua comes"], [0.7, 0.2], 0.3),
        row(4, ["Xestia c-nigrum", "Noctua pronuba"], [0.5, 0.35], 0.3),  # another odd photo
        {"image_path": "d/9.jpg", "image_datetime": "2026-01-01 22:00:00", "crop_status": "crop_1",
         "previous_image": None, "best_match_crop": "x", "total_cost": None, "class_name": "nonmoth"},
    ])
    ready, tracks = T.build_tracks(rows, 1.0)
    t = tracks.set_index("track_id")
    moth = ready.loc[ready.image_path == "d/1.jpg", "track_id"].iloc[0]
    assert t.loc[moth, "track_species"] == "Noctua pronuba"
    assert t.loc[moth, "track_species_score"] == pytest.approx((0.6 + 0.4 + 0.7 + 0.35) / 4, abs=1e-4)
    assert t.loc[moth, "track_species_agreement"] == 0.5 and t.loc[moth, "track_species_names"] == 3
    assert t.loc[moth, "track_species_photos"] == 4
    assert t.loc[moth, "regional_species_rank_1_name"] == "Noctua pronuba"          # the old column is unchanged
    assert (ready.loc[ready.track_id == moth, "track_species"] == "Noctua pronuba").all()
    assert list(ready.loc[ready.track_id == moth, "regional_species_rank_1_name"]) == \
        ["Noctua pronuba", "Noctua comes", "Noctua pronuba", "Xestia c-nigrum"]      # per-photo guesses kept
    other = ready.loc[ready.image_path == "d/9.jpg", "track_id"].iloc[0]
    assert pd.isna(t.loc[other, "track_species"])


def test_after_combine_builds_analysis_ready_and_tracks(tmp_path):
    p = pipelines.get("images")
    det = pd.DataFrame([
        {"source_key": "d/1.jpg", "image_path": "d/1.jpg", "image_datetime": "2026-01-01 21:00:00",
         "crop_status": "crop_1", "class_name": "moth", "previous_image": None,
         "best_match_crop": T.NO_PREVIOUS, "total_cost": None},
        {"source_key": "d/2.jpg", "image_path": "d/2.jpg", "image_datetime": "2026-01-01 21:02:00",
         "crop_status": "crop_1", "class_name": "moth", "previous_image": "1.jpg",
         "best_match_crop": "crop_1", "total_cost": 0.2}])
    files = pd.DataFrame([{"source_key": "d/3.jpg", "status": "no_detections",
                           "image_datetime": "2026-01-01 21:04:00"}])
    qa = p.after_combine(tmp_path, "dep1", det, files, p.params())
    assert qa["n_crops"] == 2 and qa["n_tracks"] == 1
    ready = pd.read_parquet(tmp_path / "dep1_analysis_ready.parquet")
    assert len(ready) == 3 and (ready["crop_status"] == T.NO_DETECTION).sum() == 1
    assert (tmp_path / "dep1_tracks.parquet").exists()


def test_newest_model_is_the_default():
    from ceh_biomonitoring.pipelines.images import latest, resolve
    assert latest("detector") == "insect-detector-flatbug-m-v2"
    assert latest("order") == "insect-order-v2" and latest("binary") == "moth-vs-nonmoth-v2"
    assert resolve("latest", "order") == "insect-order-v2" and resolve("insect-order-v2", "order") == "insect-order-v2"
    ml = {"models": {"a-v1": {"stage": "species", "region": "x", "released": "2024-01-01"},
                     "a-v10": {"stage": "species", "region": "x", "released": "2026-01-01"},
                     "a-v9": {"stage": "species", "region": "x", "released": "2025-01-01"}}}
    assert species_model_for("x", ml) == "a-v10"                 # by release date, not by name
    for m in model_list()["models"].values():
        if m["stage"] == "species":                              # all non-commercial (MAMBO also share-alike)
            assert m["licence"].startswith("CC BY-NC 4.0" if m.get("kind") != "mambo" else "CC BY-NC-SA 4.0")


def test_outline_measurements():
    from ceh_biomonitoring.pipelines.images import outline
    rect = [(0, 0), (40, 0), (40, 10), (0, 10)]
    m = outline.measure(rect)
    assert m["outline_area_px"] == pytest.approx(400) and m["outline_length_px"] == pytest.approx(40)
    assert m["outline_width_px"] == pytest.approx(10)
    c, s_ = np.cos(np.pi / 6), np.sin(np.pi / 6)                 # same insect, turned 30 degrees
    rot = [(x * c - y * s_, x * s_ + y * c) for x, y in rect]
    m2 = outline.measure(rot)
    assert m2["outline_length_px"] == pytest.approx(40) and m2["outline_width_px"] == pytest.approx(10)
    cols = outline.columns(rect, pixels_per_mm=10)
    assert cols["outline_length_mm"] == pytest.approx(4) and cols["outline_area_mm2"] == pytest.approx(4)
    assert json.loads(cols["outline"])[1] == [40, 0]


def test_flatbug_outline_layout_is_read_correctly():
    torch = pytest.importorskip("torch")
    from ceh_biomonitoring.pipelines.images import nets

    class Fake:
        def __call__(self, path):
            class R:
                json_data = {"boxes": [[10, 20, 50, 40]], "confs": [0.9], "classes": [0],
                             "contours": [torch.tensor([[10.0, 50, 50, 10], [20.0, 20, 40, 40]])]}
            return R()
    (row,) = nets.detect_flatbug(Fake(), "x.jpg")
    assert row[6] == [[10, 20], [50, 20], [50, 40], [10, 40]]


def test_circle_masks_from_masks_json(tmp_path):
    table = {"pembs-foxs-farm": {"image_size": [2592, 1944], "circles": [
        {"label": "light housing", "x": 1207, "y": 649, "r": 316},
        {"label": "left screw", "x": 872, "y": 649, "r": 55}]}}
    f = tmp_path / "masks.json"
    f.write_text(json.dumps(table))
    m = F.load_mask(str(f))
    assert isinstance(m, F.SiteMasks)
    photo = m.for_photo("images/pembs-foxs-farm/123-20260714T230849.jpg")
    assert photo.ignored((1150, 600, 1250, 700), 2592, 1944)          # centre in the light housing
    assert not photo.ignored((100, 100, 200, 200), 2592, 1944)
    assert photo.ignored((575, 300, 625, 350), 1296, 972)              # half-size photos: circles scale
    assert m.for_photo("images/other-farm/x.jpg") is None
    one = tmp_path / "one.json"
    one.write_text(json.dumps(table["pembs-foxs-farm"]))
    assert isinstance(F.load_mask(str(one)), F.CircleMask)
    assert F.load_mask(str(f), site="pembs-foxs-farm").for_photo("anything/x.jpg") is not None


def test_detector_precision_defaults_to_full():
    p = pipelines.get("images")
    assert p.defaults["detector_precision"] == "float32"


def test_photos_that_end_early_are_read_and_marked(tmp_path):
    """SD-card errors leave JPEGs cut short: read what's there instead of setting the photo aside."""
    from PIL import Image
    from ceh_biomonitoring.pipelines.images import open_photo
    whole = tmp_path / "whole.jpg"
    Image.new("RGB", (400, 300), (200, 50, 50)).save(whole, quality=90)
    cut = tmp_path / "cut.jpg"
    cut.write_bytes(whole.read_bytes()[: int(whole.stat().st_size * 0.6)])
    im, repaired = open_photo(whole)
    assert im.size == (400, 300) and not repaired
    im, repaired = open_photo(cut)
    assert im.size == (400, 300) and repaired
    junk = tmp_path / "junk.jpg"
    junk.write_bytes(b"not a photo at all")
    with pytest.raises(OSError):
        open_photo(junk)
    from ceh_biomonitoring.validation.platforms.mothbot import _open_photo
    assert _open_photo(cut)[0].size == (400, 300)


def _board_with_ring(x=1300, y=700, r=316, size=(2592, 1944), fog=False):
    """A white board with the dark ring housing, its bright LED board inside and two screws."""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", size, (150, 150, 150) if fog else (235, 235, 230))
    d = ImageDraw.Draw(im)
    dark = (95, 95, 95) if fog else (25, 25, 25)
    d.ellipse([x - r, y - r, x + r, y + r], fill=dark)
    d.ellipse([x - 0.5 * r, y - 0.5 * r, x + 0.5 * r, y + 0.5 * r], fill=(250, 250, 250))
    for sx in (x - 1.2 * r, x + 1.2 * r):
        d.ellipse([sx - 0.08 * r, y - 0.08 * r, sx + 0.08 * r, y + 0.08 * r], fill=dark)
    return im


def test_ring_light_is_found_in_the_photo():
    pytest.importorskip("cv2")
    from ceh_biomonitoring.pipelines.images import ringlight as RL
    for fog in (False, True):
        x, y, r = RL.find_ring(_board_with_ring(fog=fog))
        assert abs(x - 1300) < 30 and abs(y - 700) < 30 and abs(r - 316) < 40, (fog, x, y, r)
    x, y, r = RL.find_ring(_board_with_ring(x=650, y=480, r=160, size=(1296, 972)))     # smaller photos
    assert abs(x - 650) < 20 and abs(r - 160) < 25
    from PIL import Image
    assert RL.find_ring(Image.new("RGB", (2592, 1944), (200, 200, 200))) is None      # nothing there
    night = RL.night_ring([_board_with_ring(), _board_with_ring(x=1310), _board_with_ring(x=200, y=1500)])
    assert night["source"] == "found" and abs(night["x"] - 1305) < 30


def test_only_boxes_on_the_ring_are_removed():
    from ceh_biomonitoring.pipelines.images import ringlight as RL
    ring = {"x": 1300, "y": 700, "r": 316}
    assert RL.part((1000, 400, 1600, 1000), ring) == "ring light"         # the housing boxed whole
    assert RL.part((1280, 680, 1330, 730), ring) == "light board"         # a bit of the LED board
    assert RL.part((900, 680, 940, 720), ring) == "screw"                 # left screw, 1.2 R away
    assert RL.part((1100, 980, 1180, 1060), ring) is None                 # a moth on the edge of the ring
    assert RL.part((100, 100, 200, 200), ring) is None                    # a moth on the board
    assert RL.part((840, 620, 1000, 780), ring) is None                   # too big for a screw: a moth on it
    assert RL.part((1280, 680, 1330, 730), None) is None
    rings = RL.fill({"2026-05-11": {**ring, "source": "found"}}, ["2026-05-11", "2026-05-12", "2026-06-30"])
    assert rings["2026-06-30"]["source"] == "from 2026-05-11" and rings["2026-05-12"]["x"] == 1300


def test_ring_light_is_on_for_lepisense_and_ring_boxes_skip_labelling():
    from ceh_biomonitoring.validation import units as U
    assert devices.get("lepisense")["params"]["images"]["ring_light"] == "auto"
    assert pipelines.get("images").params(devices.pipeline_params(devices.get("lepisense"), "images"))[
        "ring_light"] == "auto"
    rows = pd.DataFrame({"image_path": ["a.jpg"] * 3, "deployment_id": ["d"] * 3, "x_min": [1, 1, 1],
                         "y_min": [1, 1, 1], "x_max": [50, 50, 50], "y_max": [50, 50, 50],
                         "class_name": ["moth"] * 3, "order_name": ["Lepidoptera"] * 3,
                         U.SPECIES: ["Noctua pronuba"] * 3, U.SCORE: [0.9] * 3, "track_id": ["t1", "t2", "t3"],
                         "image_datetime": ["2026-05-11 23:00:00"] * 3,
                         "masked_as": [None, "screw", None], "masked": [False, False, True]})
    assert len(U.image_units(rows)) == 1


def test_no_compiler_switches_torch_compile_off(monkeypatch):
    from ceh_biomonitoring.pipelines import images
    monkeypatch.delenv("TORCHDYNAMO_DISABLE", raising=False)
    monkeypatch.delenv("TORCH_COMPILE_DISABLE", raising=False)
    monkeypatch.setattr("shutil.which", lambda c: None)
    images.no_compiler_fallback()
    import os
    assert os.environ["TORCHDYNAMO_DISABLE"] == "1" and os.environ["TORCH_COMPILE_DISABLE"] == "1"


def test_ring_light_not_found_warns(tmp_path, capsys):
    from ceh_biomonitoring.pipelines.images import ringlight
    d = tmp_path / "chunks" / "c1_keep" / "ring_light"
    d.mkdir(parents=True)
    (d / "rings.json").write_text(json.dumps({"2026-06-01": None}))
    out = ringlight.after_combine(tmp_path, "dep1")
    assert out["ring_light"]["found_directly"] == 0 and "mask" in out["ring_light"]["warning"]
    assert "WARNING" in capsys.readouterr().out


def _list(tmp_path):
    f = tmp_path / "list.csv"
    pd.DataFrame({"species": ["Noctua pronuba", "Noctua pronuba", "Agrotis exclamationis"],
                  "month": [6, 7, 7], "likelihood": ["expected", "expected", "expected"]}).to_csv(f, index=False)
    return f


def test_reweight_keeps_unlisted_species_but_favours_expected(tmp_path):
    from ceh_biomonitoring.species_lists import SpeciesList, norm, rank_with_list
    sl = SpeciesList(_list(tmp_path))
    names = ["Spodoptera exigua", "Noctua pronuba", "Agrotis exclamationis"]
    normed = [norm(n) for n in names]
    # remove: the migrant can't be guessed
    top = rank_with_list(names, [0.6, 0.3, 0.1], normed, sl, 6, "remove", True, (1, .5, .1), 3)
    assert [n for n, _ in top] == ["Noctua pronuba"]
    # reweight: a close call goes to the expected species...
    top = rank_with_list(names, [0.6, 0.3, 0.1], normed, sl, 6, "reweight", True, (1, .5, .1), 3)
    assert top[0][0] == "Noctua pronuba" and abs(sum(s for _, s in top) - 1) < 1e-9
    assert "Spodoptera exigua" in [n for n, _ in top]          # still there, just lower
    # ...but a very sure migrant still wins
    top = rank_with_list(names, [0.98, 0.01, 0.01], normed, sl, 6, "reweight", True, (1, .5, .1), 3)
    assert top[0][0] == "Spodoptera exigua"
    # in July Agrotis is expected (1), in June it is only on the list (0.5)
    june = dict(rank_with_list(names, [0, .5, .5], normed, sl, 6, "reweight", True, (1, .5, .1), 3))
    assert june["Noctua pronuba"] > june["Agrotis exclamationis"]


def test_sure_flags():
    from ceh_biomonitoring.pipelines.images.tracking import add_sure
    ready = pd.DataFrame({"track_id": ["T1", "T2"], "regional_species_rank_1_confidence": [0.97, 0.5]})
    tracks = pd.DataFrame({"track_id": ["T1", "T2"], "track_species_score": [0.96, 0.9]})
    r, t = add_sure(ready, tracks, None)
    assert "species_sure" not in r
    r, t = add_sure(ready, tracks, 0.95)
    assert list(r["species_sure"]) == [True, False] and list(t["track_species_sure"]) == [True, False]


def test_apply_list_after_the_run(tmp_path):
    from ceh_biomonitoring.pipelines.images import relist
    d = tmp_path / "dep1"
    (d / "working" / "chunks" / "c1_keep").mkdir(parents=True)
    rows = [("p1.jpg", "crop_1", "T1"), ("p2.jpg", "crop_1", "T1"), ("p2.jpg", "crop_2", "T2")]
    ready = pd.DataFrame({"image_path": [r[0] for r in rows], "crop_status": [r[1] for r in rows],
                          "track_id": [r[2] for r in rows],
                          "image_datetime": pd.to_datetime(["2026-06-01 23:00", "2026-06-01 23:10", "2026-06-01 23:10"]),
                          "regional_species_rank_1_name": ["Spodoptera exigua"] * 3,
                          "regional_species_rank_1_confidence": [0.6] * 3,
                          "regional_species_rank_2_name": ["Noctua pronuba"] * 3,
                          "regional_species_rank_2_confidence": [0.3] * 3})
    ready.to_parquet(d / "dep1_analysis_ready.parquet")
    pd.DataFrame({"track_id": ["T1", "T2"], "regional_species_rank_1_name": ["Spodoptera exigua"] * 2,
                  "track_species": ["Spodoptera exigua"] * 2}).to_parquet(d / "dep1_tracks.parquet")
    ready.drop(columns="track_id").to_parquet(d / "dep1_detections.parquet")
    (d / "dep1_qa.json").write_text("{}")
    g = pd.DataFrame([{"image_path": p, "crop_status": c, "rank": i + 1, "species": sp, "score": sc}
                      for p, c, _ in rows for i, (sp, sc) in enumerate(
                          [("Spodoptera exigua", 0.6), ("Noctua pronuba", 0.3), ("Agrotis exclamationis", 0.1)])])
    g.to_parquet(d / "working" / "chunks" / "c1_keep" / "species_guesses.parquet")
    lst = _list(tmp_path)

    note = relist.apply(d, "dep1", str(lst), "remove")
    r = pd.read_parquet(d / "dep1_analysis_ready.parquet")
    assert set(r["regional_species_rank_1_name"]) == {"Noctua pronuba"}
    assert r["regional_species_rank_2_name"].isna().all()        # Agrotis isn't on the June list
    t = pd.read_parquet(d / "dep1_tracks.parquet")
    assert set(t["track_species"]) == {"Noctua pronuba"} and note["crops"] == 3
    assert pd.read_parquet(d / "dep1_detections.parquet")["regional_species_rank_1_name"].iloc[0] == "Noctua pronuba"
    assert json.loads((d / "dep1_qa.json").read_text())["species_list_applied"]["action"] == "remove"

    relist.apply(d, "dep1", str(lst), "reweight", (1, .5, .1), True, 0.95)
    r = pd.read_parquet(d / "dep1_analysis_ready.parquet")
    assert r["regional_species_rank_1_name"].iloc[0] == "Noctua pronuba"      # 0.3 vs 0.06: expected wins
    assert "species_sure" in r and not r["species_sure"].any()

    relist.apply(d, "dep1", None)                                  # back to the model's own guesses
    r = pd.read_parquet(d / "dep1_analysis_ready.parquet")
    assert r["regional_species_rank_1_name"].iloc[0] == "Spodoptera exigua"
    assert abs(r["regional_species_rank_1_confidence"].iloc[0] - 0.6) < 1e-6
