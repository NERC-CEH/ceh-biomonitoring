# Running the toolkit from R. Every function here calls the same `cehbio` commands as the Python route,
# so results, folders and reports are identical whichever language you use.

#' The Python that runs the toolkit
#'
#' Looks, in order, at `options(cehbio.python = ...)`, the `CEHBIO_PYTHON` environment variable, the
#' toolkit's own environment (made by `cehbio_install()`), and a `ceh-biomonitoring` conda environment.
#' @return the path to python, or NULL if the toolkit isn't installed yet
#' @export
cehbio_python <- function() {
  given <- c(getOption("cehbio.python", ""), Sys.getenv("CEHBIO_PYTHON"))
  given <- given[nzchar(given)]
  if (length(given) && file.exists(given[1])) return(.exe_path(given[1]))
  own <- file.path(cehbio_home(), "env", if (.Platform$OS.type == "windows") "Scripts/python.exe" else "bin/python")
  if (file.exists(own)) return(.exe_path(own))
  home <- path.expand("~")
  if (.Platform$OS.type == "windows") home <- Sys.getenv("USERPROFILE", home)
  bases <- c(file.path(home, c("miniforge3", "miniconda3", "anaconda3", "mambaforge")),
             file.path(Sys.getenv("LOCALAPPDATA"), c("miniforge3", "miniconda3")),
             "C:/ProgramData/miniforge3", "/opt/conda")
  exe <- if (.Platform$OS.type == "windows") "python.exe" else file.path("bin", "python")
  cand <- file.path(bases, "envs", "ceh-biomonitoring", exe)
  hit <- cand[file.exists(cand)]
  if (length(hit)) .exe_path(hit[1]) else NULL
}

# A full path to an environment's python WITHOUT following the link: on Linux and macOS an environment's
# bin/python is a link to the base interpreter, which doesn't have the environment's packages.
.exe_path <- function(p) file.path(normalizePath(dirname(p), winslash = "/"), basename(p))

.conda <- function() {
  home <- if (.Platform$OS.type == "windows") Sys.getenv("USERPROFILE") else path.expand("~")
  exe <- if (.Platform$OS.type == "windows") c("condabin/conda.bat", "Scripts/conda.exe") else "bin/conda"
  cand <- c(Sys.which("conda"), Sys.which("mamba"),
            as.vector(outer(file.path(home, c("miniforge3", "miniconda3", "mambaforge")), exe, file.path)),
            file.path(Sys.getenv("LOCALAPPDATA"), "miniforge3", exe))
  cand <- cand[nzchar(cand) & file.exists(cand)]
  if (length(cand)) cand[1] else NULL
}

#' Run any cehbio command
#'
#' `cehbio("status")` is the same as typing `cehbio status` in a terminal. Output is shown as it runs.
#' @param ... the command and its options, e.g. `cehbio("run", "bats", "--folder", "E:/card")`
#' @param echo show the output as it runs (default TRUE)
#' @return invisibly, the exit status (0 = it worked)
#' @export
cehbio <- function(..., echo = TRUE) {
  py <- cehbio_python()
  if (is.null(py)) stop("The toolkit isn't installed yet. Run cehbio_install() first, e.g. cehbio_install(\"bats\").", call. = FALSE)
  args <- c("-m", "ceh_biomonitoring", unlist(list(...)))
  args <- vapply(args, shQuote, "", type = if (.Platform$OS.type == "windows") "cmd" else "sh")
  res <- getOption("cehbio.results", "")
  if (nzchar(res)) {                                   # the same results folder for the Python side
    old <- Sys.getenv("CEHBIO_RESULTS", NA)
    Sys.setenv(CEHBIO_RESULTS = normalizePath(res, winslash = "/", mustWork = FALSE))
    on.exit(if (is.na(old)) Sys.unsetenv("CEHBIO_RESULTS") else Sys.setenv(CEHBIO_RESULTS = old), add = TRUE)
  }
  if (!echo) return(invisible(suppressWarnings(system2(py, args, stdout = TRUE, stderr = TRUE))))
  code <- system2(py, args)
  if (!identical(as.integer(code), 0L)) warning("cehbio stopped with an error (see above).", call. = FALSE)
  invisible(code)
}

`%||%` <- function(a, b) if (is.null(a)) b else a

.opt <- function(name, value) {
  if (is.null(value) || identical(value, FALSE)) return(character())
  if (isTRUE(value)) return(paste0("--", name))
  c(paste0("--", name), as.character(value))
}

#' Check settings, results folder and what's installed
#' @export
cehbio_check <- function() cehbio("check")

