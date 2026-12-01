"""Plain help for people new to the command line."""
from __future__ import annotations

import pytest

from ceh_biomonitoring import cli, pipelines
from ceh_biomonitoring.pipelines import base


def test_cehbio_on_its_own_says_where_to_start(capsys):
    cli.main([])
    out = capsys.readouterr().out
    assert "Where to start" in out and "cehbio check" in out and "walkthroughs" in out


def test_moths_means_images():
    assert pipelines.get("moths").name == "images" and pipelines.get("Bat").name == "bats"
    with pytest.raises(SystemExit, match="light-trap photos are 'images'"):
        pipelines.get("frogs")


def test_a_missing_part_is_said_plainly(monkeypatch):
    with pytest.raises(base.NotInstalled, match="isn't installed yet") as e:
        base.require("surely_not_a_real_module_xyz", "birds")
    assert "cehbio_install(\"birds\")" in str(e.value)
    assert isinstance(e.value, ImportError)          # code that checks for ImportError still works
