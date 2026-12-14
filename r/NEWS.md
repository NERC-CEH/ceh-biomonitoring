# cehbio 0.5.10

- `cehbio_run(..., from_ukceh = TRUE)` runs a pipeline on files already uploaded to UKCEH, fetched a batch at a time with your own upload login (no object-store key; the store is only read).

# cehbio 0.5.9

- `cehbio_request_deployment()` gets the list of countries from the upload service, so a new login with no deployments yet can ask for its first one (before, the country list was empty).

# cehbio 0.5.8

- `cehbio_report_data()` makes the EntoInsights copy only when asked: `entoinsights = TRUE`.

# cehbio 0.5.7

- No R changes: the version follows the Python toolkit (the joining step of big moth runs uses much less memory and can be given more; `cehbio update` copes with add-ons that moved code).

# cehbio 0.5.6

- No R changes: the version follows the Python toolkit (a rerun with different settings now stops instead of mixing them; Mothbot `--species-list-only`).

# cehbio 0.5.5

- No R changes: the version follows the Python toolkit (fixes to Mothbot packages' species lists).

# cehbio 0.5.4

- `cehbio_upload()` keeps audible and ultrasound recordings apart by sample rate (up to 96 kHz = audible), so a card
  with both can be given whole. `any_sample_rate = TRUE` uploads every `.wav`, as before.

# cehbio 0.5.3

- `cehbio_run(..., from = , to = , only = )`: run on some dates or file names only.
- A full run after a `max_files` test now runs on every file (the test is put aside); running again says if files
  have been added since.

# cehbio 0.5.2

- `cehbio_upload()`: fixes "all 128 connections are in use" on cards with many files (0.5.1), and a failed file no
  longer stops the whole upload. Files up to 256 MB are resent by themselves if a connection drops.

# cehbio 0.5.1

- `cehbio_upload()` is much faster for cards with many files: it checks what's already stored once for the whole
  deployment, gets upload links 500 files at a time, and keeps `parallel` files (now 8) going all the time. It says
  how it's going every 30 seconds (GB done, speed, time left), and why any files failed.

# cehbio 0.5.0

- `cehbio_install()` sets up Python 3.14 (was 3.11). A toolkit installed on an older Python is rebuilt once,
  with the same pipelines; models and results are kept.
- Everything else in 0.5.0 (MAMBO v3 for moths, careful tracking, calibration): see CHANGELOG.md in the repository.

# cehbio 0.4.0

- `cehbio_update()`: updates the toolkit and this package. `library(cehbio)` says when a newer version is out
  (at most once a day; `options(cehbio.update_check = FALSE)` turns it off).
- `cehbio_apply_list()`: change the species list of a finished moth run (or go back to none) in seconds, without
  running the models again. `action = "reweight"` lets species missing from the list still be named when the
  model is very sure.
- Report tables and reports count "sure" moth names when the run had a sure score (the same as Python).
- `cehbio_run(..., redo = TRUE)` runs every part again, e.g. after every file failed.
- Everything else in 0.4.0, and releases 0.3.1 and 0.3.2: see CHANGELOG.md in the repository.

# cehbio 0.3.0

- `cehbio_video()` and `cehbio_soundscape()`: the night's photos as a video (boxes, names, tracks), and soundscapes
  of recordings (sound, moving spectrogram, detections; bats slowed ten times), with no Python.
- Upload to UKCEH from R with no Python: `cehbio_upload()`, `cehbio_deployments()`, `cehbio_request_deployment()`.
- `use = "commercial"` or `"noncommercial"` in `cehbio_report_data()` and `cehbio_report()`: asked if not
  given, then remembered for the project. Decides the weather and licence warnings.
- `cehbio_weather_setup()`: walks you through setting up ERA5-Land weather for commercial reports (a free
  Copernicus account, the licence, your key), checks each step, and saves the key privately.
- The report tables are made in R (`cehbio_report_data()`), with no Python: the same tables, numbers and
  words as Python's `cehbio report-data`, checked by a test. `engine = "python"` uses Python instead.
  Reports from R need no Python at all; `cehbio_install("reports")` installs no Python.
- Reads .parquet with nanoparquet (small, no other dependencies) instead of arrow.
- `cehbio_install()` needs nothing installed first: it gets uv, which gets Python 3.11, and installs the
  toolkit into its own folder (`cehbio_home()`); it also gets Quarto and the R packages reports use, and
  makes the `cehbio` terminal command. No Miniforge, conda or admin rights. Old conda installs still work.
- `cehbio_uv()`, `cehbio_quarto()`, `cehbio_home()`.

# cehbio 0.2.0

- Reports in Word and PDF as well as HTML (`formats =`), with a Word template (`reference_doc =`).
- Matches ceh-biomonitoring 0.3.0.

# cehbio 0.1.0

- First version: `cehbio_install()`, `cehbio_run()`, `cehbio_status()`, `read_results()`, `read_report_data()`, the report charts, and `cehbio_report()`.
