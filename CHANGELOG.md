# Changes

## Unreleased

**Mothbot common names are now optional**
- Common names in Mothbot species lists are off unless you ask: `--common-names auto` (your organisation's list for the country, else GBIF's), `--common-names gbif`, or your own CSV. The `validation.common_names` setting takes the same values.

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
- On a cluster, bats (BatDetect2) and birds with Perch now go to the GPUs (on JASMIN, ORCHID), like images. Before, they ran on CPUs, one per job on JASMIN. Perch uses Google's GPU version of Perch v2 when it has a GPU and the CPU version otherwise (the same model; which one ran is recorded). BirdNET can't use a GPU (it runs on TensorFlow Lite), so its jobs get 8 CPUs on JASMIN through the `high` queue instead of 1. `--cpu` and `--gpu` still override it. A new `gpu` install option gets TensorFlow's GPU build on Linux; the installer adds it on JASMIN.

**Moth species: one species per track**
- Each photo is identified on its own, so one moth photographed several times could get several names. Tracks now get one species from all their photos (`track_species`: each species' scores added up over the photos, so one odd photo is outvoted), with how sure (`track_species_score`), how many photos agree (`track_species_agreement`) and how many different names the photos had (`track_species_names`). It is in the tracks file and on every crop in the analysis-ready file; the per-photo guesses are unchanged.

**Species lists**
- GBIF country lists use only records marked present, with no location problems GBIF flagged, and not fossils; `--species-since YEAR` builds them from recent records only. Each package says how many species have fewer than 5 records, and that a GBIF list is a starting point, not a checklist: use a national or regional checklist where one exists (`--species-list`). Guides updated.
- `cehbio species-list`: the species GBIF has records of in a country, or within a distance of a site, for birds, bats, moths or any GBIF group, with each species' record count and the ones with fewer than 5 records marked to check. Only records marked present, with no location problems GBIF flagged, and not fossils; `--since` keeps recent records only. It says plainly that a GBIF list is a starting point, not a checklist. Guide: docs/species-lists.md
- Country names: common names such as UK, United Kingdom, USA and Vietnam now match GBIF's country list.

**Models**
- The moth species models (weights and label files) are now published in this repository's `models-2026.11` release, copied unchanged from the AMBER project and checked against the same checksums, so moth species identification and `cehbio models` work anywhere, not only on JASMIN. Before, they pointed at a release that had never been published.

**Uploading**
- A saved upload login the service refuses (such as the old shared login) now says where it was saved (the credentials file, or the environment variables) and lets you type your own instead, rather than ending with an error trace. The same in `cehbio uploaded`, `cehbio deployments` and the R package.
- `cehbio uploaded` (R: `cehbio_uploaded_files()`, `cehbio_download_files()`): list and download the files already stored for your own deployments, through the upload service with your upload login, so no object-store key is needed.

**Updating**
- `cehbio update` also installs the dependencies an organisation's plug-in needs (not only the plug-in itself).
- Plug-in commands can replace a built-in command of the same name.

**Fixes found testing on JASMIN**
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
- Nothing to install first: `install.sh` (Mac, Linux, JASMIN), `install-windows.bat` (double-click) and `cehbio_install()` in R get uv, which gets Python 3.11, and put everything in one folder (`CEHBIO_HOME`). The `cehbio` command works in any new terminal, with no `conda activate`. Reports are always included. `./install.sh --conda` keeps the old way.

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
