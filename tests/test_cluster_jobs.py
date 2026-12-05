"""Which cluster jobs each pipeline asks for: GPUs where its model can use one, several CPUs where it can't."""
from __future__ import annotations

import pytest

from ceh_biomonitoring import pipelines, slurm
from ceh_biomonitoring.pipelines import birds as B
from ceh_biomonitoring.settings import Settings


CLUSTER = """
slurm:
  enabled: true
  partition: cpus
  qos: standard
  cpus: 1
  multi_cpu: {qos: high, cpus: 8}
  gpu: {partition: gpus, qos: gpuq, gres: "gpu:1"}
"""


def _job(tmp_path, pipeline, params=None, cluster=True, use_gpu=None):
    """A job script for an example Slurm cluster with CPU and GPU queues (or a machine without Slurm)."""
    f = tmp_path / ("cluster.yml" if cluster else "none.yml")
    if cluster:
        f.write_text(CLUSTER)
    s = Settings.load(profile="local", settings_file=f)
    chunk = tmp_path / "c1.json"
    chunk.write_text("{}")
    script = slurm.write_job(s, pipelines.get(pipeline), "x", "dep1", [chunk], tmp_path / "jobs",
                             use_gpu=use_gpu, params=params or {})
    return script.read_text()


@pytest.mark.parametrize("pipeline,params", [("bats", {}), ("images", {}), ("birds", {"model": "perch"})])
def test_gpu_pipelines_go_to_the_gpus(tmp_path, pipeline, params):
    job = _job(tmp_path, pipeline, params)
    assert "--partition=gpus" in job and "--gres=gpu:1" in job and "--qos=gpuq" in job


def test_birdnet_gets_several_cpus(tmp_path):
    job = _job(tmp_path, "birds", {"model": "birdnet"})
    assert "--partition=cpus" in job and "--qos=high" in job and "--cpus-per-task=8" in job
    assert "gres" not in job


def test_cpu_flag_and_machines_without_gpus(tmp_path):
    job = _job(tmp_path, "bats", use_gpu=False)
    assert "--partition=cpus" in job and "--qos=standard" in job and "--cpus-per-task=1" in job
    assert "gres" not in _job(tmp_path, "birds", {"model": "perch"}, cluster=False)


def test_perch_picks_googles_gpu_or_cpu_version():
    assert B.perch_handle({}, gpu=True).endswith("/perch_v2") and B.perch_handle({}, gpu=False).endswith("/perch_v2_cpu")
    assert B.perch_handle({"perch_kaggle_handle": "my/own/perch"}, gpu=True) == "my/own/perch"


def test_update_installs_a_plugins_own_dependencies(tmp_path):
    from ceh_biomonitoring.update import plugin_requirements
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["ceh-biomonitoring>=0.3.0", "python-docx>=1.1", "docxcompose>=1.4"]\n')
    assert plugin_requirements(tmp_path) == ["python-docx>=1.1", "docxcompose>=1.4"]
    assert plugin_requirements(tmp_path / "missing") == []
