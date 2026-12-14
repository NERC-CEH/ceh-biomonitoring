# Changes

## 0.5.10 (14 December 2026)

**Run on what you've uploaded**
- **`cehbio run <pipeline> --deployment dep000123 --from-ukceh`** (R: `cehbio_run(..., from_ukceh = TRUE)`) runs a pipeline on files already uploaded to UKCEH, with your own upload login: no object-store key, and only your own deployments. Each part fetches just its own batch of files (links for the whole batch in one request), runs, and deletes its copies, so there's no need to download the whole deployment first. The store is only read. Results go under `--project` (default: the deployment's country). On a cluster the login must be saved (credentials file or `CEHBIO_UPLOAD_USER` / `CEHBIO_UPLOAD_PASSWORD`). Older upload services give one link per file instead.

## 0.5.9 (14 December 2026)

**Uploads: asking for your first deployment**
- `cehbio deployments request` (and `cehbio_request_deployment()` in R) now gets the list of countries from the upload service. Before, it only offered the countries of your own deployments, so with a new login (no deployments yet) the country list was empty and no choice worked. Older upload services fall back to the old list.

## 0.5.8 (11 December 2026)

**Insect sizes (biomass)**
- The AMI trap and LepiSense now come with a typical photo scale (10.5 and 9.6 pixels per mm), so `--set save_outlines=true` alone gives sizes in mm and mm². They're approximate (the scale varies across the sheet); give your own with `--set pixels_per_mm=...`. A rerun isn't stopped over the scale when outlines are off.

**Reports on big runs**
- **The EntoInsights copy is now only made when asked for** (`cehbio report-data ... --entoinsights`, or `entoinsights = TRUE` in R). It's a CSV of every row, so on big runs it was the largest file in the report folder; the main tables stay Parquet (with small CSV copies).
- `cehbio report-data` (and the reports built on it) no longer reads every column of every insect: it reads only the place columns it needs, and writes the EntoInsights copy in batches. On a run of about 3 million insects it ran out of memory before.

## 0.5.7 (10 December 2026)

**Big moth runs: joining the parts uses much less memory**
- Careful tracking keeps one compact copy of the insects' fingerprints instead of several (in a test, 2.2 GB became 0.4 GB for 120,000 insects), and the kept guesses (50 per insect) are joined part by part instead of all at once (1.3 GB became 0.4 GB). Results are the same.

**Running on a cluster**
- **The job that joins the parts can have more memory** (`slurm: {combine_mem: 64G}` in a machine profile or your settings file). Joining a big run (about 3 million insects, careful tracking) ran out of memory with the parts' 24G, and the results folder kept the files from the run before.
- **`cehbio status` no longer says "finished" when the joining job failed.** Results joined before a part was redone don't count, and if the joining job stopped (for example out of memory) it says so and how to run it again with more memory.

**Updating**
- **`cehbio update` and `cehbio check` work again after an add-on moves its code.** An add-on installed before the move still pointed at the old place, so both stopped with `ModuleNotFoundError`. A pipeline that can't load is now listed as not installed, with what to do, and `cehbio update` reinstalls add-ons before anything else, which fixes it.

## 0.5.6 (10 December 2026)

**Running again**
- **A rerun with different settings now stops instead of mixing them.** Finished parts are kept when you run again, so leaving out a setting (for example `--set species_approach=hierarchical`) used to make the unfinished parts, and the combined results, with the defaults: some parts made one way, the rest another, and the combine step (tracking) using the new settings. Now `cehbio run` lists what changed and says how to carry on: the same settings as before, or `--redo` to start again. Batch size and device don't count.

**Labelling packages (Mothbot)**
- `cehbio validate prepare --species-list <csv> --species-list-only`: the package's list is your list alone. Without it, the species the models named are added too, which helps where the models know the place but offers experts species from elsewhere where they don't.
- Your own species list can have a single column (`species`). Before, the toolkit could mistake the space in a species name for the separator and say the list had no `species` column.

**Labelling platforms from add-ons**
- Add-on packages can now add their own labelling platforms to `cehbio validate prepare --platform` (entry point group `ceh_biomonitoring.validation_platforms`). If a platform can read its experts' answer files back, `cehbio validate collect` uses it for them.

