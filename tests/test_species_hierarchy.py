"""The species step: country models vs the hierarchical approach (global model + the steps after it).
Runs without the models (no PyTorch or MAMBO needed)."""
from __future__ import annotations

import pandas as pd
import pytest

from ceh_biomonitoring.pipelines.images import model_list, species_model_name
from ceh_biomonitoring.pipelines.images import species as SP

TREE = SP.Tree({"Noctua pronuba": "Noctua", "Noctua comes": "Noctua", "Agrotis exclamationis": "Agrotis",
                "Xestia c-nigrum": "Xestia"},
               {"Noctua": "Noctuidae", "Agrotis": "Noctuidae", "Xestia": "Noctuidae"})


def test_country_model_stays_the_default():
    assert SP.approach({}) == "country" and SP.approach({"species_approach": "HIERARCHICAL"}) == "hierarchical"
    with pytest.raises(SystemExit):
        SP.approach({"species_approach": "magic"})
    ml = model_list()
    assert species_model_name({"region": "uk"}, ml) == "moth-species-uk-v3"
    assert species_model_name({}, ml) == ""
    assert species_model_name({"species_approach": "hierarchical"}, ml) == "moth-species-global-mambo-v3"
    assert species_model_name({"species_approach": "hierarchical", "region": "uk"}, ml) == "moth-species-global-mambo-v3"
    assert species_model_name({"species_approach": "hierarchical", "species_model": "moth-species-uk-v3"},
                              ml) == "moth-species-uk-v3"              # any model can go in the hierarchical steps
    m = ml["models"]["moth-species-global-mambo-v3"]
    assert m["region"] == "global" and "non-commercial" in m["licence"] and m["kind"] == "mambo"


def test_list_settings_depend_on_the_approach():
    assert SP.list_settings({}) == ("remove", (1.0, 0.5, 0.1))                       # as before
    assert SP.list_settings({"species_approach": "hierarchical"}) == ("reweight", (1.0, 0.5, 0.01))
    assert SP.list_settings({"species_approach": "hierarchical", "species_list_action": "remove",
                             "species_list_weights": "1,0.5,0.2"}) == ("remove", (1.0, 0.5, 0.2))


def test_extra_views_on_unless_switched_off():
    assert SP.extra_views({}) and SP.extra_views({"species_extra_views": "on"})
    assert not SP.extra_views({"species_extra_views": "off"})
    with pytest.raises(SystemExit):
        SP.extra_views({"species_extra_views": "sometimes"})


def test_ladder_species_then_genus_then_family_then_moth():
    assert SP.ladder({"Noctua pronuba": 0.9, "Noctua comes": 0.1}, TREE)[:3] == ("Noctua pronuba", "species", 0.9)
    # two Noctua species share the score: the genus is sure
    assert SP.ladder({"Noctua pronuba": 0.5, "Noctua comes": 0.4, "Xestia c-nigrum": 0.1}, TREE)[:2] == \
        ("Noctua", "genus")
    # spread across genera of one family
    assert SP.ladder({"Noctua pronuba": 0.4, "Agrotis exclamationis": 0.3, "Xestia c-nigrum": 0.3}, TREE)[:2] == \
        ("Noctuidae", "family")
    # nothing sure: just a moth
    unsure = {"Noctua pronuba": 0.4, "Unknownia x": 0.6}
    assert SP.ladder(unsure, SP.Tree({}, {}))[:2] == ("moth", "moth")
    # a lower cut-off names the species
    assert SP.ladder({"Noctua pronuba": 0.75, "Noctua comes": 0.25}, TREE, cut=0.7)[1] == "species"
    # a country pack can hold a species back at genus (e.g. too few expert-checked photos)
    assert SP.ladder({"Noctua pronuba": 0.95, "Noctua comes": 0.05}, TREE,
                     levels={"Noctua pronuba": "genus"})[:2] == ("Noctua", "genus")
    assert SP.ladder({}, TREE)[0] == ""


def test_tree_genus_from_the_name_when_not_listed():
    assert SP.Tree({}, {"Agrotis": "Noctuidae"}).up("Agrotis_puta") == ("Agrotis", "Noctuidae")


def test_track_reports_pool_the_photos():
    scores = pd.DataFrame({"image_path": ["a", "a", "b", "b"], "crop_status": ["crop_1"] * 4,
                           "species": ["Noctua pronuba", "Noctua comes", "Noctua pronuba", "Noctua comes"],
                           "score": [0.9, 0.1, 0.7, 0.3]})
    ready = pd.DataFrame({"image_path": ["a", "b"], "crop_status": ["crop_1", "crop_1"], "track_id": ["T1", "T1"]})
    per_crop = SP.crop_reports(scores, TREE, 0.8)
    assert list(per_crop["report_level"]) == ["species", "genus"]            # photo b alone isn't sure
    r, t = SP.add_track_reports(ready, pd.DataFrame({"track_id": ["T1"]}), scores, TREE, 0.8)
    assert t.loc[0, "track_report_name"] == "Noctua pronuba" and abs(t.loc[0, "track_report_score"] - 0.8) < 1e-9
    assert set(r["track_report_level"]) == {"species"}


