"""Engine tests. No object store, no models: a fake pipeline and fake downloads."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pytest

from ceh_biomonitoring import chunks, objectstore, pipelines, runner
from ceh_biomonitoring.cli import build_parser
from ceh_biomonitoring.pipelines.base import ChunkResult, Pipeline
from ceh_biomonitoring.settings import Settings

COUNTRY = {"country_name": "United Kingdom", "country_folder": "uk", "bucket_code": "gbr"}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CEHBIO_CONFIG_DIR", str(tmp_path / "cfg"))
    return Settings.load(profile="local", overrides={"outputs_root": str(tmp_path / "out"),
                                                       "tmp_root": str(tmp_path / "tmp")},
                         settings_file=tmp_path / "none.yml")


class FakePipeline(Pipeline):
    name = "fake"
    extensions = (".wav",)
    key_field = "audio_keys"
    defaults = {"threshold": 0.5}

    def process(self, files, chunk, params, workdir):
        rows = [{"source_key": k, "filename": p.name, "score": 0.9} for k, p in files if "bird" in k]
        none = [{"source_key": k, "filename": p.name, "status": "no_detections"} for k, p in files if "bird" not in k]
        (workdir / "keep").mkdir(parents=True, exist_ok=True)
        (workdir / "keep" / "extra.txt").write_text("kept")
        return ChunkResult(pd.DataFrame(rows), none, [], {"model": "fake-1"})


def fake_download(s3, bucket, keys, dest):
    dest.mkdir(parents=True, exist_ok=True)
    for k in keys:
        if "broken" in k:
            yield k, None, "download: 404"
            continue
        p = dest / Path(k).name
        p.write_bytes(b"RIFF")
        yield k, p, None


def test_profiles_and_overrides(settings, tmp_path):
    assert settings.profile == "local"
    assert settings.outputs_root == tmp_path / "out"
    assert settings.get("slurm.enabled") is False
    f = tmp_path / "cluster.yml"
    f.write_text("outputs_root: /data/{user}/results" + chr(10) + "slurm: {enabled: true, gpu: {partition: gpus}}" + chr(10))
    cluster = Settings.load(profile="local", settings_file=f)
    assert cluster.get("slurm.enabled") is True and cluster.get("slurm.gpu.partition") == "gpus"
    assert "{user}" not in str(cluster.outputs_root)


def test_chunks_round_trip(tmp_path):
    keys = [f"dep1/audible_recordings/f{i}.wav" for i in range(5)]
    paths = chunks.write_chunks(tmp_path, COUNTRY, "dep1", keys, 2, "audio_keys", "audible_recordings")
    assert [p.name for p in paths] == ["dep1_chunk_00001.json", "dep1_chunk_00002.json", "dep1_chunk_00003.json"]
    c = chunks.read_chunk(paths[-1])
    assert c["keys"] == keys[4:] and c["n_chunks"] == 3
    with pytest.raises(SystemExit):   # never silently overwrite existing chunks
        chunks.write_chunks(tmp_path, COUNTRY, "dep1", keys, 2, "audio_keys", "audible_recordings")


def test_old_chunk_files_still_read(tmp_path):
    p = tmp_path / "old.json"
    p.write_text(json.dumps({"image_keys": ["a.jpg"], "chunk_index": 1}))
    assert chunks.read_chunk(p)["keys"] == ["a.jpg"]


def test_run_chunk_and_combine(settings, monkeypatch):
    monkeypatch.setattr(objectstore, "client", lambda s: object())
    monkeypatch.setattr(objectstore, "download", fake_download)
    p = FakePipeline()
    rp = runner.paths(settings, p, "uk", "dep1")
    keys = ["dep1/x/bird1.wav", "dep1/x/quiet.wav", "dep1/x/broken.wav", "dep1/x/bird2.wav"]
    paths = chunks.write_chunks(rp.file_lists, COUNTRY, "dep1", keys, 2, "audio_keys", "x", manifest=rp.manifest)
    runner.save_run_params(settings, p, "uk", "dep1", p.params())
    for c in paths:
        s = runner.run_chunk(settings, p, c)
        assert s["status"] == "complete"
        assert s["provenance"]["models"] == {"model": "fake-1"}
    # second run skips finished chunks
    assert runner.run_chunk(settings, p, paths[0])["status"] == "complete"
    qa = runner.combine(settings, p, "uk", "dep1")
    assert qa["complete"] and qa["n_detections"] == 2 and qa["files_expected"] == 4
    assert qa["files_by_status"] == {"detections": 2, "no_detections": 1, "failed": 1}
    ddir = runner.deployment_dir(settings, p, "uk", "dep1")
    det = pd.read_parquet(ddir / "dep1_detections.parquet")
    assert set(det["deployment_id"]) == {"dep1"}
    assert ddir == settings.outputs_root / p.name / "uk" / "dep1"
    assert (ddir / "working" / "chunks" / "dep1_chunk_00001_keep" / "extra.txt").exists()
    assert (ddir / "dep1_detections.csv").exists() and (ddir / "PROGRESS.txt").exists()
    assert "100%" in (ddir / "PROGRESS.txt").read_text() and "finished" in (ddir / "PROGRESS.txt").read_text()
    assert not any((settings.tmp_root).rglob("*.wav")), "temporary downloads are cleaned up"


def test_combine_reports_missing_chunks(settings, monkeypatch):
    monkeypatch.setattr(objectstore, "client", lambda s: object())
    monkeypatch.setattr(objectstore, "download", fake_download)
    p = FakePipeline()
    rp = runner.paths(settings, p, "uk", "dep2")
    paths = chunks.write_chunks(rp.file_lists, COUNTRY, "dep2", ["dep2/a/bird.wav", "dep2/a/b.wav"], 1, "audio_keys",
                                "a", manifest=rp.manifest)
    runner.save_run_params(settings, p, "uk", "dep2", p.params())
    runner.run_chunk(settings, p, paths[0])
    qa = runner.combine(settings, p, "uk", "dep2")
    assert not qa["complete"] and qa["chunks_missing"] == ["dep2_chunk_00002"]


def test_credentials_must_be_private(settings, tmp_path, monkeypatch):
    f = tmp_path / "creds.json"
    f.write_text(json.dumps({"AWS_ACCESS_KEY_ID": "a", "AWS_SECRET_ACCESS_KEY": "b"}))
    monkeypatch.setenv("CEHBIO_CREDENTIALS", str(f))
    if os.name == "posix":
        f.chmod(0o644)
        with pytest.raises(objectstore.CredentialsError):
            objectstore.load_credentials(settings)
        f.chmod(0o600)
    assert objectstore.load_credentials(settings)["AWS_ACCESS_KEY_ID"] == "a"


def test_registry_lists_without_importing_models():
    names = [r[0] for r in pipelines.available()]
    assert {"birds", "bats"} <= set(names)


def test_project_bucket_instead_of_country(settings, monkeypatch):
    from ceh_biomonitoring import countries
    from ceh_biomonitoring.cli import _where
    monkeypatch.setattr(countries.metadata, "entry_points", lambda group=None: [])   # as if no plug-in
    a = build_parser().parse_args(["status", "bats", "--bucket", "my-project-bucket", "--deployment", "dep000114"])
    c = _where(settings, a)
    assert c["bucket_code"] == "my-project-bucket" and a.country == "my-project-bucket"
    b = build_parser().parse_args(["status", "bats", "--country", "thailand", "--deployment", "dep1"])
    with pytest.raises(SystemExit, match="No country table"):   # country tables come from plug-ins
        _where(settings, b)
    with pytest.raises(SystemExit):
        _where(settings, build_parser().parse_args(["status", "bats", "--deployment", "dep1"]))


class MovingPipeline(FakePipeline):
    """Moves its inputs around, like the BatDetect and BirdNET pipelines do."""
    def process(self, files, chunk, params, workdir):
        import shutil
        dest = workdir / "audio"
        dest.mkdir(parents=True, exist_ok=True)
        moved = [(k, Path(shutil.move(str(p), dest / p.name))) for k, p in files]
        return super().process(moved, chunk, params, workdir)


def test_local_folder_never_touches_originals(settings, tmp_path):
    from ceh_biomonitoring.cli import list_local
    data = tmp_path / "card"
    (data / "night1").mkdir(parents=True)
    for n in ("bird_a.WAV", "quiet.wav", "notes.txt"):
        (data / "night1" / n).write_bytes(b"RIFF....")
    keys = list_local(data, (".wav",))
    assert [Path(k).name for k in keys] == ["bird_a.WAV", "quiet.wav"], "case-insensitive, other files ignored"
    p = MovingPipeline()
    local = {"country_name": "local", "country_folder": "local", "bucket_code": "local"}
    rp = runner.paths(settings, p, "local", "site1")
    paths = chunks.write_chunks(rp.file_lists, local, "site1", keys, 10, "audio_keys",
                                "local", {"source": "local", "device": "song-meter"}, manifest=rp.manifest)
    runner.save_run_params(settings, p, "local", "site1", p.params())
    s = runner.run_chunk(settings, p, paths[0])
    assert s["status"] == "complete" and s["n_detections"] == 1
    for n in ("bird_a.WAV", "quiet.wav", "notes.txt"):
        assert (data / "night1" / n).read_bytes() == b"RIFF....", f"original {n} must be untouched"


def test_devices_layering_and_timestamps():
    from ceh_biomonitoring import devices
    names = devices.available()
    assert {"audiomoth", "song-meter"} <= set(names)
    assert devices.parse_timestamp("SMA01234_20240705_043000.wav", devices.get("song-meter")) == "2024-07-05 04:30:00"
    assert devices.parse_timestamp("no_date_here.wav", devices.get("audiomoth")) is None
    r = devices.parse_filename("SMA01234_20240705_043000.wav", devices.get("song-meter"))
    assert r == {"file_datetime": "2024-07-05 04:30:00", "device_serial": "SMA01234"}
    # a pattern given on the command line wins, and MM (month) is not mm (minutes)
    assert devices.parse_timestamp("site3__13-05-2026__22h41m07s.wav", None, "*__DD-MM-YYYY__hhhmmmsss") == "2026-05-13 22:41:07"
    assert devices.parse_timestamp("123456789012345-20260806T025318.jpg", None, "SERIAL-YYYYMMDDThhmmss") == "2026-08-06 02:53:18"
    assert devices.parse_timestamp("rec 2026-11-13 19.45.00.wav", None, "rec YYYY-MM-DD hh.mm.ss") == "2026-11-13 19:45:00"
    # device params sit between pipeline defaults and the command line
    p = pipelines.get("bats")
    a = build_parser().parse_args(["run", "bats", "--country", "uk", "--deployment", "d", "--set", "detection_threshold=0.5"])
    from ceh_biomonitoring.cli import _params
    assert _params(p, a, {"params": {"bats": {"detection_threshold": 0.4}}})["detection_threshold"] == 0.5
    b = build_parser().parse_args(["run", "bats", "--country", "uk", "--deployment", "d"])
    assert _params(p, b, {"params": {"bats": {"detection_threshold": 0.4}}})["detection_threshold"] == 0.4


def test_device_must_match_pipeline():
    from ceh_biomonitoring import devices
    with pytest.raises(SystemExit):
        devices.check_compatible({"name": "camera", "media": "images"}, pipelines.get("bats"))


def test_cli_parses():
    a = build_parser().parse_args(["run", "bats", "--country", "uk", "--deployment", "dep1", "--set", "detection_threshold=0.5"])
    assert a.pipeline == "bats" and a.set == ["detection_threshold=0.5"]


def test_image_device_timestamps():
    from ceh_biomonitoring import devices
    ami, lep = devices.get("ami-trap"), devices.get("lepisense")
    assert devices.parse_timestamp("dep000076/snapshot_images/20240725204340-snapshot.jpg", ami) == "2024-07-25 20:43:40"
    r = devices.parse_filename("site-a/123456789012345-20260806T025318.jpg", lep)
    assert r == {"file_datetime": "2026-08-06 02:53:18", "device_serial": "123456789012345"}
    assert devices.parse_timestamp("ami-mini-20250428T210338_crop_1.jpg", lep) == "2025-04-28 21:03:38"
    assert lep["needs_mask"] is False and lep["params"]["images"]["ring_light"] == "auto"   # found in the photos


def test_status_and_combine_default_to_local_results(settings):
    from ceh_biomonitoring.cli import _where, build_parser
    a = build_parser().parse_args(["status", "bats", "--deployment", "wood-1"])
    assert _where(settings, a, need_source=False)["bucket_code"] == "local" and a.country == "local"
    a = build_parser().parse_args(["run", "bats", "--deployment", "wood-1"])
    with pytest.raises(SystemExit):
        _where(settings, a)


def test_config_from_an_installed_package():
    from ceh_biomonitoring.cli import config_path
    p = config_path("pkg:ceh_biomonitoring/profiles/defaults.yml")
    assert p.exists() and p.name == "defaults.yml"
    assert config_path("~/x.yml").is_absolute()


def test_species_list_reading(tmp_path):
    from ceh_biomonitoring.species_lists import norm, read
    f = tmp_path / "l.csv"
    f.write_text("species,same_as\nEptesicus serotinus,Eptesicus serotinus\nCnephaeus serotinus,Eptesicus serotinus\n")
    names = read(f)
    assert norm("Eptesicus serotinus (Schreber, 1774)") in names and norm("Cnephaeus_serotinus_Serotine") in names
    bad = tmp_path / "b.csv"
    bad.write_text("name\nx\n")
    with pytest.raises(SystemExit):
        read(bad)


def test_monthly_species_lists(tmp_path):
    from datetime import datetime
    from ceh_biomonitoring.species_lists import SpeciesList, birdnet_week, file_date, file_month
    f = tmp_path / "m.csv"
    f.write_text("species,month\nHirundo rustica,5\nHirundo rustica,6\nErithacus rubecula,\nTurdus iliacus,1\n")
    sl = SpeciesList(f)
    assert sl.monthly and sl.allowed(5) == {"hirundo rustica", "erithacus rubecula"}
    assert sl.allowed(1) == {"turdus iliacus", "erithacus rubecula"}            # no Swallow in January
    assert sl.allowed(None) == {"hirundo rustica", "erithacus rubecula", "turdus iliacus"}
    assert file_month("x/20240705_043000.WAV") == 7 and file_month("site_2024-11-02_dawn.wav") == 11
    assert file_month("nodate.wav") is None
    assert file_date("SMA01234_20240705_043000.wav", {"device": "song-meter"}) == datetime(2024, 7, 5, 4, 30)
    assert birdnet_week(datetime(2024, 1, 1)) == 1 and birdnet_week(datetime(2024, 12, 31)) == 48
    assert birdnet_week(None) == -1


def test_unlikely_months_are_kept_and_flagged(tmp_path):
    import pandas as pd
    from ceh_biomonitoring.species_lists import SpeciesList, flag_unlikely, keep_unlikely
    f = tmp_path / "m.csv"
    f.write_text("species,month,likelihood\nHirundo rustica,6,expected\nHirundo rustica,2,unlikely\n"
                 "Erithacus rubecula,2,expected\n")
    sl = SpeciesList(f)
    assert "hirundo rustica" in sl.allowed(2)                       # an early Swallow is still reported
    assert sl.allowed(2, unlikely=False) == {"erithacus rubecula"}
    det = pd.DataFrame({"source_key": ["a/20260210_0500.wav", "a/20260210_0500.wav", "a/20260610_0500.wav"],
                        "species_name": ["Hirundo rustica", "Erithacus rubecula", "Hirundo rustica"]})
    assert list(flag_unlikely(det, sl)["unlikely_this_month"]) == [True, False, False]
    assert keep_unlikely({}) and not keep_unlikely({"species_list_unlikely": "remove"})


def test_example_files_match_the_manifest():
    """Every example in the repository is there and unchanged; every file has a licence and a credit."""
    import hashlib
    from ceh_biomonitoring import examples
    m = examples.manifest()
    assert {"birds", "bats", "images"} <= set(m)
    for pipeline, ex in m.items():
        for f in ex["files"]:
            assert f["licence"] and f["credit"] and f["sha256"], f["name"]
            if f["in_repo"]:
                local = examples.REPO_EXAMPLES / pipeline / f["name"]
                assert hashlib.sha256(local.read_bytes()).hexdigest() == f["sha256"], f["name"]


def test_example_check():
    import pandas as pd
    from ceh_biomonitoring.examples import check
    det = pd.DataFrame({"species_name": ["Erithacus rubecula", "Parus major"]})
    assert check("birds", det, {"min_detections": 1, "any_species": ["Erithacus rubecula"]})[0]
    assert not check("birds", det, {"any_species": ["Turdus merula"]})[0]
    assert not check("bats", det.iloc[:0], {"min_detections": 1})[0]


def test_example_fingerprint_changes_with_files_and_options():
    from ceh_biomonitoring import examples
    a = examples.fingerprint("birds")
    assert a == examples.fingerprint("birds") and len(a) == 8
    assert a != examples.fingerprint("birds", ["--set", "model=perch"])
    assert a != examples.fingerprint("bats")


# ------------------------------------------------------------------ folders, progress, tidy
def _run_fake(settings, monkeypatch, place="uk", dep="dep1", n=4, per=2, run=None):
    monkeypatch.setattr(objectstore, "client", lambda s: object())
    monkeypatch.setattr(objectstore, "download", fake_download)
    p = FakePipeline()
    rp = runner.paths(settings, p, place, dep)
    keys = [f"{dep}/x/bird{i}.wav" for i in range(n)]
    paths = chunks.write_chunks(rp.file_lists, COUNTRY, dep, keys, per, "audio_keys", "x", manifest=rp.manifest,
                                extra={"project": place} if place != "uk" else None)
    runner.save_run_params(settings, p, place, dep, p.params())
    for c in paths[: run if run is not None else len(paths)]:
        runner.run_chunk(settings, p, c)
    return p, rp, paths


def test_project_folder_and_progress(settings, monkeypatch):
    from ceh_biomonitoring import progress
    p, rp, paths = _run_fake(settings, monkeypatch, place="my-woods", n=6, per=2, run=1)
    assert rp.root == settings.outputs_root / "fake" / "my-woods" / "dep1"
    info = progress.run_progress(rp, check_slurm=False)
    assert (info["n_chunks"], info["complete"], info["files_done"], info["total_files"]) == (3, 1, 2, 6)
    assert info["state"].startswith("paused") and "33%" in progress.summary_line(info)
    text = progress.describe(rp, "fake", "my-woods", "dep1", info, " --project my-woods")
    assert "2 of 6" in text and "cehbio run fake --project my-woods --deployment dep1" in text
    for c in paths[1:]:
        runner.run_chunk(settings, p, c)
    runner.combine(settings, p, "my-woods", "dep1")
    info = progress.run_progress(rp, check_slurm=False)
    assert info["state"] == "finished" and progress.summary_line(info).startswith("[" + "#" * progress.BAR)


def test_interrupted_local_run_is_flagged(settings, monkeypatch):
    from ceh_biomonitoring import progress
    p, rp, paths = _run_fake(settings, monkeypatch, run=0)
    f = rp.chunks / "dep1_chunk_00001_summary.json"
    chunks.write_json(f, {"status": "running", "started_at": "2026-01-01T00:00:00+00:00", "n_files_expected": 2})
    os.utime(f, (0, 0))
    info = progress.run_progress(rp, check_slurm=False)
    assert info["state"].startswith("stopped") and "interrupted" in info["stopped"][0][1]


def test_status_lists_every_run(settings, monkeypatch, capsys):
    from ceh_biomonitoring import cli
    _run_fake(settings, monkeypatch)
    _run_fake(settings, monkeypatch, place="my-woods", dep="wood-2", run=1)
    monkeypatch.setattr(cli, "_settings", lambda a: settings)
    cli.main(["status"])
    out = capsys.readouterr().out
    assert "fake / uk / dep1" in out and "fake / my-woods / wood-2" in out and "50%" in out
    cli.main(["status", "--deployment", "wood-2"])
    out = capsys.readouterr().out
    assert "Files done        : 2 of 4" in out and "Results folder" in out


def _old_layout_run(settings, dep="old1"):
    """A run as the toolkit made it before November 2026."""
    base = settings.outputs_root / "fake" / "uk"
    keys = [f"{dep}/x/bird.wav", f"{dep}/x/quiet.wav"]
    chunks.write_chunks(base / "keys" / "chunks" / dep, COUNTRY, dep, keys, 2, "audio_keys", "x",
                        manifest=base / "keys" / "manifests" / dep / "manifest.json")
    root = base / "inference" / dep
    chunks.write_json(root / "chunks" / f"{dep}_chunk_00001_summary.json",
                      {"status": "complete", "n_files_expected": 2, "n_detections": 1,
                       "started_at": "2026-01-01T00:00:00+00:00", "finished_at": "2026-01-01T00:05:00+00:00"})
    pd.DataFrame({"source_key": [keys[0]]}).to_parquet(root / f"{dep}_detections.parquet")
    chunks.write_json(root / f"{dep}_qa.json", {"complete": True})
    chunks.write_json(root / "run_params.json", {"params": {"threshold": 0.7}})
    (root / "my_own_notes.txt").write_text("mine")
    return root


def test_old_layout_still_found(settings):
    root = _old_layout_run(settings)
    p = FakePipeline()
    rp = runner.paths(settings, p, "uk", "old1")
    assert rp.legacy and rp.root == root
    assert runner.load_run_params(settings, p, "uk", "old1") == {"threshold": 0.7}
    from ceh_biomonitoring import layout, progress
    assert [r[:3] for r in layout.all_runs(settings.outputs_root)] == [("fake", "uk", "old1")]
    assert progress.run_progress(rp, check_slurm=False)["state"] == "finished"


def test_tidy_moves_old_runs_only_when_asked(settings, monkeypatch, capsys):
    from ceh_biomonitoring import tidy
    root = _old_layout_run(settings)
    monkeypatch.setattr("builtins.input", lambda q: "n")
    tidy.tidy(settings)
    assert root.exists() and "Nothing moved" in capsys.readouterr().out
    tidy.tidy(settings, yes=True)
    new = settings.outputs_root / "fake" / "uk" / "old1"
    assert not (settings.outputs_root / "fake" / "uk" / "inference").exists()
    assert not (settings.outputs_root / "fake" / "uk" / "keys").exists()
    assert (new / "old1_detections.parquet").exists() and (new / "my_own_notes.txt").read_text() == "mine"
    assert (new / "working" / "file_lists" / "manifest.json").exists()
    assert (new / "working" / "file_lists" / "old1_chunk_00001.json").exists()
    assert (new / "working" / "run_params.json").exists() and (new / "PROGRESS.txt").exists()
    rp = runner.paths(settings, FakePipeline(), "uk", "old1")
    assert not rp.legacy and runner.load_run_params(settings, FakePipeline(), "uk", "old1") == {"threshold": 0.7}
    tidy.tidy(settings, yes=True)
    assert "Nothing to tidy" in capsys.readouterr().out


def test_old_default_results_folder_still_used(tmp_path, monkeypatch):
    monkeypatch.setenv("CEHBIO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    s = Settings.load(profile="local", settings_file=tmp_path / "none.yml")
    assert s.outputs_root == tmp_path / "ceh-biomonitoring-results" and not s.get("_old_default")
    (tmp_path / "ceh-biomonitoring" / "outputs" / "bats").mkdir(parents=True)
    s = Settings.load(profile="local", settings_file=tmp_path / "none.yml")
    assert s.outputs_root == tmp_path / "ceh-biomonitoring" / "outputs" and s.get("_old_default")


def test_reserved_deployment_names(settings):
    with pytest.raises(SystemExit, match="toolkit's own folders"):
        runner.paths(settings, FakePipeline(), "uk", "working")


# ------------------------------------------------------------------ clock check
def _trap_nights(clock, start="2026-03-01", days=90, lat=51.60, lon=-1.12, every_min=20, fixed=False):
    """Photo times as a trap's clock would write them, starting at civil dusk and stopping at dawn."""
    from datetime import date, datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from ceh_biomonitoring.clockcheck import sun_time
    out, d0 = [], date.fromisoformat(start)
    for i in range(days):
        d = d0 + timedelta(days=i)
        dusk, dawn = sun_time(d, lat, lon, False), sun_time(d + timedelta(days=1), lat, lon, True)
        if fixed:
            dusk = datetime(d.year, d.month, d.day, 21, tzinfo=timezone.utc)
            dawn = dusk + timedelta(hours=8)
        t = dusk
        while t <= dawn:
            if clock == "UTC":
                c = t
            elif clock == "local":
                c = t.astimezone(ZoneInfo("Europe/London"))
            else:
                c = t + timedelta(hours=clock)
            out.append(c.replace(tzinfo=None))
            t += timedelta(minutes=every_min)
    return pd.Series(out)