## 0.5.5 (9 December 2026)

**Labelling packages (Mothbot)**
- `cehbio validate prepare --species-list` now reads lists saved by Excel as CSV (UTF-8 with a byte-order mark). Before, it said the list had no `species` column.
- With `--species-list`, the package's list is your list (plus the species the models named, so their suggestions can be shown), as the docs say. Before, GBIF's country list was added too.

## 0.5.4 (9 December 2026)

**Uploads**
- **Audible and ultrasound recordings are now kept apart.** Before, an upload took every `.wav` file in the folder, so a card with both `audio` and `ultrasonic` folders sent all of them as whichever type was chosen. Now the tool reads each recording's sample rate and leaves out the other kind (up to 96 kHz counts as audible, higher as ultrasound), saying how many and why. Recordings whose sample rate can't be read are kept. `--any-sample-rate` (R: `any_sample_rate = TRUE`) uploads them all, as before.

## 0.5.3 (8 December 2026)

**Run on some dates or files only**
- `cehbio run ... --from 2027-06-01 --to 2027-06-30` runs on only those dates, read from the file names. It takes a day, a month (`2027-06`) or a year (`2027`). Photos and bats go by night (before noon counts as the night before); birds go by day. `--only TEXT` keeps files whose path contains TEXT, or whose name matches a pattern with `*`. In R: `cehbio_run(..., from = "2027-06-01", to = "2027-06-30", only = ...)`.
- The run says how many files it kept and why the rest were left out. If none match, it says which dates the files cover.

**Running a deployment again**
- **A full run after a `--max-files` test now runs on every file.** Before, running "the same command without `--max-files`" carried on with the test's short list, so only the test's files were run. The test is now put aside in `working/test_run_<date>/`. (This only works for tests made with 0.5.3 or later: if an older test run was followed by a full run of the same deployment, check `<deployment>_files.csv` has every file. If not, run again with a new `--project`.)
- Running again checks for files added since the deployment was listed (e.g. a trap that keeps running). It says how many there are, and how to run on them with a new `--project` and `--from`. `--no-new-check` skips the check.
- A run whose files were listed with other dates, names or `--max-files` says so, and keeps its first list.

**Version check**
- `cehbio check` now always looks online for a newer version. Before, it reused the once-a-day note, so a release later the same day wasn't shown (it said 0.5.1 was the newest after 0.5.2 was out). When it can't look, it says so, and when it last knew, instead of "(the newest)".

## 0.5.2 (7 December 2026)

**Uploads from R: fixes for big cards**
- R uploads of more than about 128 files at a time stopped with "all 128 connections are in use" (0.5.1): every file in a batch was opened at once. Now only `parallel` files are sent at a time, each opened only when its turn comes. Tested with 1,200 files to the UKCEH store.
- Files up to 256 MB are read just before they're sent, so a dropped connection is resent by itself instead of failing the file.
- A failed file could stop the whole R upload with "no applicable method for 'conditionMessage'" (also in 0.5.0 and earlier). It is now retried as it should be.

## 0.5.1 (7 December 2026)

**Uploads: much faster for cards with many files**
- What's already on the UKCEH store is checked once for the whole deployment (1,000 names per request) before uploading, not with one question per file. Files there with the same name and size are skipped, and noted in the upload log, so they're skipped from then on.
- Upload links come in batches of up to 500 files (or 5 GB), not one request per file, and the next batch is ready before the last one finishes. A card with 100,000 files now needs a few hundred requests to the upload service instead of about 200,000. In a test against a stand-in service as slow as the real one, 300 small files took 7 seconds instead of 3.5 minutes.
- R: uploads keep `parallel` files going all the time, instead of sending 5 and waiting for the slowest before the next 5.
- Default `--parallel` (R: `parallel`) is now 8. On a patchy connection, 2 is still steadier.
- Progress every 30 seconds: files and GB done, speed and about how long is left, e.g. `1,234 of 100,000 files, 2.4 of 400.0 GB (86 MB/s, about 1 h 18 min left): 1,230 uploaded`.
- R now says why files failed (e.g. "the connection dropped or was too slow"), as Python already did.
- Works with older upload services too (one link per file, as before).

## 0.5.0 (5 December 2026)

