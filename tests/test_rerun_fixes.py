"""Fixes from a real rerun (Dec 2026): the joining job's memory, old joined results, and add-ons whose code moved."""
from __future__ import annotations

import json
import os
import time
from types import SimpleNamespace

from ceh_biomonitoring import pipelines, progress, slurm
from ceh_biomonitoring.settings import Settings


def _settings(tmp_path, monkeypatch, slurm_extra=None):
    monkeypatch.setenv("CEHBIO_CONFIG_DIR", str(tmp_path / "cfg"))
    over = {"outputs_root": str(tmp_path / "out"), "tmp_root": str(tmp_path / "tmp"),
            "slurm": {"mem": "24G", **(slurm_extra or {})}}
    return Settings.load(profile="local", overrides=over, settings_file=tmp_path / "none.yml")


def test_joining_job_can_have_more_memory(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, {"combine_mem": "64G"})
    plain = slurm.write_command_job(s, "a", ["status"], tmp_path / "jobs").read_text()
    more = slurm.write_command_job(s, "b", ["combine"], tmp_path / "jobs",
                                   mem=s.get("slurm")["combine_mem"]).read_text()
    assert "--mem=24G" in plain and "--mem=64G" in more


def test_old_joined_results_dont_count_after_a_part_is_redone(tmp_path):
    root = tmp_path / "dep1"
    chunks = root / "working" / "chunks"
    chunks.mkdir(parents=True)
    qa = root / "dep1_qa.json"
    qa.write_text(json.dumps({"complete": True}))
    part = chunks / "dep1_chunk_00001_summary.json"
    part.write_text(json.dumps({"status": "complete"}))
    old = time.time() - 3600
    os.utime(qa, (old, old))                       # joined an hour before the part was redone
    paths = SimpleNamespace(root=root, chunks=chunks)
    assert not progress._joined_since(paths, [part])
    os.utime(qa, None)
    assert progress._joined_since(paths, [part])


def test_failed_joining_job_is_reported():
    info = {"state": "finished: joining the results", "combine_failed": "ran out of memory"}
    msg = progress.next_step(info, "images", "dep1", " --project p")
    assert "ran out of memory" in msg and "--mem=64G" in msg and "cehbio combine images" in msg


def test_an_add_on_whose_code_moved_doesnt_break_the_list(monkeypatch):
    reg = dict(pipelines.BUILT_IN, indices="an_add_on.that_moved.pipeline:Indices")
    monkeypatch.setattr(pipelines, "registry", lambda: reg)
    rows = {r[0]: r for r in pipelines.available()}
    assert rows["indices"][3] is False and "reinstall" in rows["indices"][4]
    assert "images" in rows


def test_joined_parts_read_back_the_same(tmp_path):
    import numpy as np
    import pandas as pd
    from ceh_biomonitoring.pipelines.images import relist, species
    want_keys, want = [], []
    for i in range(3):
        k = tmp_path / "working" / "chunks" / f"dep_chunk_{i:05d}_keep"
        k.mkdir(parents=True)
        keys = [(f"/x/img{i}_{j}.jpg", f"crop_{j}") for j in range(4)]
        fp = np.random.rand(4, 8).astype(np.float16)
        species.write_fingerprints(k / "fingerprints.npz", keys, list(fp), "m")
        want_keys += keys
        want.append(fp)
        g = pd.DataFrame({"image_path": [p for p, _ in keys for _ in (0, 1)], "crop_status": [c for _, c in keys for _ in (0, 1)],
                          "rank": [1, 2] * 4, "species": "Xus yus", "score": 0.5})
        pd.concat([g, g.iloc[:1]]).to_parquet(k / "species_guesses.parquet")    # one duplicate row
    keys, arr, model = species.read_fingerprints(relist.join_fingerprints(tmp_path, "dep"), dtype=None)
    assert list(zip(keys["image_path"], keys["crop_status"])) == want_keys and model == "m"
    assert arr.dtype == np.float16 and np.array_equal(arr, np.concatenate(want))
    g = pd.read_parquet(relist.join_guesses(tmp_path, "dep"))
    assert len(g) == 24 and not g.duplicated(["image_path", "crop_status", "rank"]).any()


def test_trap_scales_and_the_guard(tmp_path):
    import json
    from types import SimpleNamespace
    import pytest
    from ceh_biomonitoring import devices
    from ceh_biomonitoring.cli import _same_settings_as_before
    assert devices.get("ami-trap")["params"]["images"]["pixels_per_mm"] == 10.5
    assert devices.get("lepisense")["params"]["images"]["pixels_per_mm"] == 9.6
    chunks = tmp_path / "chunks"
    chunks.mkdir()
    (chunks / "d_chunk_00001_summary.json").write_text(json.dumps({"status": "complete"}))
    params = tmp_path / "run_params.json"
    params.write_text(json.dumps({"params": {"pixels_per_mm": None, "save_outlines": False}}))
    rp = SimpleNamespace(chunks=chunks, params=params)
    _same_settings_as_before(rp, {"pixels_per_mm": 10.5, "save_outlines": False})     # no outlines: no difference
    with pytest.raises(SystemExit):
        _same_settings_as_before(rp, {"pixels_per_mm": 10.5, "save_outlines": True})