def test_fingerprints_round_trip(tmp_path):
    import numpy as np
    f = tmp_path / "fp.npz"
    SP.write_fingerprints(f, [("a.jpg", "crop_1"), ("b.jpg", "crop_2")], [np.ones(4), np.zeros(4)], "m1")
    keys, arr, model = SP.read_fingerprints(f)
    assert list(keys["crop_status"]) == ["crop_1", "crop_2"] and arr.shape == (2, 4) and model == "m1"


def test_mambo_names_table_covers_its_tree():
    names, parent = SP.mambo_names()
    tree = SP.mambo_tree()
    species = [k for k in names if SP._MAMBO["rank"][k] == "species"]
    assert len(species) == 12632 and all(names[k] for k in names)
    assert tree.up("Noctua pronuba") == ("Noctua", "Noctuidae")
    assert sum(1 for s in tree.genus if tree.up(s)[1]) / len(tree.genus) > 0.99


def test_apply_list_redoes_the_report_columns(tmp_path):
    from ceh_biomonitoring.pipelines.images import relist
    d = tmp_path / "dep1"
    (d / "working" / "chunks" / "c1_keep").mkdir(parents=True)
    ready = pd.DataFrame({"image_path": ["p1.jpg"], "crop_status": ["crop_1"], "track_id": ["T1"],
                          "image_datetime": pd.to_datetime(["2026-06-01 23:00"]),
                          "regional_species_rank_1_name": ["Xestia c-nigrum"],
                          "regional_species_rank_1_confidence": [0.85],
                          "report_name": ["Xestia c-nigrum"], "report_level": ["species"], "report_score": [0.85]})
    ready.to_parquet(d / "dep1_analysis_ready.parquet")
    pd.DataFrame({"track_id": ["T1"]}).to_parquet(d / "dep1_tracks.parquet")
    pd.DataFrame([{"image_path": "p1.jpg", "crop_status": "crop_1", "rank": i + 1, "species": sp, "score": sc}
                  for i, (sp, sc) in enumerate([("Xestia c-nigrum", 0.85), ("Noctua pronuba", 0.1),
                                                ("Noctua comes", 0.05)])]
                 ).to_parquet(d / "working" / "chunks" / "c1_keep" / "species_guesses.parquet")
    lst = tmp_path / "list.csv"
    pd.DataFrame({"species": ["Noctua pronuba", "Noctua comes"]}).to_csv(lst, index=False)
    relist.apply(d, "dep1", str(lst), "reweight", (1, .5, .01), report=(TREE, 0.8))
    r = pd.read_parquet(d / "dep1_analysis_ready.parquet")
    # Xestia isn't on the list: Noctua (pronuba 0.1 + comes 0.05, against 0.0085) is now the sure genus
    assert r.loc[0, "report_level"] == "genus" and r.loc[0, "report_name"] == "Noctua"
    assert pd.read_parquet(d / "dep1_tracks.parquet").loc[0, "track_report_name"] == "Noctua"
    assert (d / "working" / "dep1_species_scores.parquet").exists()


def test_look_alike_groups_only_when_switched_on_and_every_report_says_why():
    levels = {"Noctua pronuba": "family", "Noctua comes": "family"}
    whys = {"Noctua pronuba": "in the experts' photos it was named right only 50% of the time (often as Noctua comes)"}
    groups = {"Noctua pronuba": "Noctua comes / Noctua pronuba", "Noctua comes": "Noctua comes / Noctua pronuba"}
    scores = {"Noctua pronuba": 0.5, "Noctua comes": 0.4, "Xestia c-nigrum": 0.1}
    off = SP.Rules(levels, whys=whys, groups=groups, use_groups=False)
    name, level, score, why = SP.ladder(scores, TREE, levels=off)
    assert (name, level) == ("Noctuidae", "family")                   # the pack holds both at family
    assert "named right only 50%" in why and "0.50" in why
    on = SP.Rules(levels, whys=whys, groups=groups, use_groups=True)
    name, level, score, why = SP.ladder(scores, TREE, levels=on)
    assert (name, level, score) == ("Noctua comes / Noctua pronuba", "group", 0.9)
    assert "look-alikes" in why
    # a possible new species never gets a look-alike group
    assert SP.ladder(scores, TREE, levels=on, cap="family")[1] == "family"
    assert "species the country pack doesn't have" in SP.ladder(scores, TREE, levels=on, cap="family")[3]
    # a sure species says its score; 'moth' says nothing got there
    assert SP.ladder({"Noctua pronuba": 0.9, "Noctua comes": 0.1}, TREE)[3] == "Noctua pronuba scored 0.90 (species needs 0.8)."
    assert "just 'moth'" in SP.ladder({"a": 0.3, "b": 0.3, "c": 0.4}, SP.Tree({}, {}))[3]
    assert SP.look_alikes({"look_alikes": "yes"}) and not SP.look_alikes({})