**Moths: a second, more accurate way to name the species (MAMBO v3)**
- `--set species_approach=hierarchical` names moths with **MAMBO v3**, one model for about 12,600 moth and butterfly species worldwide (Aarhus University, CC BY-NC-SA 4.0: non-commercial). The region's own model stays the default.
- Your species list reweights its scores (1, 0.5, 0.01), genus and family scores are summed from the species, and each insect and track gets a name only as far as it can be trusted: `report_name` / `track_report_name` is the species at a score of 0.8 or more (`report_score`), otherwise the genus, then the family, otherwise "moth". The usual species columns are still there.
- In UK tests on about 3,000 expert-checked moth photos, its top guess was right about 80% of the time with a species list (about 30% for the UK model), and about 90% with "extra views": each crop looked at several times, slightly turned (`species_extra_views`, on by default; `off` is about 3 times faster).
- **Country packs** (`cehbio pack build`, `cehbio pack info`, `--set country_pack=...`): expert-checked photos from a country's traps, used as a reference bank. They name species the model doesn't know (morphospecies too), flag crops unlike anything checked (`possible_new_species`) and hold each species back to the level the expert checks support, with a reason.
- Every report says why: `report_why` / `track_report_why` give the reason in plain words, e.g. "The country pack names *X* no further than family: in the experts' photos it was named right only 51% of the time (often as *Y*)".
- **Look-alike groups** (optional, `--set look_alikes=yes`): species a country pack's expert photos show get mixed up with each other, but rarely with anything else, are named as a group ("*A* / *B*", `report_level` = `group`) rather than dropped to the family. A group is made only when it passes the same two checks as a species. `cehbio pack info` lists them.
- `cehbio pack build --cache file.npz` keeps the model's results, so a pack can be made again from the same labels in minutes, not hours.
- `cehbio benchmark images labels.csv --out ...` tests the species step on crops experts have named: the top guess without and with your species list, and (hierarchical) how far each name went and how often it was right.
- `cehbio update` downloads MAMBO v3, and `cehbio models` lists it. It runs on a GPU when there is one. Reports cite it when it was used.
- Guide: [Two ways to name the species](docs/images.md#two-ways-to-name-the-species).

**Moths: careful tracking (an option) and a way to check tracking by eye**
- `--set tracking=careful` follows each insect more carefully: each photo's insects are matched one to one with the insects seen recently (two never join one track), an insect missed in up to 2 photos keeps its track (fewer counted twice), insects that aren't moths are tracked too, and `tracking_why` says why each insect joined a track or started a new one. A moth that flies off and lands again is never joined to its old track, as moths can look identical: it is flagged `possible_same_as` instead. Simple tracking stays the default, as before. Works with every species model.
- `cehbio tracks redo` tracks a finished run again (either way) in seconds, without the models.
- `cehbio tracks review` makes clips of where the two ways disagree, shown blind as A and B, with a sheet to fill in; `cehbio tracks score` says how often each was right.
- Guide: [Tracking: two ways](docs/images.md#tracking-two-ways).

**Calibration: each project's own cut-off, from its expert checks**
- `cehbio validate calibrate` sets the score at which a chosen share of names is right (default 80%), from the answers `cehbio validate collect` reads back. It tests that cut-off fairly, set without one site at a time and tried on that site, and reports the share right and the share of real detections kept. Notes warn when there are too few answers (about 50 is the minimum) or the held-out sites miss the target. Works for Perch, BirdNET and bats. With `--project` it reads `1_sample/` and `3_answers/` and writes to `4_calibration/`.
- `--model` (Perch, with saved scores) also fits an add-on model that gives each detection a chance of being right, from Perch's scores, its embedding and how close the sound is to calls the expert confirmed or rejected. It needs about 150 to 250 answers to beat the cut-off, and is trained per project.
- `--describe key=value ...` records what the calibration came from (recorder, habitat, region, season), so it can be reused for similar sites.
- `cehbio validate apply-calibration <results> --calibration <folder>` adds `above_cutoff` (and `p_right`) to every detection, in `<deployment>_detections_calibrated.parquet`.
- New guide: [Calibration](docs/calibration.md).

**The toolkit now runs on Python 3.14 (was 3.11)**
- The installers (`install.sh`, `install-windows.bat`, `cehbio_install()` in R) now set up Python 3.14. If your toolkit was installed on an older Python, run the installer again once: it rebuilds the toolkit on the new Python with the pipelines you already have, keeps your models and results, and removes the old version once the new one works. `cehbio update` tells you when this is needed.
- Every pipeline (BirdNET, Perch, BatDetect2, flat-bug and the moth models) was checked on 3.14. Python 3.12 is the oldest that still works, for people who install the package themselves.
- Downloads now trust the computer's own certificates (Windows' on laptops), so first-time model downloads work on organisation networks that check web traffic. `CEHBIO_NO_TRUSTSTORE=1` switches this off.
- Bats on Windows: BatDetect2 is now run through the toolkit's own Python. Before, it wasn't found unless its folder was on the PATH, and managed laptops can block its .exe.
- Images on clusters without screen libraries (e.g. CPU-only nodes): the installer and `cehbio update` now make sure the headless OpenCV is the one used. Before, flat-bug's desktop OpenCV could stop the run with "libxcb.so.1: cannot open shared object file".
- Cluster GPU jobs can skip nodes whose GPU isn't working: `slurm: gpu: exclude: node1,node2` in your settings.
- BirdNET-Analyzer is kept below 3.0 for now. Version 3.0 brings a new BirdNET model and a new results layout, and the birds pipeline hasn't been updated for it yet.

**Mothbot common names are now optional**
- Common names in Mothbot species lists are off unless you ask: `--common-names auto` (your organisation's list for the country, else GBIF's), `--common-names gbif`, or your own CSV. The `validation.common_names` setting takes the same values.

**Clusters: general settings only**
- The toolkit no longer has settings for particular clusters built in: any Slurm cluster is set up in your settings file (CPU queue, GPU queue, nodes to avoid with `slurm.gpu.exclude`), or by an organisation's plug-in. See [Running](docs/running.md).
- The installer and `cehbio update` use /var/tmp when /tmp has little space (under 4 GB), on any machine. Add `gpu` yourself for Perch on GPUs: `./install.sh birds gpu`.

## 0.4.0 (4 December 2026)

**Tells you when there's a newer version**
- `cehbio check` shows your version and whether it's the newest. `cehbio run`, `cehbio status` and `cehbio pipelines` print one line when a newer version is out, and `library(cehbio)` does the same in R. It looks on GitHub at most once a day (3 seconds at most), and says nothing when offline or in cluster jobs. `CEHBIO_NO_UPDATE_CHECK=1` (or in R `options(cehbio.update_check = FALSE)`) turns it off.
- In R, `cehbio_update()` updates the toolkit and the R package in one go.
- To hear about each new version by email, click **Watch** on the GitHub page and tick **Releases** (see the README).

**Birds: species not on the species list are flagged, not removed**
- With a species list, BirdNET and Perch now keep detections of species that aren't on it, with `in_species_list` = False (as the bats pipeline already did). Before, they were removed, so a real rare visitor could never show up. `--set species_list_action=remove` gives the old behaviour.
- They're never counted: reports leave them out, and `cehbio validate sample --for site-lists` doesn't pick them unless a `--species-table` names them. In expert checks most were model mistakes, so check them before using them.
- Perch with no cut-off reports each window's top listed species as before, plus the top species overall when that one isn't on the list.
- `species_list_action=reweight` stays for moth photos only: bird and bat scores don't add up to 1, so they can't be reweighted like that. Asking for it with sound says so.
- `--species-table` files with an `expert_check` column now include those species too, not only the `listed` ones.

**Mothbot: label by common name**
- Mothbot only searches species lists by scientific name. `cehbio validate prepare --common-names names.csv` (columns `common_name` and `scientific_name`) adds a second entry for each of those species, e.g. "Large Yellow Underwing (Noctua pronuba)", so the expert can type either. A scientific name that isn't on the list, such as an aggregate ("Mesapamea secalis agg."), is added. An organisation's plug-in can supply a list for a country (`common_names_<taxon>_<ISO2>.csv`), used by default; `--common-names none` turns it off. A common name given for two species is refused, since the label couldn't be turned back into one.
- `cehbio validate collect` turns labels picked from those entries back into the scientific name (`expert_label`), keeping the common name in `expert_common_name`.
- `collect` now also reads answers saved by newer versions of Mothbot (Mothbox Next version 4: `patchID`, `identifierID`, `identifiedAt`). Before, it found none of them.

**Moths: gentler species lists, and changing them after a run**
- `--set species_list_action=reweight`: instead of only allowing species on the list, every species can still be guessed, with the model's scores weighted by the list (`species_list_weights`, default 1 for expected that month, 0.5 for on the list, 0.1 for not on it) and rescaled. A migrant or under-recorded species missing from the list can still be named when the model is very sure. The default is still `remove`.
- Each run keeps the model's own top 50 guesses per insect (`keep_guesses`) in `working/`, and `cehbio apply-list images ... --species-list <file|none>` applies another list in seconds, without running the models again.
- `--set species_sure_score=<score>` (one you chose from expert checks) adds `species_sure` and `track_species_sure`, so names you can trust are easy to pick out. Off unless you set it.
- Reports: with a sure score, `individuals` gets `sure`, `species` gets `individuals_sure`, each deployment's summary says how many moths were named that surely, the methods note explains it, and the species table has a `sure` column (Python and R the same). Nothing changes without one.
- In R: `cehbio_apply_list(project, deployment, species_list, action = "reweight")`; `cehbio_run(..., redo = TRUE)`.
- The READ ME in each moth results folder now lists the moth files (analysis-ready, tracks, the kept guesses) and the new columns.
- With `remove`, a list with fewer species than `top_n` now leaves the extra guesses empty instead of filling them with species not on the list.

**Mothbot: common names for every country**
- Without your own list, the expert can type GBIF's common names in the country's main language (`--common-names-language` to choose another). They're patchy, and the docs say so. Your organisation's list for a country is used instead when its plug-in has one, now also when you give your own species list.

**Moths: fixes from cluster runs**
- On computers with no C++ compiler (many cluster nodes and laptops), every photo failed, because the insect detector asks PyTorch to compile some of its steps. It now notices, says so in a NOTE, and runs without compiling: the same results, a little slower.
- A run where every file failed said "Finished". It now says `FAILED`, in `cehbio run` and `cehbio status`, and points to the `error` column of `<deployment>_files.csv`.
- `cehbio run ... --redo` runs every part again, even ones already finished (e.g. after fixing whatever made every file fail).
- If the ring light isn't found on any night (usually only a few photos a night), the run gives a WARNING and says how to cover it with a mask or give its position, instead of quietly keeping boxes on it. A night with no ring found no longer stops the results being joined.

**What scores mean**
- The bird guides also say the models miss many birds (quiet, distant or overlapping calls), so "not detected" isn't "not there", that most wrong names are other birds rather than noise, and that event counts compare one species across sites or months, not species with each other.
- The bird and moth walkthroughs now say plainly that a score is not a chance of being right: BirdNET's `confidence` and moth species scores are often too sure, Perch's `logit` has no fixed scale, and a good cut-off for one species may not suit another. Listen to, or have experts check, a sample before trusting a cut-off, and check species seen only once or twice first.

**Uploading on slow connections**
- The upload guide (and the partner pack's guide) says what the progress line means, that failed files are tried again by themselves, and when to use `--parallel 2`.
- Files that fail (usually a dropped connection) are tried again by themselves at the end of the run, one at a time, before you're asked to run it again. The progress line says plainly how it's going ("100 of 6471 files: 92 uploaded, 8 to try again"), and if any still fail it says why and suggests `--parallel 2` for a patchy connection. The same in R.

**Clearer `cehbio check`**
- Folders and files that don't exist yet say so, and why that's fine: the results and temporary folders appear the first time you run something, and the credentials file is only needed for an upload login or object-store key.

**Citing**
- The toolkit has a DOI, [10.5281/zenodo.24730202](https://doi.org/10.5281/zenodo.24730202) (all versions, on Zenodo): it's in CITATION.cff, the README and every report's citation.

## 0.3.2 (1 December 2026)

**Easier for newcomers**
- The Windows installer shows a numbered menu (1 birds, 2 bats, 3 moths, 4 expert checks, 5 videos, 6 everything); both installers also take everyday names such as `moths`. The README starts with "Which are you?", pointing each kind of user to the one page they need. The walkthroughs show what `cehbio check` should say and a picture of a report. A species list with fewer than 30 species says how to get a fuller one. `cehbio` on its own says where to start. A pipeline that isn't installed says how to add it on this computer (Windows, Mac/Linux or R) instead of ending with an error trace. `moths`, `insects` and `photos` mean the images pipeline. `cehbio check` no longer reports a PROBLEM about the object store to people who don't use one, and says how to add a pipeline.

**Plain reports**
- The summary reports, charts and videos now use a plain style: dark grey on white, the computer's own font, and a colour-blind-safe palette (Okabe and Ito), with no organisation's branding. An organisation's package can give its own style (`options(cehbio.report_style = ...)` in R).

**Reports cite the toolkit**
- The reports' "Please cite" list starts with the toolkit itself (as in CITATION.cff, with the version that made the report), then the models.

**Birds and bats on GPUs**
- On a cluster, bats (BatDetect2) and birds with Perch now go to the GPUs, like images. Before, they ran on CPUs, one per job. Perch uses Google's GPU version of Perch v2 when it has a GPU and the CPU version otherwise (the same model; which one ran is recorded). BirdNET can't use a GPU (it runs on TensorFlow Lite), so its jobs get several CPUs (8) instead of 1. `--cpu` and `--gpu` still override it. A new `gpu` install option gets TensorFlow's GPU build on Linux.

**Moth species: one species per track**
- Each photo is identified on its own, so one moth photographed several times could get several names. Tracks now get one species from all their photos (`track_species`: each species' scores added up over the photos, so one odd photo is outvoted), with how sure (`track_species_score`), how many photos agree (`track_species_agreement`) and how many different names the photos had (`track_species_names`). It is in the tracks file and on every crop in the analysis-ready file; the per-photo guesses are unchanged.

**Species lists**
- GBIF country lists use only records marked present, with no location problems GBIF flagged, and not fossils; `--species-since YEAR` builds them from recent records only. Each package says how many species have fewer than 5 records, and that a GBIF list is a starting point, not a checklist: use a national or regional checklist where one exists (`--species-list`). Guides updated.
- `cehbio species-list`: the species GBIF has records of in a country, or within a distance of a site, for birds, bats, moths or any GBIF group, with each species' record count and the ones with fewer than 5 records marked to check. Only records marked present, with no location problems GBIF flagged, and not fossils; `--since` keeps recent records only. It says plainly that a GBIF list is a starting point, not a checklist. Guide: docs/species-lists.md
- Country names: common names such as UK, United Kingdom, USA and Vietnam now match GBIF's country list.

**Models**
- The moth species models (weights and label files) are now published in this repository's `models-2026.11` release, copied unchanged from the AMBER project and checked against the same checksums, so moth species identification and `cehbio models` work anywhere, not only on UKCEH's own computers. Before, they pointed at a release that had never been published.

**Uploading**
- A saved upload login the service refuses (such as the old shared login) now says where it was saved (the credentials file, or the environment variables) and lets you type your own instead, rather than ending with an error trace. The same in `cehbio uploaded`, `cehbio deployments` and the R package.
- `cehbio uploaded` (R: `cehbio_uploaded_files()`, `cehbio_download_files()`): list and download the files already stored for your own deployments, through the upload service with your upload login, so no object-store key is needed.

**Updating**
- `cehbio update` also installs the dependencies an organisation's plug-in needs (not only the plug-in itself).
- Plug-in commands can replace a built-in command of the same name.

**Fixes found testing on a cluster**
- `install.sh` is executable again, so `./install.sh` works on Linux and Mac (it had lost the flag).
- R: `cehbio_python()` gave the base Python instead of the toolkit's environment on Linux and Mac (it followed the environment's link), so R functions that run the Python toolkit failed there.

## 0.3.1 (26 November 2026)

**Models**
- Licences stated for every model: the insect-order model is GPL-3.0; the moth/non-moth model's weights have no stated licence (ask the authors before commercial use). The README sums up which models can be used commercially.
- The earlier insect-order model (`insect-order-v1`, 6 May 2024) is no longer offered; `insect-order-v2` (Bjerge et al., 10 May 2024) is the only one.

**Videos and soundscapes**
- `cehbio video`: a light trap's night as a video, every insect boxed, moths named with their scores, tracks with trails; `--individuals` follows insects close up. `cehbio soundscape birds|bats`: each species' best moment with its sound and a moving spectrogram, detections marked (bats slowed ten times), and the day at a glance. Encoded with PyAV inside Python, because managed laptops block ffmpeg.exe. Install with the `videos` extra.

**Uploading from R**
- Each upload login sees and uploads to only its own deployments (UKCEH decides which, on its approvals app), and the service refuses other deployments, inactive ones and the wrong bucket. `cehbio upload` and `cehbio_upload()` say plainly when a login has no deployments yet or isn't allowed, instead of retrying.
- Credentials files that other people can read: on Linux and macOS, the login in such a file is not used (R now checks this too, like Python), but the rest of the file, such as `UPLOAD_URL`, still is. Before, Python ignored the whole file and fell back to the real service address.
- `cehbio_upload()`, `cehbio_deployments()` and `cehbio_request_deployment()` in the R package, with no Python: the same questions and the same upload log as `cehbio upload`, so an upload can be started in one and finished in the other. Tested against a stand-in upload service on every push.

**Commercial or not**
- Reports and report tables need to know whether the project is commercial (`--use`, R: `use =`): asked if not given, then remembered. Commercial projects get ERA5-Land weather (with the set-up offered if there's no key) and a warning for each model licensed for non-commercial use only.

**Weather for commercial work**
- `cehbio weather-setup` (R: `cehbio_weather_setup()`) walks you through the free Copernicus account, accepting the ERA5-Land licence and saving your key, checking each step. Clear messages for a missing key, a wrong key or a licence not yet accepted. `cdsapi` is no longer needed, and a weather key no longer needs object-store keys beside it.

**Reporting in R with no Python**
- The R package makes the report tables itself, by the same rules (`tests/test_r_matches_python.py` checks they're identical, on every push). Sorting ties now break the same way in both.

**Installing**
- Nothing to install first: `install.sh` (Mac, Linux, clusters), `install-windows.bat` (double-click) and `cehbio_install()` in R get uv, which gets Python 3.11, and put everything in one folder (`CEHBIO_HOME`). The `cehbio` command works in any new terminal, with no `conda activate`. Reports are always included. `./install.sh --conda` keeps the old way.

## 0.3.0 (19 November 2026)

**Folders and progress**
- Results go in `~/ceh-biomonitoring-results/<pipeline>/<project>/<deployment>/`, kept apart from the code. New `--project` option. The pipeline's own files are in `working/`. Each folder has a `READ ME.txt` and a `PROGRESS.txt`.
- `cehbio status`: every run, with a progress bar, time left, parts waiting or running on the cluster, and why any stopped. `--watch` keeps checking.
- On a cluster, the results are joined automatically when the last part finishes.
- `cehbio tidy` moves results made before this version into the new folders, after asking.
- Results are also written as CSV.

**Images**
- `ring_light: auto` (on with `--device lepisense`): the ring light is found in each night's photos, and only boxes on the ring, its LED board or its screws are removed. Writes a ring file and a preview sheet. `cehbio mask rings` checks photos first.
- Photos whose file ends early are read as far as they go (`photo_repaired`).

**Clocks and labelling**
- `cehbio clock-check`: what a trap's clock kept (UTC, local, out by hours), from dusk and dawn; also nights a unit stopped early.
- Audio labelling packages: spectrograms, bat clips slowed 10 times, and an `index.html` to work through.
- Labelling projects: `--project` gives each step its own folder (`1_sample`, `2_for_experts`, `3_answers`).
- Mothbot: site names, strict ISO dates, package check uses the settings' temporary folder.

**Reports**
- `cehbio report-data`: report-ready tables (deployments, nights with weather and moon, individuals, species), the reports' words, and a copy in EntoInsights' format.
- `cehbio report`: summary reports per deployment and project, in HTML, Word and PDF.
- The `cehbio` R package (`r/`): the whole toolkit from R, from installing to reports.

## 0.2.0 (16 November 2026)

First release of the unified toolkit: birds (BirdNET, Perch), bats (BatDetect2), images, uploads, examples, manual validation.
