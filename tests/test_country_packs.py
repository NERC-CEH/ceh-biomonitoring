"""Country packs: the reference bank, the "new species?" check and report levels, with a made-up model
(no PyTorch or MAMBO needed). Each made-up 'species' is a colour; the fingerprint is the crop's colour."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from PIL import Image

from ceh_biomonitoring.pipelines.images import packs
from ceh_biomonitoring.pipelines.images import species as SP

COLOURS = {"Noctua pronuba": (200, 40, 40), "Noctua comes": (40, 200, 40), "Agrotis puta": (40, 40, 200),
           "Xestia sp. A": (200, 200, 40)}


class ColourModel(SP.SpeciesModel):
    name, tta = "colour-v1", "none"

    def __init__(self):
        self.labels = list(COLOURS)
        self.tree = SP.Tree({k: k.split()[0] for k in COLOURS}, {"Noctua": "Noctuidae", "Agrotis": "Noctuidae",
                                                                  "Xestia": "Noctuidae"})

    def scores(self, crops, fingerprints=False):
        fp = []
        for c in crops:
            a = np.asarray(c, dtype=np.float32).reshape(-1, 3).mean(0)
            fp.append(np.concatenate([a, 255 - a, [60.0] * 4]))
        fp = np.array(fp, dtype=np.float32)
        p = np.full((len(crops), len(self.labels)), 1 / len(self.labels), dtype=np.float32)
        return p, p, fp


def _labels(tmp_path, n=12):
    rng = np.random.default_rng(0)
    rows = []
    for name, rgb in COLOURS.items():
        for i in range(n):
            col = tuple(int(np.clip(v + rng.normal(0, 6), 0, 255)) for v in rgb)
            f = tmp_path / f"{name.replace(' ', '_')}_{i}.png"
            Image.new("RGB", (32, 32), col).save(f)
            rows.append({"crop_path": f.name, "label": name, "night": f"2026-06-{i % 6 + 1:02d}",
                         "rank": "morphospecies" if " sp. " in name else "species"})
    f = tmp_path / "labels.csv"
    pd.DataFrame(rows).to_csv(f, index=False)
    return f


def test_build_and_use_a_pack(tmp_path):
    model = ColourModel()
    meta = packs.build(_labels(tmp_path), tmp_path / "pack", model, {}, "testland", unlisted_level="genus",
                       settings={"pca_dims": 4})
    assert meta["photos"] == 48 and meta["species_model"]["name"] == "colour-v1"
    assert meta["new_species"]["cutoff"] is not None
    pack = packs.load(tmp_path / "pack")
    pack.check("colour-v1", "none")
    with pytest.raises(SystemExit):
        pack.check("another-model", "none")                    # a bank only works with the model that made it

    # a red crop: the bank says Noctua pronuba, though the model can't tell
    fp = model.scores([Image.new("RGB", (32, 32), (198, 42, 41))], True)[2]
    votes, nearest = packs.bank_votes(pack, fp)
    assert max(votes[0], key=votes[0].get) == "Noctua pronuba" and nearest[0] > 0.99
    flag, _ = packs.new_species(pack, fp)
    assert not flag[0]

    params = {"species_approach": "hierarchical", "country_pack": str(tmp_path / "pack")}
    H = SP.Hierarchy(params, "colour-v1", "none", model.tree)
    after = {k: 0.25 for k in COLOURS}
    name, level, score, why, used = H.crop(after, votes[0], False)
    # its report level (worked out from the labels: 12 photos, always right) allows species
    assert (name, level) == ("Noctua pronuba", "species")
    lv = pd.read_csv(tmp_path / "pack" / "report_levels.csv")
    assert set(lv["level"]) == {"species"} and lv["why"].isna().all()
    # a species with no checked photos in the pack is held back at genus
    assert H.crop({"Noctua comes": 0.1, "Noctua janthe": 0.9}, {}, False)[:2] == ("Noctua", "genus")
    # a morphospecies the model has never heard of is still found by the bank
    fp_x = model.scores([Image.new("RGB", (32, 32), (201, 199, 38))], True)[2]
    v_x, _ = packs.bank_votes(pack, fp_x)
    assert max(v_x[0], key=v_x[0].get) == "Xestia sp. A"


def test_new_species_are_flagged_and_go_no_further_than_family(tmp_path):
    model = ColourModel()
    packs.build(_labels(tmp_path), tmp_path / "pack", model, {}, "testland", settings={"pca_dims": 4})
    pack = packs.load(tmp_path / "pack")
    odd = model.scores([Image.new("RGB", (32, 32), (130, 130, 130))], True)[2]       # grey: none of them
    flag, score = packs.new_species(pack, odd)
    assert flag[0] and score[0] > pack.meta["new_species"]["cutoff"]
    H = SP.Hierarchy({"country_pack": str(tmp_path / "pack")}, "colour-v1", "none", model.tree)
    name, level, _, _, _ = H.crop({"Noctua pronuba": 0.95, "Noctua comes": 0.05}, {}, True)
    assert level == "family" and name == "Noctuidae"


def test_a_pack_found_for_the_region_is_skipped_if_it_does_not_fit(tmp_path, monkeypatch):
    model = ColourModel()
    packs.build(_labels(tmp_path), tmp_path / "pack", model, {}, "testland", settings={"pca_dims": 4})
    monkeypatch.setattr(packs, "installed", lambda: {"testland": tmp_path / "pack"})
    H = SP.Hierarchy({"region": "testland"}, "colour-v1", "rotation", model.tree)       # extra views differ
    assert H.pack is None
    with pytest.raises(SystemExit):                                                      # asked for by name: stop
        SP.Hierarchy({"country_pack": "testland"}, "colour-v1", "rotation", model.tree)
    assert SP.Hierarchy({"region": "testland"}, "colour-v1", "none", model.tree).pack is not None


def test_report_levels_and_auto(tmp_path):
    model = ColourModel()
    lv = tmp_path / "levels.csv"
    pd.DataFrame({"name": ["Noctua pronuba"], "level": ["species"], "why": ["named right 90% of the time"]}).to_csv(lv, index=False)
    packs.build(_labels(tmp_path), tmp_path / "pack", model, {}, "testland", report_levels=lv,
                unlisted_level="genus", settings={"pca_dims": 4})
    pack = packs.load(tmp_path / "pack")
    assert packs.level_for(pack, "Noctua pronuba") == "species" and packs.level_for(pack, "Agrotis puta") == "genus"
    assert packs.level_for(None, "Agrotis puta") == "species"
    assert packs.find("none", "uk") is None
    assert packs.find("auto", "") is None
    with pytest.raises(SystemExit):
        packs.find("no-such-pack")


def test_folds_keep_nights_together():
    t = pd.DataFrame({"night": ["a", "a", "b", "c", "c", "d"], "site": [""] * 6})
    f = packs.folds(t, 3)
    assert f[0] == f[1] and f[3] == f[4]


def test_benchmark(tmp_path):
    from ceh_biomonitoring.pipelines.images import benchmark

    class Picky(ColourModel):            # names every crop Noctua pronuba, sure of it
        def scores(self, crops, fingerprints=False):
            p, e, fp = super().scores(crops, fingerprints)
            p = np.zeros_like(p)
            p[:, 0] = 0.9
            p[:, 1:] = 0.1 / (p.shape[1] - 1)
            return p, p, fp

    lst = tmp_path / "list.csv"
    pd.DataFrame({"species": ["Agrotis puta"]}).to_csv(lst, index=False)
    labels = _labels(tmp_path, n=4)
    s = benchmark.run(labels, tmp_path / "bench", {"species_list": str(lst), "species_list_action": "remove"}, Picky())
    got = dict(zip(s["measure"], s["share of crops"]))
    assert got["top guess right, no species list"] == pytest.approx(4 / 12, abs=0.001)    # morphospecies left out
    assert got["top guess right, with the species list"] == pytest.approx(4 / 12, abs=0.001)
    d = pd.read_csv(tmp_path / "bench" / "crops.csv")
    assert len(d) == 12 and set(d["top_with_list"]) == {"Agrotis puta"}

    s = benchmark.run(labels, tmp_path / "bench2", {"species_approach": "hierarchical", "country_pack": "none"}, Picky())
    got = dict(zip(s["measure"], s["share of crops"]))
    assert got["reported at species"] == 1.0 and got["  of which right"] == pytest.approx(4 / 12, abs=0.001)


def test_look_alike_groups_are_found_and_checked():
    # A and B are mixed up half the time but never with C; C is fine on its own
    keys = np.array(["A"] * 20 + ["B"] * 20 + ["C"] * 20)
    answer = np.array(["A", "B"] * 10 + ["B", "A"] * 10 + ["C"] * 20)
    ok = np.ones(60, bool)
    levels = pd.DataFrame({"name": ["A", "B", "C"], "level": ["family", "family", "species"],
                           "genus": ["Ga", "Gb", "Gc"], "family": ["F", "F", "F"], "expert_photos": [20, 20, 20],
                           "why": ["", "", ""], "short_why": ["", "", ""], "species_found": [0.5, 0.5, 1.0]})
    out = packs.add_look_alikes(levels, keys, answer, ok, SP.Tree({}, {}), 10)
    assert list(out["look_alike_group"]) == ["A / B", "A / B", ""]
    assert out.loc[0, "group_found"] == 1.0 and "look_alikes=yes" in out.loc[0, "why"]
    # if C is often taken for A too, A / B isn't reliable enough (73% right): the group grows to take in C
    answer2 = answer.copy()
    answer2[40:55] = "A"
    out = packs.add_look_alikes(levels, keys, answer2, ok, SP.Tree({}, {}), 10)
    assert set(out["look_alike_group"]) == {"A / B / C"}
    # but never across families: with C in another family, A / B isn't reliable and no group is made
    other = levels.assign(family=["F", "F", "G"])
    out = packs.add_look_alikes(other, keys, answer2, ok, SP.Tree({}, {}), 10)
    assert set(out["look_alike_group"]) == {""}


def test_a_pack_can_be_made_again_from_the_cache(tmp_path):
    model = ColourModel()
    labels = _labels(tmp_path)
    cache = tmp_path / "cache.npz"
    packs.build(labels, tmp_path / "p1", model, {}, "testland", settings={"pca_dims": 4}, cache=cache)
    assert cache.exists()

    class NoModel(ColourModel):
        def scores(self, crops, fingerprints=False):
            raise AssertionError("the model shouldn't run: the cache has its results")
    packs.build(labels, tmp_path / "p2", NoModel(), {}, "testland", settings={"pca_dims": 4}, cache=cache)
    a, b = packs.load(tmp_path / "p1"), packs.load(tmp_path / "p2")
    assert np.allclose(a.fingerprints, b.fingerprints) and a.levels == b.levels
