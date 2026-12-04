# Walkthrough: birds, from install to report

This takes one site's audible recordings through the whole toolkit: install, a species list, finding the birds, checking them, and a report. The example is a recorder called `wood-1` in a project called `my-woods`, near Wallingford (51.60, −1.12). Change the names, place and folders to yours.

> ⚠️ **The models make mistakes.** Every species they report is a suggestion until an expert has listened to it (step 7).

## 1. Install (once)

**Windows:** download the toolkit from [github.com/NERC-CEH/ceh-biomonitoring](https://github.com/NERC-CEH/ceh-biomonitoring) (green **Code** button, then **Download ZIP**), unzip it, and double-click **`install-windows.bat`**. It shows a menu: type `1 4 5` (birds, expert checks and videos) and press Enter.

**Mac or Linux:**

```bash
git clone https://github.com/NERC-CEH/ceh-biomonitoring.git
cd ceh-biomonitoring
./install.sh birds validation videos
```

`birds` is BirdNET and Perch; `validation` makes clips for experts; `videos` makes soundscapes. Reports are always included. It takes a few minutes and keeps everything in one folder of its own.

Then open a **new** terminal window and check:

```bash
cehbio check          # where your results will go, and anything missing
cehbio pipelines      # birds should be listed
```

You should see something like this (your own folder, and `installed` next to birds):

```
Machine profile : local
Results folder  : C:\Users\you\ceh-biomonitoring-results
Cluster (Slurm) : no: runs on this computer
Object store    : not set up (only needed if your data are in an object store such as JASMIN's)
Pipeline birds  : installed
```

Later, `cehbio update` gets the newest code and models.

## 2. Try the example data

```bash
cehbio examples run birds
```

This downloads three short recordings (a Robin, a Blackbird and a Wren), runs BirdNET on them and says **PASS** or **PROBLEM**. To try Perch instead: `cehbio examples run birds --set model=perch` (the first Perch run downloads the model, about 400 MB).

## 3. Get your data ready

**Recordings in one folder per recorder**, e.g. `E:/my-woods/wood-1/`. They're never moved, changed or deleted.

**File names must give the date and time**, so each detection gets its time and month. AudioMoth (`20260511_050000.WAV`) and Song Meter names are read automatically: tell it the recorder with `--device`. `cehbio devices` lists the recorders it knows; other names are covered in [Recorders and file names](../recorders.md).

**Which model?**

| | **BirdNET** (default) | **Perch** |
|---|---|---|
| Species | about 6,000 worldwide | about 15,000 worldwide |
| Licence | **non-commercial use only** (CC BY-NC-SA 4.0) | Apache 2.0: commercial use allowed |
| Scores | confidence 0–1, cut-off 0.25 | a "logit" with no fixed range; no cut-off until you've checked scores by listening |

**A sites file** for the report (step 8), `sites.csv`:

```csv
deployment,latitude,longitude,timezone,clock,start,end
wood-1,51.60,-1.12,Europe/London,UTC,2026-04-01,2026-07-31
```

`clock` is what the recorder's clock kept: `UTC`, `local` or an offset like `+08:00`. `start` and `end` are when it went out and came in.

## 4. Make a species list, and check it

A list of the birds that could be at the site stops the models reporting birds never recorded nearby, such as American birds in Oxfordshire.

```bash
cehbio species-list --taxon birds --lat 51.60 --lon -1.12 --since 2015 --out lists/wood-1_birds.csv
```

This lists the birds GBIF has records of within 25 km since 2015, with how many records each has. Species with fewer than 5 are marked in the `check` column.

> ⚠️ **It's a starting point, not a checklist.** GBIF records include misidentified, old and vagrant birds, and miss birds nobody has recorded. **Open `lists/wood-1_birds.csv` in Excel and go through it**, ideally with a local birder: delete birds that shouldn't be there, starting with the `check` column, and add any that are missing. Where a county or national checklist exists, use it instead.

More: [Species lists](../species-lists.md).

## 5. Find the birds

**A short test first**, on 20 recordings:

```bash
cehbio run birds --folder E:/my-woods/wood-1 --project my-woods --deployment wood-1 --device audiomoth --set species_list=lists/wood-1_birds.csv --max-files 20
```

When that works, **run on everything** (the same command without `--max-files 20`). For Perch, add `--set model=perch`.

Useful settings (add each as `--set name=value`):

| Setting | |
|---|---|
| `model=perch` | Perch instead of BirdNET |
| `min_conf=0.25` | BirdNET's cut-off (higher: fewer, surer detections) |
| `logit_threshold=...` | Perch's cut-off, once you've checked scores against recordings you've listened to |
| `save_scores=true` | Perch: keep every score, so you can change the cut-off later without re-running |
| `lat=51.6`, `lon=-1.1`, `week=20` | BirdNET's own location filter, instead of a species list |
| `species_list_action=remove` | leave birds that aren't on your list out of the results (normally they're kept but marked, see below) |

