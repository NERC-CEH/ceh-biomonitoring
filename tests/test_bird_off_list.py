"""Birds: species not on the species list are flagged (in_species_list = False), not removed, by default;
never counted in reports or checked unless a species table names them. Made-up model outputs (no TensorFlow)."""
import sys
import types

import numpy as np
import pandas as pd
import pytest

from ceh_biomonitoring import species_lists as L
from ceh_biomonitoring.pipelines import birds as B
from ceh_biomonitoring.validation import sampling as S
from ceh_biomonitoring.validation import units as U

LABELS = np.array(["Sylvia atricapilla", "Luscinia megarhynchos", "Upupa epops"])
# two 5 s windows: blackcap 12 / nightingale 15 / hoopoe 5, then 8 / 9 / 11
LOGITS = np.array([[12.0, 15.0, 5.0], [8.0, 9.0, 11.0]], np.float32)


def test_sound_list_action_is_flag_or_remove():
    assert L.bird_list_action({}) == "flag"
    assert L.bird_list_action({"species_list_action": "Remove"}) == "remove"
    with pytest.raises(SystemExit, match="moth photos only"):
        L.bird_list_action({"species_list_action": "reweight"})


@pytest.fixture
def fake_perch(monkeypatch, tmp_path):
    """A Birds pipeline whose 'Perch' returns LOGITS for a 10 s recording, and a list with only Blackcap."""
    monkeypatch.setitem(sys.modules, "tensorflow", types.SimpleNamespace(constant=lambda a: a))
    signal = types.SimpleNamespace(resample_poly=lambda x, up, down: x)   # the test audio is already 32 kHz
    monkeypatch.setitem(sys.modules, "scipy", types.SimpleNamespace(signal=signal))
    monkeypatch.setitem(sys.modules, "scipy.signal", signal)
    monkeypatch.setitem(sys.modules, "soundfile", types.SimpleNamespace(
        read=lambda path, dtype=None: (np.zeros(320_000, np.float32), 32_000)))

    class Out:
        def __init__(self, a):
            self.a = a

        def numpy(self):
            return self.a

    b = B.Birds()
    b._net = lambda inputs: {"label": Out(LOGITS[: len(inputs)]), "embedding": Out(np.zeros((len(inputs), 4)))}
    b._labels = LABELS
    lst = tmp_path / "list.csv"
    lst.write_text("species\nSylvia atricapilla\n")
    wav = tmp_path / "rec_20260501_050000.wav"
    wav.write_bytes(b"")
    return b, str(lst), wav, tmp_path


def run(b, wav, tmp, **params):
    p = {**B.Birds.defaults, "model": "perch", **params}
    det = b._perch([("site/rec_20260501_050000.wav", wav)], {}, p, tmp).detections
    return {(r.species_name, r.start_time, bool(r.in_species_list)) for r in det.itertuples()} if len(det) else set()


def test_perch_flags_off_list_species_by_default(fake_perch):
    b, lst, wav, tmp = fake_perch
    got = run(b, wav, tmp, species_list=lst, logit_threshold=10)
    assert got == {("Sylvia atricapilla", 0.0, True), ("Luscinia megarhynchos", 0.0, False),
                   ("Upupa epops", 5.0, False)}
    # remove: as before, only species on the list
    assert run(b, wav, tmp, species_list=lst, logit_threshold=10, species_list_action="remove") == {
        ("Sylvia atricapilla", 0.0, True)}


def test_perch_without_threshold_adds_the_off_list_top_species(fake_perch):
    b, lst, wav, tmp = fake_perch
    got = run(b, wav, tmp, species_list=lst)          # top 1: the best on the list, plus the best overall if off it
    assert got == {("Sylvia atricapilla", 0.0, True), ("Luscinia megarhynchos", 0.0, False),
                   ("Sylvia atricapilla", 5.0, True), ("Upupa epops", 5.0, False)}


def test_birdnet_results_are_flagged_against_the_month(tmp_path):
    lst = tmp_path / "l.csv"
    lst.write_text("species,month,likelihood\nSylvia atricapilla,5,expected\nHirundo rustica,5,unlikely\n")
    sl = L.SpeciesList(lst)
    det = pd.DataFrame({"source_key": ["s/20260501_050000.wav"] * 3,
                        "species_name": ["Sylvia atricapilla", "Hirundo rustica", "Upupa epops"]})
    out = B.Birds._flag_off_list(det.copy(), sl, {}, with_unlikely=True)
    assert out["in_species_list"].tolist() == [True, True, False]
    out = B.Birds._flag_off_list(det.copy(), sl, {}, with_unlikely=False)      # unlikely=remove drops the Swallow
    assert out["species_name"].tolist() == ["Sylvia atricapilla", "Upupa epops"]


def bird_det():
    rows = []
    for day in ("0501", "0502"):
        key = f"/data/wood-1/2026{day}_050000.wav"
        for sp, ok in (("Sylvia atricapilla", True), ("Upupa epops", False)):
            rows.append({"source_key": key, "filename": key.split("/")[-1], "start_time": 0.0, "end_time": 5.0,
                         "species_name": sp, "logit": 14.5, "deployment_id": "wood-1", "in_species_list": ok})
    return pd.DataFrame(rows).assign(results="r")


def test_off_list_units_are_not_checked_unless_a_table_names_them(tmp_path):
    u = U.audio_units(bird_det(), "birds")
    assert u.groupby("species", observed=True)["off_list"].all().to_dict() == {
        "Sylvia atricapilla": False, "Upupa epops": True}
    assert set(S.site_lists(u, "birds").species) == {"Sylvia atricapilla"}
    t = tmp_path / "wood-1_species_to_check.csv"
    pd.DataFrame({"species": ["Upupa epops"], "listed": [False], "expert_check": [True]}).to_csv(t, index=False)
    assert set(S.site_lists(u, "birds", table=S.species_table([str(t)])).species) == {"Upupa epops"}


def test_reports_leave_off_list_birds_out(monkeypatch):
    from ceh_biomonitoring.reporting import data as D
    monkeypatch.setattr(U, "load", lambda paths, group: U.audio_units(bird_det(), "birds"))
    ind = D.individuals("run", "birds")
    assert set(ind["taxon"]) == {"Sylvia atricapilla"}