def test_sun_times_match_an_almanac():
    from datetime import date
    from ceh_biomonitoring.clockcheck import sun_time
    dusk = sun_time(date(2026, 6, 21), 51.6, -1.1, rising=False)       # Wallingford, midsummer
    assert dusk.strftime("%H:%M") in {f"21:{m:02d}" for m in range(10, 22)}    # about 21:15 UTC
    assert sun_time(date(2026, 6, 21), 78.2, 15.6, rising=False) is None      # Svalbard: no dusk


def test_clock_check_tells_utc_local_and_wrong_clocks():
    from ceh_biomonitoring.clockcheck import check
    utc = check(_trap_nights("UTC"), 51.60, -1.12, "Europe/London")
    assert utc["clock"] == "UTC" and "keeps UTC" in utc["verdict"]
    local = check(_trap_nights("local"), 51.60, -1.12, "Europe/London")     # crosses the March clock change
    assert local["clock"] == "local" and "local time" in local["verdict"]
    out = check(_trap_nights(8), 51.60, -1.12, "Europe/London")
    assert out["clock"] == "UTC+8" and "neither" in out["verdict"]
    assert check(_trap_nights(8), 51.60, -1.12)["clock"] == "UTC+8"
    fixed = check(_trap_nights("UTC", fixed=True, start="2026-04-01"), 51.60, -1.12, "Europe/London")
    assert "fixed schedule" in fixed["verdict"]
    summer = check(_trap_nights("UTC", start="2026-05-10"), 51.60, -1.12, "Europe/London")   # all in BST
    assert summer["clock"] is None and "can't tell" in summer["verdict"]
    late = _trap_nights("UTC", start="2026-05-10", days=30)
    cut = pd.to_datetime(late).dt.hour.between(1, 6) & (pd.to_datetime(late).dt.day == 20)
    assert "2026-05-19" in check(late[~cut], 51.60, -1.12, "Europe/London").get("stopped_early", [])
    jumped = _trap_nights("UTC")
    jumped.iloc[len(jumped) // 2: len(jumped) // 2 + 30] += pd.Timedelta(hours=3)
    assert check(jumped, 51.60, -1.12, "Europe/London").get("jumps")


def test_every_file_failed_is_failed_not_finished():
    from ceh_biomonitoring import progress
    i = {"n_chunks": 2, "complete": 2, "combined": True, "files_done": 10, "files_failed": 10,
         "stopped": 0, "failed": 0, "slurm": {}, "running": 0}
    assert progress._state(i).startswith("FAILED")
    i["files_failed"] = 1
    assert progress._state(i) == "finished"


def test_rerun_with_different_settings_stops_before_mixing(tmp_path):
    """A rerun keeps finished parts, so changing settings would mix them: stop and say how to fix it."""
    from types import SimpleNamespace
    from ceh_biomonitoring import cli
    rp = SimpleNamespace(chunks=tmp_path / "chunks", params=tmp_path / "run_params.json")
    rp.chunks.mkdir()
    before = {"species_approach": "hierarchical", "tracking": "careful", "batch_size": 64, "region": "uk"}
    rp.params.write_text(json.dumps({"params": before}))
    now = {**before, "species_approach": "country", "tracking": "simple", "batch_size": 8}
    cli._same_settings_as_before(rp, now)                       # no finished parts yet: fine
    (rp.chunks / "d_chunk_00001_summary.json").write_text(json.dumps({"status": "complete"}))
    with pytest.raises(SystemExit) as e:
        cli._same_settings_as_before(rp, now)
    msg = str(e.value)
    assert "--set species_approach=hierarchical --set tracking=careful" in msg and "batch_size" not in msg
    assert "--redo" in msg
    cli._same_settings_as_before(rp, {**before, "batch_size": 8})   # batch size doesn't change results
