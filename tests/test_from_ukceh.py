"""cehbio run --from-ukceh: running on files already uploaded to UKCEH, with the person's own upload login."""
from __future__ import annotations

import json

import pytest

from ceh_biomonitoring import cli, fromukceh, pipelines
from ceh_biomonitoring.settings import Settings

from test_engine import FakePipeline

STORED = {"bird1.wav": b"b1", "quiet1.wav": b"q1", "bird2.wav": b"b2", "notes.txt": b"x", "quiet2.WAV": b"q2"}


class Svc:
    """A stand-in for the upload service: one deployment, a few stored files."""
    def __init__(self, batch=True):
        self.batch, self.calls = batch, []

    def deployments(self):
        return [{"deployment_id": "dep000105", "location_name": "Wood", "country": "Costa Rica", "country_code": "CRI"}]

    def list_files(self, base, name_prefix="", progress=None):
        self.calls.append(("list", base))
        return [{"filename": n, "size": len(b), "stored": "2026-12-01"} for n, b in STORED.items()]

    def download_links(self, base, names):
        self.calls.append(("links", tuple(names)))
        return {n: f"link://{base['country']}/{base['deployment']}/{base['data_type']}/{n}" for n in names} if self.batch else None

    def download_link(self, base, name):
        self.calls.append(("link", name))
        return f"link://{base['country']}/{base['deployment']}/{base['data_type']}/{name}"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("CEHBIO_CONFIG_DIR", str(tmp_path / "cfg"))
    s = Settings.load(profile="local", overrides={"outputs_root": str(tmp_path / "out"), "tmp_root": str(tmp_path / "tmp")},
                      settings_file=tmp_path / "none.yml")
    monkeypatch.setattr(cli, "_settings", lambda a: s)
    monkeypatch.setattr(pipelines, "get", lambda name: FakePipeline())
    fetched = []

    def fetch(link, dest, attempts=3):
        fetched.append(link)
        dest.write_bytes(STORED[link.rsplit("/", 1)[1]])
    monkeypatch.setattr(fromukceh, "_fetch", fetch)
    monkeypatch.setattr(fromukceh, "_svc", None)
    return s, fetched


def _run(monkeypatch, svc, *extra):
    monkeypatch.setattr(fromukceh.upload, "login", lambda settings, check=True: svc)
    monkeypatch.setattr(fromukceh, "_svc", None)
    cli.main(["run", "fake", "--deployment", "wood", "--from-ukceh", "--data-type", "x", "--files-per-chunk", "2", *extra])


def test_runs_on_uploaded_files_fetched_a_batch_at_a_time(setup, monkeypatch, capsys):
    s, fetched = setup
    svc = Svc()
    _run(monkeypatch, svc)
    out = capsys.readouterr().out
    root = s.outputs_root / "fake" / "costa-rica" / "dep000105"
    files = list((root).rglob("dep000105_files.csv"))
    assert files, out
    assert "Finished: 4 files" in out
    assert sorted(l.rsplit("/", 1)[1] for l in fetched) == ["bird1.wav", "bird2.wav", "quiet1.wav", "quiet2.WAV"]
    assert all(l.startswith("link://cri/dep000105/x/") for l in fetched)       # the login's own deployment only
    assert [c for c in svc.calls if c[0] == "link"] == []                       # one request per part, not per file
    assert len([c for c in svc.calls if c[0] == "links"]) == 2                  # 4 files, 2 per part
    chunk = json.loads(next((root / "working").rglob("dep000105_chunk_00001.json")).read_text())
    assert chunk["source"] == "ukceh" and chunk["ukceh"] == {"country": "cri", "deployment": "dep000105", "data_type": "x"}
    assert not list((s.tmp_root).rglob("*.wav"))                               # downloaded files are cleared away
    cli.main(["status", "fake", "--project", "costa-rica", "--deployment", "dep000105"])   # found again afterwards
    assert "4 of 4" in capsys.readouterr().out


def test_older_service_gives_one_link_per_file(setup, monkeypatch, capsys):
    s, fetched = setup
    svc = Svc(batch=False)
    _run(monkeypatch, svc, "--max-files", "2", "--project", "test")
    assert len([c for c in svc.calls if c[0] == "link"]) == 2 and len(fetched) == 2
    assert (s.outputs_root / "fake" / "test" / "dep000105").is_dir()


def test_from_ukceh_doesnt_mix_with_other_sources_and_needs_a_saved_login_on_a_cluster(setup, monkeypatch, tmp_path):
    s, _ = setup
    monkeypatch.setattr(fromukceh.upload, "login", lambda settings, check=True: Svc())
    with pytest.raises(SystemExit, match="leave out --folder"):
        cli.main(["run", "fake", "--deployment", "wood", "--from-ukceh", "--folder", str(tmp_path)])
    s.values.setdefault("slurm", {})["enabled"] = True
    monkeypatch.setattr(fromukceh, "has_saved_login", lambda settings: False)
    with pytest.raises(SystemExit, match="credentials file"):
        cli.main(["run", "fake", "--deployment", "wood", "--from-ukceh"])
