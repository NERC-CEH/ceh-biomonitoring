"""Calibrating a project's scores from expert answers: the cut-off, the add-on model, applying them.
Made-up answers and made-up saved Perch scores (no model, no audio)."""
import json

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("sklearn")

from ceh_biomonitoring import cli
from ceh_biomonitoring.validation import calibrate as C

LABELS = ["Sylvia atricapilla", "Turdus merula", "Turdus philomelos", "Wind"]


def answers_and_selection(tmp_path, n=400, seed=0):
    """n detections over 4 sites; chance right rises with the score (50% at 13, 80% near 14.4)."""
    rng = np.random.default_rng(seed)
    score = rng.uniform(9, 18, n)
    right = rng.random(n) < 1 / (1 + np.exp(-(score - 13)))
    sel = pd.DataFrame({"selection_id": [f"B{i:05d}" for i in range(n)], "unit_id": [f"u{i}" for i in range(n)],
                        "site": [f"site-{i % 4}" for i in range(n)], "species": "Sylvia atricapilla",
                        "score": score, "score_type": "logit", "source_key": [f"/d/rec{i}.wav" for i in range(n)],
                        "peak_s": 0.0})
    ans = pd.DataFrame({"selection_id": sel["selection_id"], "unit_id": sel["unit_id"],
                        "agrees": np.where(right, "True", "False")})
    ans.loc[:4, "agrees"] = None                                       # unsure: left out
    sel.to_csv(tmp_path / "sel.csv", index=False)
    ans.to_csv(tmp_path / "ans.csv", index=False)
    return tmp_path / "ans.csv", tmp_path / "sel.csv", right


def test_cutoff_finds_the_score_for_80_pct_and_holds_up_on_new_sites(tmp_path):
    a, s, _ = answers_and_selection(tmp_path)
    d = C.labelled([a], [s])
    assert len(d) == 395 and set(d["y"]) == {0, 1}
    res = C.calibrate_cutoff(d, 0.8)
    assert abs(res["cutoff"] - (13 + np.log(4))) < 0.6           # where 1 / (1 + e^-(x-13)) = 0.8
    assert res["held_out_by"] == "site" and len(res["cutoff_per_held_out_site"]) == 4
    assert res["held_out_pct_right"] > 75 and not res["warnings"]
    t = C.by_score(d)
    assert t["pct_right"].iloc[-1] > t["pct_right"].iloc[0]


def test_few_answers_or_one_site_are_warned_about(tmp_path):
    a, s, _ = answers_and_selection(tmp_path, n=40)
    sel = pd.read_csv(s).assign(site="only-site")
    sel.to_csv(s, index=False)
    res = C.calibrate_cutoff(C.labelled([a], [s]))
    assert res["held_out_by"] == "recording"
    assert any("answers" in w for w in res["warnings"]) and any("one site" in w for w in res["warnings"])


def fake_perch_results(tmp_path, right, score):
    """Saved scores for each recording: the embedding says whether the call is real (the model can learn
    that); the score alone is only partly right."""
    rng = np.random.default_rng(1)
    folder = tmp_path / "results" / "working" / "chunks" / "c1_keep" / "perch_scores"
    folder.mkdir(parents=True)
    for i, (ok, sc) in enumerate(zip(right, score)):
        lg = np.full((3, len(LABELS)), 2.0, np.float32)
        lg[:, 0] = sc
        lg[:, 3] = rng.uniform(0, 5)
        emb = rng.normal(0, 1, (3, 8)).astype(np.float32)
        emb[:, 0] += 3 if ok else -3
        np.savez_compressed(folder / f"rec{i}.npz", source_key=f"/d/rec{i}.wav", starts_s=np.array([0, 5, 10], np.float32),
                            logits=lg.astype(np.float16), embedding=emb.astype(np.float16))
    return tmp_path / "results"


def test_add_on_model_beats_the_score_and_marks_detections(tmp_path):
    a, s, right = answers_and_selection(tmp_path, n=240)
    score = pd.read_csv(s)["score"].to_numpy()
    res_dir = fake_perch_results(tmp_path, right, score)
    d = C.labelled([a], [s])
    X, E, keep = C.unit_windows(d, C.score_files([res_dir]), LABELS)
    assert len(keep) == len(d)
    v, m = C.calibrate_model(d.loc[keep].reset_index(drop=True), X, E)
    assert m["held_out_auc_model"] > m["held_out_auc_score_only"] + 0.05
    out = C.save(tmp_path / "cal", C.calibrate_cutoff(d), C.by_score(d), {"device": "song-meter"}, (v, m), LABELS)
    rec = json.loads(out.read_text())
    assert rec["describe"] == {"device": "song-meter"} and rec["model"]["file"] == "verifier.joblib"
    det = pd.DataFrame({"source_key": ["/d/rec0.wav", "/d/rec1.wav", "/d/missing.wav"],
                        "species_name": ["Sylvia atricapilla"] * 3, "start_time": [0.0, 5.0, 0.0], "logit": [15.0, 10.0, 14.0]})
    got = C.apply(det, tmp_path / "cal", C.score_files([res_dir]))
    assert got["above_cutoff"].tolist() == [True, False, False]         # cut-off about 14.4
    assert got["p_right"].iloc[:2].notna().all() and pd.isna(got["p_right"].iloc[2])


def test_the_command_writes_a_calibration(tmp_path, capsys):
    a, s, _ = answers_and_selection(tmp_path)
    cli.main(["validate", "calibrate", "--answers", str(a), "--selection", str(s), "--out", str(tmp_path / "cal"),
              "--describe", "device=audiomoth", "habitat=fen"])
    rec = json.loads((tmp_path / "cal" / "calibration.json").read_text())
    assert rec["describe"] == {"device": "audiomoth", "habitat": "fen"} and rec["cutoff"]["answers"] == 395
    assert "Cut-off for 80% right" in capsys.readouterr().out