#' Run a pipeline on a deployment
#'
#' @param pipeline "birds", "bats" or "images"
#' @param folder the recordings or photos (never moved or changed)
#' @param project the folder the results go in, e.g. "my-woods"
#' @param deployment a name for this recorder or trap at this place
#' @param device e.g. "audiomoth", "song-meter", "lepisense", "ami-trap"
#' @param bucket an object-store bucket instead of a folder
#' @param set named list of settings, e.g. `list(region = "uk")`
#' @param max_files try this many files first
#' @param from,to only files from / up to these dates, read from the file names: "YYYY-MM-DD", "YYYY-MM"
#'   or "YYYY" (photos and bats go by night: photos before noon count as the night before)
#' @param only only files whose path contains this text (any case), or whose name matches a pattern with
#'   `*`, e.g. "2027*"; several for any of them
#' @param from_ukceh TRUE to run on files you've already uploaded to UKCEH, instead of a folder: they're
#'   fetched a batch at a time with your own upload login (no object-store key needed), and cleared away
#'   after each part. `deployment` is then your deployment ID (or part of its site name)
#' @param ... more options as name = value, e.g. `here = TRUE`, `files_per_chunk = 200`, or `redo = TRUE`
#'   to run every part again (e.g. after every file failed)
#' @export
cehbio_run <- function(pipeline, folder = NULL, project = NULL, deployment, device = NULL, bucket = NULL,
                       set = NULL, max_files = NULL, from = NULL, to = NULL, only = NULL, from_ukceh = FALSE, ...) {
  sets <- if (length(set)) as.vector(rbind("--set", paste0(names(set), "=", unlist(set)))) else character()
  more <- list(...)
  extra <- unlist(Map(function(n, v) .opt(gsub("_", "-", n), v), names(more), more))
  cehbio("run", pipeline, .opt("folder", folder), .opt("bucket", bucket), .opt("project", project),
         .opt("deployment", deployment), .opt("device", device), .opt("max-files", max_files),
         .opt("from", from), .opt("to", to), unlist(lapply(only, function(o) .opt("only", o))),
         .opt("from-ukceh", isTRUE(from_ukceh)), sets, extra)
}

#' How far runs have got
#' @param pipeline,project,deployment narrow it down (all optional)
#' @param watch keep checking every this many seconds until nothing is running
#' @export
cehbio_status <- function(pipeline = NULL, project = NULL, deployment = NULL, watch = NULL) {
  cehbio("status", pipeline, .opt("project", project), .opt("deployment", deployment), .opt("watch", watch))
}

#' Join a run's parts into its results (only needed after no_auto_combine)
#' @inheritParams cehbio_run
#' @export
cehbio_combine <- function(pipeline, project, deployment) {
  cehbio("combine", pipeline, .opt("project", project), .opt("deployment", deployment))
}

#' Change the species list of a finished moth run, without running the models again
#'
#' Each moth run keeps the model's own top 50 guesses for every insect, so another list (or none) can be
#' applied in seconds. The species columns of the results are rewritten.
#' @inheritParams cehbio_run
#' @param species_list a CSV with a `species` column (and optionally `month` and `likelihood`), or "none"
#' @param action "remove" (only species on the list) or "reweight" (every species, scores weighted by the
#'   list); default: as the run was set
#' @param weights reweight: expected that month, on the list, not on the list, e.g. "1,0.5,0.1"
#' @param sure_score adds `species_sure` / `track_species_sure` at this score (one chosen from expert checks)
#' @export
cehbio_apply_list <- function(project, deployment, species_list, action = NULL, weights = NULL,
                              sure_score = NULL, pipeline = "images") {
  cehbio("apply-list", pipeline, .opt("project", project), .opt("deployment", deployment),
         .opt("species-list", species_list), .opt("action", action), .opt("weights", weights),
         .opt("sure-score", sure_score))
}

#' What time a light trap's clock kept
#' @param folder,bucket,deployment,results where the photos or results are
#' @param lat,lon the site
#' @param timezone e.g. "Europe/London"
#' @param device e.g. "lepisense" (helps read the file names)
#' @export
cehbio_clock_check <- function(lat, lon, timezone = NULL, folder = NULL, results = NULL, bucket = NULL,
                               deployment = NULL, device = NULL) {
  cehbio("clock-check", .opt("lat", lat), .opt("lon", lon), .opt("timezone", timezone), .opt("folder", folder),
         .opt("results", results), .opt("bucket", bucket), .opt("deployment", deployment), .opt("device", device))
}
