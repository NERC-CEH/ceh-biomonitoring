"""Platforms: HOW a selection is packaged for the experts who check it. One module per platform:

  audio-clips   short WAV clips plus a spreadsheet for the verdicts (birds, bats)
  mothbot       packages for the Mothbot labelling site: crops, records, clusters (images)

A new platform needs only a module with GROUPS (the groups it takes) and prepare(selection, out,
settings=..., blind=..., bucket=..., source_root=..., **options) -> summary dict, and a line below.
If it can read the experts' answers back, it also has reads(path) -> bool (is this one of its answer
files?) and collect(selection, paths) -> the answers table that `cehbio validate collect` writes.
The sampling (sampling.py) stays the same whichever platform is used.

Add-on packages can add platforms without changing this file, through the entry point group
"ceh_biomonitoring.validation_platforms" (name = "package.module").
"""
from importlib.metadata import entry_points

PLATFORMS = {
    "audio-clips": "ceh_biomonitoring.validation.platforms.audio_clips",
    "mothbot": "ceh_biomonitoring.validation.platforms.mothbot",
}
DEFAULT_FOR = {"birds": "audio-clips", "bats": "audio-clips", "images": "mothbot"}
BUILT_IN = frozenset(PLATFORMS)

try:
    for _ep in entry_points(group="ceh_biomonitoring.validation_platforms"):
        PLATFORMS.setdefault(_ep.name, _ep.value)
except Exception:  # noqa: BLE001 - a broken add-on mustn't stop the built-in platforms
    pass
