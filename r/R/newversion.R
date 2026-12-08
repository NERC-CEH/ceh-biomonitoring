# Is there a newer version of the toolkit? Checked at most once a day, when the package loads.
# Shares its note (latest_version.json in the settings folder) with the Python side.

.releases_url <- "https://github.com/NERC-CEH/ceh-biomonitoring/releases"

.version_tuple <- function(v) {
  parts <- strsplit(sub("^[vV]", "", as.character(v)), ".", fixed = TRUE)[[1]]
  out <- integer()
  for (p in parts) {
    d <- regmatches(p, regexpr("^[0-9]+", p))
    if (!length(d)) break
    out <- c(out, as.integer(d))
  }
  out
}

.version_newer <- function(a, b) {             # is a newer than b?
  a <- .version_tuple(a); b <- .version_tuple(b)
  n <- max(length(a), length(b))
  a <- c(a, rep(0L, n - length(a))); b <- c(b, rep(0L, n - length(b)))
  d <- which(a != b)
  length(d) > 0 && a[d[1]] > b[d[1]]
}

.update_check_off <- function() {
  !identical(Sys.getenv("CEHBIO_NO_UPDATE_CHECK", ""), "") && !identical(Sys.getenv("CEHBIO_NO_UPDATE_CHECK"), "0") ||
    nzchar(Sys.getenv("SLURM_JOB_ID")) || isFALSE(getOption("cehbio.update_check", TRUE))
}

.lookup_latest <- function(timeout = 3) {
  tryCatch({
    h <- curl::new_handle(timeout = timeout, connecttimeout = timeout, useragent = "ceh-biomonitoring")
    curl::handle_setheaders(h, Accept = "application/vnd.github+json")
    r <- curl::curl_fetch_memory("https://api.github.com/repos/NERC-CEH/ceh-biomonitoring/releases/latest", handle = h)
    if (r$status_code != 200) return(NULL)
    tag <- jsonlite::fromJSON(rawToChar(r$content))$tag_name
    if (is.null(tag) || !nzchar(tag)) NULL else sub("^[vV]", "", tag)
  }, error = function(e) NULL)
}

.latest_version <- function(max_age = 24 * 3600) {
  f <- file.path(.config_dir(), "latest_version.json")
  old <- if (file.exists(f)) tryCatch(jsonlite::fromJSON(f), error = function(e) list()) else list()
  tried <- if (length(old$tried)) old$tried else old$checked        # older notes only have 'checked'
  if (length(tried) && as.numeric(Sys.time()) - as.numeric(tried) < max_age)
    return(if (length(old$latest) && nzchar(old$latest)) old$latest else NULL)
  v <- .lookup_latest()
  keep <- if (!is.null(v)) v else old$latest
  now <- as.numeric(Sys.time())
  note <- list(tried = now, checked = if (!is.null(v)) now else old$checked, latest = keep)
  try({                                         # remember the try even when offline
    dir.create(dirname(f), recursive = TRUE, showWarnings = FALSE)
    writeLines(jsonlite::toJSON(note, auto_unbox = TRUE, null = "null", digits = NA), f)
  }, silent = TRUE)
  if (length(keep) && nzchar(keep)) keep else NULL
}

.new_version_notice <- function(current = as.character(utils::packageVersion("cehbio"))) {
  if (.update_check_off()) return(NULL)
  v <- .latest_version()
  if (is.null(v) || !.version_newer(v, current)) return(NULL)
  paste0("A newer version of the toolkit is out: ", v, " (you have ", current, "). To update: cehbio_update(), ",
         "then restart R. What's new: ", .releases_url)
}

.onAttach <- function(libname, pkgname) {
  if (!interactive()) return(invisible())
  msg <- tryCatch(.new_version_notice(), error = function(e) NULL)
  if (!is.null(msg)) packageStartupMessage(msg)
}

#' Update the toolkit and this R package to the newest versions
#'
#' Runs `cehbio update` (the newest code, models and packages for every pipeline you have), then
#' installs the newest version of this R package from GitHub. Restart R afterwards.
#'
#' When a newer version is out, `library(cehbio)` says so (checked at most once a day; turn it off with
#' `options(cehbio.update_check = FALSE)` or the environment variable `CEHBIO_NO_UPDATE_CHECK=1`).
#' @param r_package also update this R package (needs the remotes package)
#' @export
cehbio_update <- function(r_package = TRUE) {
  if (!is.null(cehbio_python())) cehbio("update")
  if (r_package) {
    if (!requireNamespace("remotes", quietly = TRUE)) utils::install.packages("remotes")
    remotes::install_github("NERC-CEH/ceh-biomonitoring", subdir = "r", upgrade = "never")
    message("Done. Restart R (in RStudio: Session > Restart R) to use the new version.")
  }
  invisible(TRUE)
}
