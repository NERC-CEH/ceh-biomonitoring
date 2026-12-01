"""What a pipeline is.

A pipeline only has to say what files it wants and how to process a folder of them.
Listing files, chunking, downloading, Slurm, combining outputs and provenance are shared.

To add a pipeline: subclass Pipeline in a new module under ceh_biomonitoring/pipelines/,
list it in REGISTRY (pipelines/__init__.py) and add an install extra in pyproject.toml.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd


@dataclass
class ChunkResult:
    detections: pd.DataFrame                                  # one row per detection
    no_detections: list[dict] = field(default_factory=list)   # files processed with nothing found
    failed: list[dict] = field(default_factory=list)          # files that could not be processed
    models: dict = field(default_factory=dict)                # model names / versions actually used


class Pipeline:
    name: str = ""                 # used on the command line: cehbio run <name>
    title: str = ""                # one-line description for `cehbio pipelines`
    extra: str = ""                # pip extra that installs it: pip install -e ".[<extra>]"
    data_type: str = ""            # object-store folder under each deployment
    extensions: tuple[str, ...] = ()
    key_field: str = "keys"        # field name in chunk JSONs (kept for older chunk files)
    output_name: str = "detections"  # what one output row is: e.g. detections
    media: tuple[str, ...] = ()      # which device media it accepts: ("audio",) or ("images",)
    needs_gpu: bool = False        # sent to a GPU on a cluster (see wants_gpu)
    files_per_chunk: int | None = None   # None = the settings' chunking.files_per_chunk
    defaults: dict = {}

    def wants_gpu(self, params: dict) -> bool:
        """On a cluster: send these settings' jobs to a GPU? (e.g. Perch yes, BirdNET no)"""
        return self.needs_gpu

    def wants_cpus(self, params: dict) -> int:
        """On a cluster, for CPU jobs: how many CPUs these settings can use at once."""
        return 1

    def group_files(self, keys: list[str], device: dict | None = None,
                    timestamp_pattern: str | None = None) -> list[list[str]] | None:
        """Optional: files that must stay together in one chunk, in order (e.g. one night of images,
        so tracking is never broken mid-night). None = split into equal-sized chunks."""
        return None

    def after_combine(self, ddir: Path, deployment: str, detections: pd.DataFrame, files: pd.DataFrame,
                      params: dict) -> dict:
        """Optional: build extra outputs once all chunks are combined. Returns extra fields for the QA file."""
        return {}

    def check_installed(self) -> None:
        """Raise ImportError with a friendly message if this pipeline's extra isn't installed."""

    def params(self, overrides: dict | None = None) -> dict:
        return {**self.defaults, **{k: v for k, v in (overrides or {}).items() if v is not None}}

    def process(self, files: list[tuple[str, Path]], chunk: dict, params: dict, workdir: Path) -> ChunkResult:
        """files: (object-store key, local path) pairs already downloaded into `workdir`."""
        raise NotImplementedError


class NotInstalled(ImportError):
    """A pipeline (or other part) whose packages aren't installed: said plainly, without a traceback."""


def install_hint(extra: str) -> str:
    import sys
    if sys.platform.startswith("win"):
        return (f"  - Double-click install-windows.bat (in the toolkit folder you downloaded) and type:  {extra}\n"
                f'  - or, in R:  cehbio::cehbio_install("{extra}")')
    return f'  - In the toolkit folder:  ./install.sh {extra}\n  - or, in R:  cehbio::cehbio_install("{extra}")'


def require(module: str, extra: str) -> None:
    """Check a package is installed *without importing it* (importing TensorFlow/PyTorch takes ~20 s)."""
    import importlib.util
    if importlib.util.find_spec(module) is None:
        raise NotInstalled(f"This needs the '{extra}' part of the toolkit, which isn't installed yet. To add it:\n"
                           f"{install_hint(extra)}\nThen open a new terminal and try again. (Missing: {module})")