**Birds not on your list** are kept, but marked: their `in_species_list` column says False. Reports and expert checks leave them out. Most are the model's mistakes, but now and then one is a real rare visitor, so they aren't thrown away ([Birds](../birds.md)).

**Follow it:** `cehbio status` (or `cehbio status --watch`). A run can be stopped and started again: it carries on where it left off. On a cluster with Slurm, such as JASMIN, the same command sends the work to the cluster ([Running and results](../running.md)).

## 6. Look at the results

In your results folder (`cehbio check` shows where): `ceh-biomonitoring-results/birds/my-woods/wood-1/`.

| File | |
|---|---|
| `wood-1_detections.csv` | every detection: open in Excel |
| `wood-1_detections.parquet` | the same, smaller and faster (R: `arrow::read_parquet()`, Python: `pandas.read_parquet()`) |
| `wood-1_files.csv` | every recording, and whether it worked |
| `READ ME.txt` | what each file is |

The main columns: `filename`, `start_time` and `end_time` (seconds into the recording), `species_name`, `common_name` (BirdNET), `confidence` (BirdNET) or `logit` (Perch), `file_datetime`, and `unlikely_this_month` (a species the list says is unusual that month). More: [Birds](../birds.md#results).

**A score is not a chance of being right.** Higher means the model is surer, but a BirdNET `confidence` of 0.9 doesn't mean 9 in 10 such detections are right, and a Perch `logit` has no fixed meaning at all. The same score can be good for one species and poor for another. So:

- **listen before you trust a cut-off.** Pick a cut-off from your own checks (step 7), and expect it to differ between species;
- **check the rare ones first.** A species with only one or two detections at a site, or one that's unusual there, is the most likely to be wrong: listen to it before you report it;
- **watch for sounds that fool the models**: insects, rain, wind, and distant or overlapping calls. Most wrong names are other birds that really are there (a Song Thrush read as a Nightingale, say), not noise;
- **not detected doesn't mean not there.** The models miss many birds, especially quiet, distant or overlapping calls, and a higher cut-off misses more. Even common, loud birds can go unnoticed in a recording. Use detections to show a bird was there, not that it wasn't, and compare counts for one species between sites or months rather than between species.

## 7. Have them checked by experts

An expert listens to a few clips of each species, so the site's list is confirmed or corrected:

```bash
cehbio validate sample birds --for site-lists ~/ceh-biomonitoring-results/birds/my-woods/wood-1 --project my-woods-birds
cehbio validate prepare --project my-woods-birds
```

That chooses 2 clips per species (the clearest ones, on different days), plus any species heard in an unusual month, and cuts them with spectrograms and a spreadsheet, in `ceh-biomonitoring-results/labelling/birds/my-woods-birds/2_for_experts/`. Send that folder to the expert. When the spreadsheet comes back, put it in `3_answers/returned/` and:

```bash
cehbio validate collect --project my-woods-birds
```

The answers are in `3_answers/`, next to what the model said. More: [Manual validation](../validation.md).

## 8. Make a report

```bash
cehbio report birds --project my-woods --sites sites.csv
```

![The top of a deployment's report: a warning that the names are suggestions, the summary, and when the device was working](../images/report-example.png)

*The top of a report (here a light trap's; bird and bat reports have the same sections).*

One page per deployment and one for the project, in `ceh-biomonitoring-results/birds/my-woods/report/`: when the recorder was working, activity per hour with the weather, the most recorded species, and how it was done. Add `--format html docx pdf` for Word and PDF too. For commercial work, add `--use commercial`: the weather and licence checks follow. The tables behind it (`cehbio report-data birds ...`) open in Excel. More: [Reporting](../reporting.md).

After new results, add `--refresh` to remake it.

## 9. Make a soundscape (optional)

```bash
cehbio soundscape birds --project my-woods --deployment wood-1
```

The day with most species: each species' best moment, with its sound and a moving spectrogram, and the whole day at a glance. More: [Videos and soundscapes](../videos.md). Check a video before you share it: it uses the models' suggestions.

## If something goes wrong

| | |
|---|---|
| `cehbio` isn't recognised | open a **new** terminal window after installing |
| times are wrong or missing | the file names weren't read: check `--device`, or see [Recorders and file names](../recorders.md) |
| a run stopped | run the same command again: finished parts are kept |
| some files failed | `wood-1_files.csv` says which and why; a failed file is never mistaken for an empty one |
| every file failed | it says `FAILED`. The `error` column of `wood-1_files.csv` says why: fix that, then run again with `--redo` (finished parts would otherwise be kept) |
| anything else | `cehbio check`, then the [Help](../../README.md#help) section |
