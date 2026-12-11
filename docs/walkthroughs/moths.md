# Walkthrough: moths, from install to report

This takes one light trap's photos through the whole toolkit: install, a species list, finding and naming the insects, checking them, and a report. The example is a LepiSense trap called `trap-1` in a project called `farm1`, in the UK near Wallingford (51.60, −1.12). Change the names, place, region and folders to yours.

> ⚠️ **These models are still in development and far from perfect.** Detection misses some insects and picks up some things that aren't insects, and species suggestions are often wrong, especially for similar-looking moths and in regions with few training photos. Treat every result as a suggestion until an expert has checked it (step 7).

## 1. Install (once)

**Windows:** download the toolkit from [github.com/NERC-CEH/ceh-biomonitoring](https://github.com/NERC-CEH/ceh-biomonitoring) (green **Code** button, then **Download ZIP**), unzip it, and double-click **`install-windows.bat`**. It shows a menu: type `3 4 5` (moths, expert checks and videos) and press Enter.

**Mac or Linux:**

```bash
git clone https://github.com/NERC-CEH/ceh-biomonitoring.git
cd ceh-biomonitoring
./install.sh images validation videos
```

`images` is the insect detector and the moth models (it needs PyTorch, so it's the biggest); `validation` makes packages for experts in [Mothbot](https://mothbot-classify.vercel.app); `videos` makes a video of a night. Reports are always included.

Then open a **new** terminal window and check:

```bash
cehbio check          # where your results will go, and anything missing
cehbio pipelines      # images should be listed
cehbio models         # the models, and which regions have a moth species model
```

You should see something like this (your own folder, and `installed` next to images):

```
Machine profile : local
Results folder  : C:\Users\you\ceh-biomonitoring-results
Cluster (Slurm) : no: runs on this computer
Object store    : not set up (only needed if your data are in an S3 object store)
Pipeline images : installed
```

A GPU makes it much faster, but a laptop is fine for a few nights. Later, `cehbio update` gets the newest code and models.

## 2. Try the example data

```bash
cehbio examples run images
```

This downloads five photos from a light trap on Anguilla (about 25 moths each), finds the insects, names the moths with the Anguilla model, follows them from photo to photo, and says **PASS** or **PROBLEM**. The first run downloads the models (a few hundred MB).

## 3. Get your data ready

**Photos in one folder per trap**, with each night's photos in their own folder or all together, e.g. `E:/farm1/trap-1/`. They're never moved, changed or deleted.

**File names must give the date and time**, so photos are grouped into nights and followed in order. Tell it the trap with `--device`: `lepisense` (LepiSense / AMI-mini) or `ami-trap`. Other names: [Recorders and file names](../recorders.md).

**A night** runs from noon to noon, named by the evening it starts: photos after midnight belong to the night before.

**Is the trap's clock right?** Traps often keep UTC, or drift. This compares the photos' times with sunset and sunrise at the site:

```bash
cehbio clock-check --folder E:/farm1/trap-1 --lat 51.60 --lon -1.12 --timezone Europe/London
```

**The region:** choose the species model for where the trap is (`cehbio models` lists them, e.g. `uk`, `costa-rica`, `thailand`, `singapore`). With no model for your region you still get insects found, moth or not, and insect order.

**A sites file** for the report (step 8), `sites.csv`:

```csv
deployment,latitude,longitude,timezone,clock,start,end
trap-1,51.60,-1.12,Europe/London,UTC,2026-05-11,2026-09-10
```

`clock` is what the trap's clock kept: `UTC`, `local` or an offset like `+08:00` (`cehbio clock-check` tells you). `start` and `end` are when it went out and came in: nights outside them, such as daylight set-up tests, are left out of the totals.

## 4. Make a species list, and check it

The moth species model knows the moths of a whole region, many of them lookalikes from elsewhere. Given a list of the moths that could be at your site, it only chooses its guesses from those.

```bash
cehbio species-list --taxon moths --lat 51.60 --lon -1.12 --since 2015 --out lists/trap-1_moths.csv
```

This lists the moths (and butterflies) GBIF has records of within 25 km since 2015, with how many records each has. Species with fewer than 5 are marked in the `check` column. In poorly recorded places, use the whole country (`--country "Costa Rica"`) or a bigger `--radius-km`, and leave out `--since`.

> ⚠️ **It's a starting point, not a checklist.** GBIF records include misidentified, old, vagrant and introduced species, and miss species nobody has recorded, which matters most in the tropics and on islands. **Open `lists/trap-1_moths.csv` in Excel and go through it** with someone who knows the local moths: delete species that shouldn't be there, starting with the `check` column, and add any that are missing. Where a national or regional checklist exists, use it instead.

More: [Species lists](../species-lists.md).

## 5. Find and name the insects

**A short test first**, on 50 photos:

```bash
cehbio run images --folder E:/farm1/trap-1 --project farm1 --deployment trap-1 --device lepisense --set region=uk --set species_list=lists/trap-1_moths.csv --max-files 50
```

When that works, **run on everything** (the same command without `--max-files 50`). Early in the season, the first photos may have no moths: `--from 2027-07-01 --max-files 50` tests on July instead ([Only some of the files](../running.md#only-some-of-the-files)).

**More accurate, but slower: the hierarchical approach.** Add `--set species_approach=hierarchical` to name the moths with MAMBO v3, one worldwide model, instead of the region's model. In our UK tests its top guess was right about 80% of the time with a species list, against about 30% for the UK model, and about 90% with its "extra views" (on by default; `--set species_extra_views=off` on a laptop). It also says how far each name can be trusted: `track_report_name` is the species when it is sure, otherwise the genus or family. More: [Two ways to name the species](../images.md#two-ways-to-name-the-species).

What it does to each photo: finds the insects, leaves out the trap's ring light (LepiSense, found for you each night), decides moth or not, gives the insect order, suggests the moth species (top 5, from your list), and follows each insect from photo to photo as a **track**.

Useful settings (add each as `--set name=value`):

| Setting | |
|---|---|
| `region=uk` | the species model (`cehbio models`) |
| `species_list=...` | guesses only from these species (or `species_list_action=reweight`: the list nudges the scores instead, so a species missing from it can still be named when the model is very sure) |
| `box_threshold=0.2` | the detector's cut-off: lower finds fainter insects, and more things that aren't |
| `mask=masks/trap-1.png` | areas always in view to ignore, such as a cable or the trap's edge ([Masks](../images.md#masks-other-things-always-in-view)) |
| `save_outlines=true` (and `pixels_per_mm=...` if not an AMI trap or LepiSense) | each insect's outline and size, for biomass |

**Follow it:** `cehbio status` (or `cehbio status --watch`). If a run stops, run the same command again: finished parts are kept. On a cluster with Slurm, the same command sends the work to the cluster, on GPUs where there are any ([Running and results](../running.md)).

**Something always in view picked up as insects?** After the test run, `cehbio mask suggest` finds the places detected in photo after photo, and `cehbio mask draw` lets you draw a mask: see [Masks](../images.md#masks-other-things-always-in-view).

## 6. Look at the results

In your results folder (`cehbio check` shows where): `ceh-biomonitoring-results/images/farm1/trap-1/`.

| File | |
|---|---|
| `trap-1_analysis_ready.parquet` | **start here**: one row per insect in each photo, with its track |
| `trap-1_tracks.parquet` | one row per insect followed through photos: when, how many photos, and **one species for the whole track** |
| `trap-1_files.csv` | every photo, and whether it worked |
| `READ ME.txt` | what each file is |

Open them in R (`arrow::read_parquet()`) or Python (`pandas.read_parquet()`).

**Count tracks, not crops.** A moth sitting on the sheet for an hour is in many photos but is one track. For more accurate tracks, add `--set tracking=careful` ([Tracking: two ways](../images.md#tracking-two-ways)). **Use `track_species`**, the species from all of a track's photos, rather than each photo's own guess: the same moth can get different names in different photos (a new pose, blur, wings half open). A low `track_species_agreement` means the model was unsure about that insect: check it, or report it at genus or family. More: [Images](../images.md#results).

**Species scores are often too sure of themselves.** A score of 0.9 doesn't mean 9 in 10 such insects are that species. The model is most often wrong about species it saw few photos of while learning, species that look alike, worn or blurred moths, and insects that aren't moths at all. Have a sample checked by experts (step 7) before you report species, especially rare ones or ones seen only once.

**Trying another species list?** `cehbio apply-list images ... --species-list other.csv` changes it in seconds, without running again; `--action reweight` lets species missing from the list still be named when the model is very sure ([Images](../images.md#species-lists-remove-or-reweight)).

## 7. Have them checked by experts

Experts check a sample of the insects in [Mothbot](https://mothbot-classify.vercel.app), choosing names from a species list:

```bash
cehbio validate sample images --for site-lists ~/ceh-biomonitoring-results/images/farm1/trap-1 --project farm1-moths
cehbio validate prepare --project farm1-moths --species-list lists/trap-1_moths.csv
```

That chooses 3 insects per species (spread across the model's scores and across the season), plus some that aren't moths so the expert sees what was filtered out, and packs them for Mothbot, grouping similar crops so they're quicker to label. Mothbot only searches scientific names; if your expert knows the moths by their common names, add `--common-names names.csv` (columns `common_name` and `scientific_name`) and each of those species can be found either way. `--common-names auto` uses your organisation's list for the country if there is one, else GBIF's common names in the country's language, which are patchy ([Common names](../validation.md#common-names)). Without `--common-names`, the list has scientific names only. `collect` turns the common names back into scientific names. The packages are in `ceh-biomonitoring-results/labelling/images/farm1-moths/2_for_experts/`. Send them to the experts. When they come back, put them in `3_answers/returned/` and:

```bash
cehbio validate collect --project farm1-moths
```

The answers are in `3_answers/`, next to what the model said. To label every insect instead of a sample, use `--for all`. More: [Manual validation](../validation.md).

## 8. Make a report

```bash
cehbio report images --project farm1 --sites sites.csv
```

![The top of a deployment's report: a warning that the names are suggestions, the summary, and when the device was working](../images/report-example.png)

*The top of a report (here a light trap's; bird and bat reports have the same sections).*

One page per deployment and one for the project, in `ceh-biomonitoring-results/images/farm1/report/`: the nights the trap was working, insects per hour with each night's weather and the moon, the insect groups, the most recorded species (as tracks), and how it was done. Add `--format html docx pdf` for Word and PDF too. **The moth species models are non-commercial only** (CC BY-NC 4.0): for commercial work, add `--use commercial` and see the [licences](../../README.md#models-licences-and-acknowledgements). The tables behind it (`cehbio report-data images ...`) open in Excel, and work with [EntoInsights](https://github.com/AMI-system/EntoInsights) in R. More: [Reporting](../reporting.md).

After new results, add `--refresh` to remake it.

## 9. Make a video (optional)

```bash
cehbio video --project farm1 --deployment trap-1                                 # the busiest night
cehbio video --project farm1 --deployment trap-1 --night 2026-05-11 --individuals 5
```

Every photo of the night in order, insects boxed and named, tracks with trails; `--individuals` also follows a few insects close up. More: [Videos and soundscapes](../videos.md). Check a video before you share it: it uses the models' suggestions.

## If something goes wrong

| | |
|---|---|
| `cehbio` isn't recognised | open a **new** terminal window after installing |
| very slow | it's running on the CPU: fine for a few nights; for a season use a GPU or a cluster |
| nights are split or merged wrongly | the clock: run `cehbio clock-check` and set `clock` in your sites file |
| the same spot detected in every photo | make a mask (step 5) |
| `WARNING: the ring light wasn't found` | usually only a few photos a night: cover the ring with a mask (step 5), or give its position ([Ring lights](../images.md#ring-lights-found-for-you-every-night)) |
| it says `FAILED: every file failed` | the `error` column of `trap-1_files.csv` says why: fix that, then run again with `--redo` (finished parts would otherwise be kept) |
| `NOTE: no C++ compiler` | nothing to do: it runs without one, a little slower |
| a photo marked `photo_repaired` | its file ended early (an SD-card error): the missing part is grey, so check insects near it |
| a run stopped | run the same command again: finished parts are kept |
| anything else | `cehbio check`, then the [Help](../../README.md#help) section |
