# Walkthrough: bats, from install to report

This takes one site's ultrasonic recordings through the whole toolkit: install, a species list, finding the bat calls, checking them, and a report. The example is a detector called `barn-1` in a project called `my-woods`, near Wallingford (51.60, −1.12). Change the names, place and folders to yours.

> ⚠️ **The model makes mistakes, and was trained on UK bats.** Many bat species have very similar calls (*Myotis* especially), and outside the UK its species suggestions are only a guide. Every species is a suggestion until an expert has checked it (step 7).

## 1. Install (once)

**Windows:** download the toolkit from [github.com/NERC-CEH/ceh-biomonitoring](https://github.com/NERC-CEH/ceh-biomonitoring) (green **Code** button, then **Download ZIP**), unzip it, and double-click **`install-windows.bat`**. It shows a menu: type `2 4 5` (bats, expert checks and videos) and press Enter.

**Mac or Linux:**

```bash
git clone https://github.com/NERC-CEH/ceh-biomonitoring.git
cd ceh-biomonitoring
./install.sh bats validation videos
```

`bats` is BatDetect2; `validation` makes clips for experts (with slowed-down copies you can hear); `videos` makes soundscapes. Reports are always included.

Then open a **new** terminal window and check:

```bash
cehbio check          # where your results will go, and anything missing
cehbio pipelines      # bats should be listed
```

You should see something like this (your own folder, and `installed` next to bats):

```
Machine profile : local
Results folder  : C:\Users\you\ceh-biomonitoring-results
Cluster (Slurm) : no: runs on this computer
Object store    : not set up (only needed if your data are in an object store such as JASMIN's)
Pipeline bats   : installed
```

Later, `cehbio update` gets the newest code and models.

## 2. Try the example data

```bash
cehbio examples run bats
```

This downloads three short recordings (common pipistrelle, Daubenton's bat and noctule), runs BatDetect2 and says **PASS** or **PROBLEM**.

## 3. Get your data ready

**Recordings in one folder per detector**, e.g. `E:/my-woods/barn-1/`. They're never moved, changed or deleted. They must be **ultrasonic**: recorded at 192 kHz or more.

**File names must give the date and time**, so each call gets its night and month. AudioMoth (`20260511_220000.WAV`) and Song Meter names are read automatically: tell it the detector with `--device`. `cehbio devices` lists the ones it knows; other names are covered in [Recorders and file names](../recorders.md).

**A night** runs from noon to noon and is named by the evening it starts, so calls after midnight belong to the night before.

**A sites file** for the report (step 8), `sites.csv`:

```csv
deployment,latitude,longitude,timezone,clock,start,end
barn-1,51.60,-1.12,Europe/London,UTC,2026-05-01,2026-09-30
```

`clock` is what the detector's clock kept: `UTC`, `local` or an offset like `+08:00`. `start` and `end` are when it went out and came in.

## 4. Make a species list, and check it

A list of the bats recorded near the site flags calls of species never recorded there, which are usually misidentifications.

```bash
cehbio species-list --taxon bats --lat 51.60 --lon -1.12 --since 2015 --out lists/barn-1_bats.csv
```

This lists the bats GBIF has records of within 25 km since 2015, with how many records each has. Species with fewer than 5 are marked in the `check` column.

> ⚠️ **It's a starting point, not a checklist.** Bats are under-recorded, so GBIF misses species that are there, and includes some misidentified records. **Open `lists/barn-1_bats.csv` in Excel and go through it**, ideally with your local bat group: delete species that shouldn't be there and add any that are missing. Where a county or national list exists, use it instead.

More: [Species lists](../species-lists.md).

## 5. Find the bat calls

**A short test first**, on 20 recordings:

```bash
cehbio run bats --folder E:/my-woods/barn-1 --project my-woods --deployment barn-1 --device audiomoth --set species_list=lists/barn-1_bats.csv --max-files 20
```

When that works, **run on everything** (the same command without `--max-files 20`).

Useful settings (add each as `--set name=value`):

| Setting | Default | |
|---|---|---|
| `detection_threshold` | `0.3` | calls scoring below this are left out: lower finds more calls but more false ones |
| `species_list_action` | `flag` | `remove` drops calls of unlisted species instead of flagging them |
| `species_list_unlikely` | `flag` | `remove` also drops species the list marks unlikely that month |

**Follow it:** `cehbio status` (or `cehbio status --watch`). If a run stops, run the same command again: finished parts are kept. On a cluster with Slurm, such as JASMIN, the same command sends the work to the cluster ([Running and results](../running.md)).

## 6. Look at the results

In your results folder (`cehbio check` shows where): `ceh-biomonitoring-results/bats/my-woods/barn-1/`.

| File | |
|---|---|
| `barn-1_detections.csv` | every call: open in Excel |
| `barn-1_detections.parquet` | the same, smaller and faster |
| `barn-1_files.csv` | every recording, and whether it worked |
| `READ ME.txt` | what each file is |

The main columns: `filename`, `start_time`, `end_time`, `species_name`, `class_probability` (how sure of the species), `detection_probability` (how sure it's a bat call at all), `low_freq` and `high_freq` (Hz), `file_datetime`, and `in_species_list` and `unlikely_this_month` from your list. More: [Bats](../bats.md#results).

Calls are grouped into **passes** (calls of one species with pauses of up to 1 s) for the report and the expert check: one pass is one bat flying past, not one call.

## 7. Have them checked by experts

An expert listens to a few passes of each species at the site:

```bash
cehbio validate sample bats --for site-lists ~/ceh-biomonitoring-results/bats/my-woods/barn-1 --project my-woods-bats
cehbio validate prepare --project my-woods-bats
```

That chooses 2 passes per species (the clearest ones, on different nights), plus any species in an unusual month, and cuts them as clips with spectrograms and **slowed-down copies (10 times) you can hear**, with a spreadsheet, in `ceh-biomonitoring-results/labelling/bats/my-woods-bats/2_for_experts/`. Use `--per-species 5` for more. Send that folder to the expert. When the spreadsheet comes back, put it in `3_answers/returned/` and:

```bash
cehbio validate collect --project my-woods-bats
```

The answers are in `3_answers/`, next to what the model said. More: [Manual validation](../validation.md).

## 8. Make a report

```bash
cehbio report bats --project my-woods --sites sites.csv
```

![The top of a deployment's report: a warning that the names are suggestions, the summary, and when the device was working](../images/report-example.png)

*The top of a report (here a light trap's; bird and bat reports have the same sections).*

One page per deployment and one for the project, in `ceh-biomonitoring-results/bats/my-woods/report/`: the nights the detector was working, activity per hour with each night's weather and the moon, the species most often recorded (as passes), and how it was done. Add `--format html docx pdf` for Word and PDF too. **BatDetect2 is non-commercial only**: for commercial work, check its licence first ([front page](../../README.md#models-licences-and-acknowledgements)). The tables behind it (`cehbio report-data bats ...`) open in Excel. More: [Reporting](../reporting.md).

After new results, add `--refresh` to remake it.

## 9. Make a soundscape (optional)

```bash
cehbio soundscape bats --project my-woods --deployment barn-1 --night 2026-05-11
```

Each species' best moment that night, slowed down ten times so you can hear it, with a moving spectrogram. More: [Videos and soundscapes](../videos.md). Check a video before you share it: it uses the model's suggestions.

## If something goes wrong

| | |
|---|---|
| `cehbio` isn't recognised | open a **new** terminal window after installing |
| no calls at all | check the recordings are ultrasonic (192 kHz or more) |
| times or nights are wrong | the file names weren't read, or the clock was in another time zone: check `--device` and the `clock` in your sites file ([Recorders and file names](../recorders.md)) |
| a run stopped | run the same command again: finished parts are kept |
| anything else | `cehbio check`, then the [Help](../../README.md#help) section |
