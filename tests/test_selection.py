"""--from / --to / --only: run on some of a deployment's files; running again says what's changed."""
from argparse import Namespace
from datetime import date
from pathlib import Path

import pytest

from ceh_biomonitoring import cli, pipelines, runner, selection as S
from ceh_biomonitoring.settings import Settings

PATTERN = "*_YYYYMMDD_hhmmss"
LOCAL = {"country_name": "local", "country_folder": "local", "bucket_code": "local"}


def test_dates_are_read_whole_years_and_months():
    assert S.parse_day("2027") == date(2027, 1, 1) and S.parse_day("2027", end=True) == date(2027, 12, 31)
    assert S.parse_day("2028-02", end=True) == date(2028, 2, 29)
    assert S.parse_day("2027-06-15") == date(2027, 6, 15)
    with pytest.raises(SystemExit, match="YYYY-MM-DD"):
        S.parse_day("June")
    with pytest.raises(SystemExit, match="after"):
        S.Selection("2027-07", "2027-06")


def test_photos_and_bats_go_by_night_birds_by_day():
    k = "trap/cam_20270601_030000.jpg"                    # 3 am on 1 June: the night of 31 May
    assert S.file_day(k, "images", None, PATTERN) == date(2027, 5, 31)
    assert S.file_day(k.replace(".jpg", ".wav"), "bats", None, PATTERN) == date(2027, 5, 31)
    assert S.file_day(k.replace(".jpg", ".wav"), "birds", None, PATTERN) == date(2027, 6, 1)
    assert S.file_day("trap/notes.jpg", "birds", None, PATTERN) is None


def test_selection_keeps_and_counts():
    keys = ["a/cam_20260815_220000.jpg", "a/cam_20270601_220000.jpg", "a/cam_20270602_010000.jpg",
            "b/cam_20270701_220000.jpg", "a/nodate.jpg"]
    kept, n = S.Selection("2027-06", "2027-06").apply(keys, "images", None, PATTERN)
    assert kept == keys[1:3] and (n["outside_dates"], n["no_date"]) == (2, 1)
    assert "nights 2027-06-01 to 2027-06-30: 2 of 5 files" in S.report(S.Selection("2027-06", "2027-06"), n, "images")
    kept, _ = S.Selection(only=["b/"]).apply(keys, "images")
    assert kept == ["b/cam_20270701_220000.jpg"]
    kept, _ = S.Selection(only=["CAM_2026*"]).apply(keys, "images")      # a pattern for the name, any case
    assert kept == ["a/cam_20260815_220000.jpg"]
    _, n = S.Selection("2030").apply(keys, "images", None, PATTERN)
    assert "run from 2026-08-15 to 2027-07-01" in S.nothing_kept(S.Selection("2030"), n, "images")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("CEHBIO_CONFIG_DIR", str(tmp_path / "cfg"))
    s = Settings.load(profile="local", overrides={"outputs_root": str(tmp_path / "out"), "tmp_root": str(tmp_path / "tmp")},
                      settings_file=tmp_path / "none.yml")
    card = tmp_path / "card"
    card.mkdir()
    for d in ("20261001", "20270601", "20270602"):
        (card / f"cam_{d}_220000.jpg").write_bytes(b"jpg")
    return s, card, pipelines.get("images")


def _args(card, **kw):
    a = dict(folder=str(card), project="p", timestamp_pattern=PATTERN, max_files=None, date_from=None, date_to=None,
             only=None, data_type=None, files_per_chunk=None, no_new_check=False)
    a.update(kw)
    return Namespace(**a)


def _listed(paths):
    return sorted(Path(k).name for k in cli._listed_keys(paths, "image_keys"))


def test_run_lists_only_the_chosen_nights(setup, capsys):
    s, card, p = setup
    paths = cli._make_keys(s, p, "p", "trap1", _args(card, date_from="2027"), LOCAL)
    assert _listed(paths) == ["cam_20270601_220000.jpg", "cam_20270602_220000.jpg"]
    assert "2 of 3 files" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="run from 2026-10-01 to 2027-06-02"):
        cli._make_keys(s, p, "p", "trap2", _args(card, date_from="2030"), LOCAL)


def test_running_again_warns_about_new_files(setup, capsys):
    s, card, p = setup
    cli._make_keys(s, p, "p", "trap1", _args(card), LOCAL)
    capsys.readouterr()
    cli._make_keys(s, p, "p", "trap1", _args(card), LOCAL)
    assert "No files added" in capsys.readouterr().out
    (card / "cam_20280101_220000.jpg").write_bytes(b"jpg")            # next season's photos arrive
    paths = cli._make_keys(s, p, "p", "trap1", _args(card), LOCAL)
    out = capsys.readouterr().out
    assert "1 file has been added" in out and "--from 2028-01-01" in out
    assert len(_listed(paths)) == 3, "carries on with the earlier list"
    cli._make_keys(s, p, "p", "trap1", _args(card, no_new_check=True), LOCAL)
    assert "added" not in capsys.readouterr().out


def test_running_again_after_a_test_or_with_other_dates(setup, capsys):
    s, card, p = setup
    cli._make_keys(s, p, "p", "trap1", _args(card, max_files=1), LOCAL)     # "a short test first"
    capsys.readouterr()
    again = cli._make_keys(s, p, "p", "trap1", _args(card, max_files=1), LOCAL)
    assert len(_listed(again)) == 1, "the same test again carries on"
    capsys.readouterr()
    full = cli._make_keys(s, p, "p", "trap1", _args(card), LOCAL)             # "then the same command without it"
    assert "test on 1 file:" in capsys.readouterr().out
    assert len(_listed(full)) == 3, "the full run lists every file, not just the test's"
    rp1 = runner.paths(s, p, "p", "trap1")
    assert list(rp1.working.glob("test_run_*/file_lists/manifest.json")), "the test is kept aside"
    cli._make_keys(s, p, "p", "trap2", _args(card, date_from="2027"), LOCAL)
    capsys.readouterr()
    cli._make_keys(s, p, "p", "trap2", _args(card, date_from="2026"), LOCAL)
    out = capsys.readouterr().out
    assert "that list is used" in out and "new --project" in out
    rp = runner.paths(s, p, "p", "trap2")
    assert '"from": "2027"' in rp.manifest.read_text()
