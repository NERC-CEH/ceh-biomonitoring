# Uploading recordings or images to UKCEH, and asking for deployments, from R with no Python: the R twin
# of the toolkit's upload.py and sites.py. Same upload service, same questions, and the same upload log,
# so an upload started in R can be finished in Python (or the other way round): files already sent are
# skipped. The password is never shown, logged or saved by this; the upload links aren't logged.

.UPLOAD_URL <- "https://connect-apps.ceh.ac.uk/ceh-biomonitoring-upload/"
.MIN_BYTES <- 10 * 1024
.SKIP_PARTS <- c("$RECYCLE.BIN", ".Trashes", ".Trash-0", "System Volume Information")
.AUDIBLE_MAX_RATE <- 96000   # Hz: recordings at this sample rate or lower are audible, higher ultrasound
.RATE_TYPES <- c("audible_recordings", "ultrasound_recordings")
.SALTMARSH <- "united kingdom (saltmarsh soundscapes)"
.BATCH_FILES <- 500                 # upload links asked for at once ...
.BATCH_BYTES <- 5 * 1024^3          # ... and at most this much data, so the links don't expire first
.PROGRESS_SECONDS <- 30             # how often to say how it's going
.IN_MEMORY_BYTES <- 256 * 1024^2    # files up to this size are read just before sending, so curl can resend them

.saved_login <- function() {
  f <- .credentials_file()
  if (!file.exists(f)) return(list())
  saved <- tryCatch(jsonlite::fromJSON(f, simplifyVector = TRUE), error = function(e) list())
  # as the Python tool: a login other people can read isn't used (the rest, e.g. UPLOAD_URL, isn't secret)
  if (.Platform$OS.type == "unix" && length(saved) && any(c("UKCEH_username", "UKCEH_password") %in% names(saved)) &&
      bitwAnd(as.integer(file.info(f)$mode), strtoi("44", 8L)) != 0) {
    message("Not using the login in ", f, ": other people can read it (fix with chmod 600 ", f, ").")
    saved[c("UKCEH_username", "UKCEH_password")] <- NULL
  }
  saved
}

.service <- function() {
  saved <- .saved_login()
  from <- if (nzchar(Sys.getenv("CEHBIO_UPLOAD_USER")) || nzchar(Sys.getenv("CEHBIO_UPLOAD_PASSWORD"))) {
    "the CEHBIO_UPLOAD_USER and CEHBIO_UPLOAD_PASSWORD environment variables"
  } else if (!is.null(saved$UKCEH_username) || !is.null(saved$UKCEH_password)) {
    paste0("your credentials file (", .credentials_file(), ": UKCEH_username, UKCEH_password)")
  } else ""
  user <- Sys.getenv("CEHBIO_UPLOAD_USER")
  if (!nzchar(user)) user <- saved$UKCEH_username %||% ""
  if (!nzchar(user)) user <- .need_answer("Upload service username: ")
  pw <- Sys.getenv("CEHBIO_UPLOAD_PASSWORD")
  if (!nzchar(pw)) pw <- saved$UKCEH_password %||% ""
  if (!nzchar(pw)) {
    if (!interactive()) stop("No upload password: set CEHBIO_UPLOAD_PASSWORD, or run this in an interactive R session.", call. = FALSE)
    pw <- .ask_secret("Upload service password (hidden):")
  }
  list(url = sub("/?$", "/", saved$UPLOAD_URL %||% .UPLOAD_URL), user = user, pw = pw, from = from)
}

.need_answer <- function(prompt, default = NULL) {
  if (!interactive()) stop("Missing an answer for '", sub(":? *$", "", prompt), "': give it as an argument.", call. = FALSE)
  v <- trimws(readline(paste0(prompt, if (!is.null(default)) paste0("[", default, "] ") else "")))
  if (!nzchar(v) && !is.null(default)) default else v
}

.retry <- function(f, attempts = 5, base = 2) {
  for (i in seq_len(attempts)) {
    r <- tryCatch(f(), error = function(e) e)
    if (!inherits(r, "error")) return(r)
    if (i == attempts || inherits(r, "cehbio_refused") || inherits(r, "cehbio_not_offered") ||
        grepl("did not accept your username", conditionMessage(r))) stop(r)
    Sys.sleep(min(60, base * 2^(i - 1)))
  }
}

.svc_post <- function(svc, path, fields) {
  all <- c(as.list(fields), list(username = svc$user, password = svc$pw))
  vals <- vapply(all, function(v) as.character(unname(v))[1], "")
  body <- paste0(curl::curl_escape(names(all)), "=", curl::curl_escape(vals), collapse = "&")
  h <- curl::new_handle(timeout = 300, postfields = body)
  curl::handle_setheaders(h, "Content-Type" = "application/x-www-form-urlencoded", "User-Agent" = "ceh-biomonitoring")
  if (.Platform$OS.type == "windows") curl::handle_setopt(h, ssl_options = 2)
  r <- curl::curl_fetch_memory(paste0(svc$url, path), handle = h)
  txt <- rawToChar(r$content)
  Encoding(txt) <- "UTF-8"
  if (r$status_code == 401) {
    stop("The upload service did not accept your username or password",
         if (nzchar(svc$from %||% "")) paste0(" (the login saved in ", svc$from, ")"),
         ". Logins from before December 2026, including the old shared login, no longer work: each person has ",
         "their own. Check the two emails from UKCEH (the username and password come separately), or ask UKCEH ",
         "for a login.", call. = FALSE)
  }
  if (r$status_code %in% c(403, 422)) {
    why <- tryCatch(jsonlite::fromJSON(txt)$detail, error = function(e) NULL)
    stop(structure(class = c("cehbio_refused", "error", "condition"),
                   list(message = substr(if (is.character(why)) why else txt, 1, 500), call = NULL)))
  }
  if (r$status_code %in% c(404, 405))   # an older service without this request: trying again won't help
    stop(structure(class = c("cehbio_not_offered", "error", "condition"),
                   list(message = sprintf("HTTP %d at %s", r$status_code, path), call = NULL)))
  if (r$status_code >= 400) stop(sprintf("HTTP %d at %s: %s", r$status_code, path, substr(txt, 1, 500)), call. = FALSE)
  tryCatch(jsonlite::fromJSON(txt, simplifyVector = FALSE), error = function(e) txt)
}

.svc_deployments <- function(svc) .svc_post(svc, "get-deployments/", list())

# Countries a deployment can be asked for; older services don't offer this, so fall back to this login's own
# deployments (empty for someone asking for their first one).
.svc_countries <- function(svc) {
  r <- tryCatch(.svc_post(svc, "countries/", list()), cehbio_not_offered = function(e) NULL)
  if (is.null(r)) r <- lapply(.svc_deployments(svc), function(d) d$country)
  sort(unique(unlist(r)))
}

.svc_exists <- function(svc, base, filename) {
  d <- .retry(function() .svc_post(svc, "check-file-exist/", c(base, list(filename = filename))))
  if (is.list(d)) {
    if (!is.null(d$exists)) return(isTRUE(as.logical(d$exists)))
    if (is.list(d$result) && !is.null(d$result$exists)) return(isTRUE(as.logical(d$result$exists)))
    if (!is.null(d[[filename]]) && (is.logical(d[[filename]]) || is.numeric(d[[filename]]))) return(isTRUE(as.logical(d[[filename]])))
  }
  stop("Unexpected reply from check-file-exist: ", substr(paste(d, collapse = " "), 1, 300), call. = FALSE)
}

.svc_link <- function(svc, base, filename, file_type) {
  d <- .retry(function() .svc_post(svc, "generate-presigned-url/", c(base, list(filename = filename, file_type = file_type))))
  if (is.character(d)) return(gsub('^"|"$', "", trimws(d)))
  if (is.list(d)) for (v in list(d$url, d[[filename]], if (is.list(d$result)) d$result$url)) if (is.character(v)) return(v)
  stop("Unexpected reply from generate-presigned-url", call. = FALSE)
}

# Upload links for many files in one request (a named vector), or NULL from an older service that can't do that.
.svc_links <- function(svc, base, filenames, file_type) {
  d <- tryCatch(.retry(function() .svc_post(svc, "generate-presigned-urls/",
                                            c(base, list(filenames = as.character(jsonlite::toJSON(filenames)), file_type = file_type)))),
                cehbio_not_offered = function(e) NULL)
  if (is.null(d)) return(NULL)
  if (!is.list(d) || !is.list(d$urls)) stop("Unexpected reply from generate-presigned-urls", call. = FALSE)
  unlist(d$urls)
}

# Everything stored for one deployment and data type, 1,000 names per request.
.svc_list_all <- function(svc, base, name_prefix = "", say = function(n) NULL) {
  files <- list(); token <- ""
  repeat {
    r <- .retry(function() .svc_post(svc, "list-files/", c(base, list(name_prefix = name_prefix, continuation_token = token))))
    files <- c(files, r$files)
    token <- r[["next"]] %||% ""
    if (!nzchar(token)) break
    say(length(files))
  }
  files
}

# Drop files already on the UKCEH store (same name and size), checked once for the whole deployment.
.skip_stored <- function(svc, base, files, logp) {
  message("\nChecking what's already on the UKCEH store for this deployment ...")
  seen <- 0
  stored <- tryCatch(.svc_list_all(svc, base, say = function(n) if (n - seen >= 20000) {
    seen <<- n; message("  ", .n(n), " stored files listed so far ...") }), error = function(e) e)
  if (inherits(stored, "error")) {
    message("  Couldn't check (", substr(conditionMessage(stored), 1, 200),
            "). Carrying on: files in this computer's upload log are still skipped.")
    return(files)
  }
  sizes <- stats::setNames(vapply(stored, function(f) as.numeric(f$size %||% 0), 0),
                           vapply(stored, function(f) f$filename, ""))
  local <- file.size(files)
  theirs <- unname(sizes[basename(files)])         # NA if not stored
  there <- !is.na(theirs) & !is.na(local) & theirs == local
  if (any(there)) {
    .log(logp, files[there], "CHECK_REMOTE", "OK", "exists=True")
    message("  ", .n(sum(there)), " of these files are already there: skipped.")
  } else message("  None of these files are there yet.")
  files[!there]
}

.n <- function(x) formatC(x, format = "d", big.mark = ",")

# Groups of files (their positions) to ask for upload links for at once.
.batches <- function(sizes, max_files = .BATCH_FILES, max_bytes = .BATCH_BYTES) {
  out <- list(); cur <- integer(); size <- 0
  for (i in seq_along(sizes)) {
    if (length(cur) && (length(cur) >= max_files || size + sizes[i] > max_bytes)) { out[[length(out) + 1]] <- cur; cur <- integer(); size <- 0 }
    cur <- c(cur, i); size <- size + sizes[i]
  }
  if (length(cur)) out[[length(out) + 1]] <- cur
  out
}

.duration <- function(seconds) {
  m <- max(1, round(seconds / 60))
  if (m < 60) paste(m, "min") else sprintf("%d h %d min", m %/% 60, m %% 60)
}

# The same words as the Python tool's progress_line().
.progress_line <- function(i, n, done_bytes, total_bytes, seconds, uploaded, failed) {
  head <- sprintf("  %s of %s files, %.1f of %.1f GB", .n(i), .n(n), done_bytes / 1e9, total_bytes / 1e9)
  if (i < n && seconds > 5 && done_bytes > 0) {
    rate <- done_bytes / seconds
    head <- sprintf("%s (%.0f MB/s, about %s left)", head, rate / 1e6, .duration((total_bytes - done_bytes) / rate))
  } else if (i == n && seconds > 60) head <- paste(head, "in", .duration(seconds))
  parts <- paste(.n(uploaded), "uploaded")
  if (failed) parts <- c(parts, paste(.n(failed), "to try again"))
  paste0(head, ": ", paste(parts, collapse = ", "))
}

# The commonest reason in the log for these files' last failure, in plain words (as the Python tool).
.failure_reason <- function(logp, names) {
  l <- tryCatch(utils::read.csv(logp, stringsAsFactors = FALSE, colClasses = "character"), error = function(e) NULL)
  if (is.null(l)) return("")
  l <- l[l$filename %in% names & l$status == "FAIL", , drop = FALSE]
  text <- tolower(paste(l$detail[!duplicated(l$filename, fromLast = TRUE)], collapse = " "))
  if (grepl("timed out|timeout|connection|reset|max retries|temporarily|couldn't connect|could not connect|send failure|recv failure", text))
    return("the connection dropped or was too slow")
  if (grepl("403|refused|not allowed", text)) return("the upload service refused them: see the log")
  ""
}

.file_type <- function(path) {
  ext <- tolower(tools::file_ext(path))
  t <- c(jpg = "image/jpeg", jpeg = "image/jpeg", wav = "audio/x-wav")[ext]
  if (is.na(t)) "application/octet-stream" else unname(t)
}

.choose <- function(prompt, options, given = NULL) {
  if (!is.null(given)) {
    hit <- options[tolower(options) == tolower(given)]
    if (!length(hit)) hit <- options[grepl(tolower(given), tolower(options), fixed = TRUE)]
    if (length(hit) == 1) return(hit)
    stop("'", given, "' doesn't match one of: ", paste(options, collapse = ", "), call. = FALSE)
  }
  if (!interactive()) stop(prompt, " needed: give it as an argument (one of: ", paste(options, collapse = ", "), ")", call. = FALSE)
  message(prompt)
  i <- utils::menu(options)
  if (i == 0) stop("Stopped.", call. = FALSE)
  options[i]
}

.find_files <- function(folder, data_type) {
  exts <- if (data_type == "snapshot_images") c("jpg", "jpeg") else "wav"
  f <- list.files(folder, recursive = TRUE, full.names = TRUE, all.files = TRUE)
  f <- f[tolower(tools::file_ext(f)) %in% exts]
  f <- f[!vapply(f, function(p) any(vapply(.SKIP_PARTS, function(s) grepl(s, p, fixed = TRUE), TRUE)), TRUE)]
  sz <- file.size(f)
  sort(f[!is.na(sz) & sz >= .MIN_BYTES], method = "radix")
}

.le_uint <- function(b) sum(as.numeric(b) * 256^(seq_along(b) - 1))

# A WAV file's sample rate (Hz) from its header, or NA if it can't be read.
.wav_rate <- function(path) {
  con <- tryCatch(file(path, "rb"), error = function(e) NULL, warning = function(w) NULL)
  if (is.null(con)) return(NA_real_)
  on.exit(close(con))
  tryCatch({
    h <- readBin(con, "raw", 12)
    if (length(h) < 12 || !(identical(h[1:4], charToRaw("RIFF")) || identical(h[1:4], charToRaw("RF64")) ||
                            identical(h[1:4], charToRaw("BW64"))) || !identical(h[9:12], charToRaw("WAVE")))
      return(NA_real_)
    for (i in 1:64) {                                   # the chunks before the format, e.g. ds64 or LIST
      ch <- readBin(con, "raw", 8)
      if (length(ch) < 8 || identical(ch[1:4], charToRaw("data"))) return(NA_real_)
      size <- .le_uint(ch[5:8])
      if (identical(ch[1:4], charToRaw("fmt "))) {
        fmt <- readBin(con, "raw", 8)
        return(if (length(fmt) == 8) .le_uint(fmt[5:8]) else NA_real_)
      }
      skip <- size + size %% 2
      if (skip > 1e6) seek(con, skip, origin = "current") else readBin(con, "raw", skip)
    }
    NA_real_
  }, error = function(e) NA_real_)
}

.rate_type <- function(rate) ifelse(is.na(rate) | rate <= 0, NA_character_,
                                    ifelse(rate <= .AUDIBLE_MAX_RATE, "audible_recordings", "ultrasound_recordings"))

.khz <- function(rates) paste(paste(format(sort(unique(rates)) / 1000, drop0trailing = TRUE, trim = TRUE), "kHz"),
                              collapse = ", ")

.n_files <- function(n) paste(format(n, big.mark = ","), if (n == 1) "file" else "files")

# Keep the recordings whose sample rate fits data_type; say what was left out and why.
.sort_by_rate <- function(files, data_type) {
  if (!data_type %in% .RATE_TYPES || !length(files)) return(files)
  message("\nChecking the ", format(length(files), big.mark = ","), " recordings' sample rates ...")
  rates <- vapply(files, .wav_rate, 0, USE.NAMES = FALSE)
  type <- .rate_type(rates)
  unknown <- is.na(type)
  keep <- unknown | type == data_type
  keep[is.na(keep)] <- TRUE
  other <- !keep
  lines <- character()
  if (any(other)) {
    kind <- if (data_type == "audible_recordings") "ultrasound (bat)" else "audible"
    right <- if (data_type == "audible_recordings") "ultrasound_recordings" else "audible_recordings"
    lines <- c(lines, paste0("  Left out ", .n_files(sum(other)), if (sum(other) == 1) " that looks like " else " that look like ", kind, " recordings (sample rate ",
                             .khz(rates[other]), "), e.g. ", files[other][1], ".\n",
                             "  Upload those as ", right, ". Recordings up to ", .AUDIBLE_MAX_RATE / 1000,
                             " kHz count as audible, higher ones as ultrasound."))
    if (any(keep & !unknown)) lines <- c(lines, paste0("  Kept ", .n_files(sum(keep & !unknown)), " at ",
                                                       .khz(rates[keep & !unknown]), "."))
  }
  if (any(unknown)) lines <- c(lines, paste0("  ", .n_files(sum(unknown)), " had no sample rate the tool could read: kept, in case."))
  if (!any(keep))
    stop(paste(c(lines, paste0("None of the recordings in this folder look like ", data_type, ". Choose the other type, ",
                               "or a folder with just this kind of recording. (If you're sure, any_sample_rate = TRUE ",
                               "uploads them all.)")), collapse = "\n"), call. = FALSE)
  if (length(lines)) message(paste(lines, collapse = "\n"))
  files[keep]
}

.log_path <- function(log_dir, bucket, dep, data_type) {
  safe <- function(s) gsub("[/ ]", "_", s)
  file.path(log_dir, sprintf("upload_status_%s_%s_%s.csv", safe(bucket), safe(dep), safe(data_type)))
}

.log <- function(path, local, stage, status, detail = "") {
  if (!length(local)) return(invisible())
  dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
  row <- data.frame(timestamp_utc = format(Sys.time(), "%Y-%m-%dT%H:%M:%SZ", tz = "UTC"),
                    local_path = normalizePath(local, mustWork = FALSE), filename = basename(local), stage = stage,
                    status = status, detail = substr(detail, 1, 1000))
  utils::write.table(row, path, sep = ",", row.names = FALSE, col.names = !file.exists(path), append = file.exists(path),
                     qmethod = "double", fileEncoding = "UTF-8")
}

.already_uploaded <- function(path) {
  if (!file.exists(path)) return(character())
  l <- tryCatch(utils::read.csv(path, stringsAsFactors = FALSE, colClasses = "character"), error = function(e) NULL)
  if (is.null(l)) return(character())
  unique(l$filename[l$status == "OK" & (l$stage == "UPLOAD" | (l$stage == "CHECK_REMOTE" & l$detail == "exists=True"))])
}

# PUT files, `parallel` at a time (the next starts as soon as one finishes), each to its own upload link.
# Only `parallel` uploads are ever handed to curl at once (its own connection limit doesn't stop it starting
# them all, and R can have only 128 files open). Files up to .IN_MEMORY_BYTES are read just before they're sent,
# so curl can send one again by itself if a connection drops; bigger ones are streamed and closed once read.
# on_ok(j) is called as each one gets through.
.put_many <- function(links, files, types, parallel = 8, on_ok = function(j) NULL, tries = 5) {
  ok <- rep(FALSE, length(files)); why <- rep("", length(files))
  for (attempt in seq_len(tries)) {
    queue <- which(!ok)
    if (!length(queue)) break
    if (attempt > 1) Sys.sleep(min(60, 2 * 2^(attempt - 2)))
    pool <- curl::new_pool()
    start_next <- function() {
      if (!length(queue)) return(invisible())
      i <- queue[1]
      queue <<- queue[-1]
      send(i)
    }
    send <- function(i) {
      con <- NULL; read_all <- FALSE
      shut <- function() if (!is.null(con)) { close(con); con <<- NULL }
      size <- file.size(files[i])
      h <- if (!is.na(size) && size <= .IN_MEMORY_BYTES) {
        body <- tryCatch(readBin(files[i], raw(), size), error = function(e) NULL)
        if (is.null(body) || length(body) != size) {
          why[i] <<- "couldn't read the file"; start_next(); return(invisible())
        }
        curl::new_handle(customrequest = "PUT", postfields = body, timeout = 3600)
      } else {
        curl::new_handle(upload = TRUE, infilesize_large = size, customrequest = "PUT", timeout = 3600,
                         readfunction = function(n) {
                           if (read_all) return(raw())
                           if (is.null(con)) con <<- file(files[i], "rb")
                           x <- readBin(con, raw(), n)
                           if (length(x) < n) { read_all <<- TRUE; shut() }
                           x
                         })
      }
      curl::handle_setheaders(h, "Content-Type" = types[i])
      if (.Platform$OS.type == "windows") curl::handle_setopt(h, ssl_options = 2)
      curl::curl_fetch_multi(links[i], handle = h, pool = pool,
        done = function(r) {
          shut()
          if (r$status_code < 400) { ok[i] <<- TRUE; on_ok(i) } else why[i] <<- sprintf("upload failed HTTP %d", r$status_code)
          start_next()
        },
        fail = function(e) {   # curl gives the reason as text (or, in some versions, a condition)
          shut(); why[i] <<- if (inherits(e, "condition")) conditionMessage(e) else paste(as.character(e), collapse = " ")
          start_next()
        })
    }
    for (k in seq_len(min(max(1, parallel), length(queue)))) start_next()
    curl::multi_run(pool = pool)
  }
  list(ok = ok, why = why)
}

#' Upload recordings or images to UKCEH
#'
#' The same as `cehbio upload`, in R with no Python: it signs in to the UKCEH upload service, asks which
#' deployment and what kind of data (or takes them as arguments), finds the files, and uploads them. Every
#' file is logged in `<results>/upload_logs/`, so running it again carries on where it stopped (and an
#' upload started with the Python tool can be finished here, and the other way round).
#'
#' Use your own upload login from UKCEH (the old shared login no longer works). It's read from your
#' `credentials.json` (`UKCEH_username`, `UKCEH_password`) or the `CEHBIO_UPLOAD_USER` and
#' `CEHBIO_UPLOAD_PASSWORD` environment variables, or asked for (the password stays hidden). Each login
#' sees and can upload to only the deployments UKCEH has given it, plus any it asked for once approved;
#' the service refuses anything else, with the reason. Your files are never changed, moved or deleted.
#'
#' @param folder the folder or SD card with this deployment's data
#' @param country,deployment as listed by the service (part of the name is enough if it's unique)
#' @param data_type "snapshot_images", "audible_recordings" or "ultrasound_recordings"
#' @param name your full name
#' @param test upload 10 random files only (asked if not given)
#' @param yes don't ask for confirmation
#' @param parallel files at once (8; 2 on a patchy connection)
#' @param check_remote first check, for the whole deployment at once, which files are already on the UKCEH store
#'   (files in this computer's upload log are skipped either way)
#' @param log_dir where to keep the upload log
#' @param any_sample_rate upload every `.wav` file. By default, recordings whose sample rate looks like the other
#'   type are left out (up to 96 kHz = audible, higher = ultrasound), so a card with both kinds can be given whole.
#' @return the counts (uploaded, already there, failed), invisibly
#' @export
cehbio_upload <- function(folder = NULL, country = NULL, deployment = NULL, data_type = NULL, name = NULL,
                          test = NULL, yes = FALSE, parallel = 8, check_remote = TRUE, log_dir = NULL,
                          any_sample_rate = FALSE) {
  svc <- .service()
  message("Fetching the list of deployments...")
  deps <- Filter(function(d) identical(d$status, "active"), .svc_deployments(svc))
  if (!length(deps)) message("Your login has no active deployments yet. Each login only sees the deployments UKCEH has given it.\n",
                             "  - If you're expecting one, ask UKCEH to add it to your login.\n",
                             "  - To ask for a new one: cehbio_request_deployment()\n",
                             "  - You can still try a test upload: country = \"Test\".")
  name <- name %||% .need_answer("Your full name: ")
  countries <- c(sort(unique(vapply(deps, function(d) d$country, ""))), "Test")
  country <- .choose("\nCountry:", countries, country)
  if (country == "Test") {
    bucket <- "test-upload"; dep_id <- "dep_test"
  } else {
    here <- Filter(function(d) d$country == country, deps)
    labels <- vapply(here, function(d) paste(d$location_name, "-", d$camera_id), "")
    label <- .choose("\nDeployment:", labels, deployment)
    d <- here[[match(label, labels)]]
    bucket <- tolower(d$country_code); dep_id <- d$deployment_id
  }
  types <- if (tolower(country) == .SALTMARSH) c("terrestrial_recordings", "aquatic_recordings")
           else c("snapshot_images", "audible_recordings", "ultrasound_recordings")
  data_type <- .choose("\nWhat are you uploading?", types, data_type)
  folder <- folder %||% .need_answer("\nFolder with the files (e.g. the SD card): ")
  folder <- gsub("^[\"']|[\"']$", "", trimws(folder))
  while (!dir.exists(folder)) {
    if (!interactive()) stop("Folder not found: ", folder, call. = FALSE)
    folder <- gsub("^[\"']|[\"']$", "", trimws(.need_answer("That folder doesn't exist. Folder path: ")))
  }
  files <- .find_files(folder, data_type)
  if (!length(files)) stop("No ", data_type, " files found in ", folder, call. = FALSE)
  if (!isTRUE(any_sample_rate)) files <- .sort_by_rate(files, data_type)
  logp <- .log_path(log_dir %||% file.path(results_folder(), "upload_logs"), bucket, dep_id, data_type)
  done <- .already_uploaded(logp)
  if (length(done)) {
    before <- length(files)
    files <- files[!basename(files) %in% done]
    message("\nResuming: ", before - length(files), " files already uploaded earlier, ", length(files), " still to do.")
  }
  base <- list(name = name, country = bucket, deployment = dep_id, data_type = data_type)
  if (length(files) && check_remote && bucket != "test-upload") files <- .skip_stored(svc, base, files, logp)
  if (is.null(test)) test <- !yes && interactive() && grepl("^y", tolower(.need_answer("\nTry 10 random files first as a test? (yes/no) ", "no")))
  if (isTRUE(test) && length(files)) { files <- sample(files, min(10, length(files))); message("Test run with ", length(files), " files.") }
  message(sprintf("\n  Name:        %s\n  Destination: %s / %s / %s\n  Files:       %d from %s\n  Log:         %s",
                  name, bucket, dep_id, data_type, length(files), folder, logp))
  if (!length(files)) { message("Nothing left to upload."); return(invisible(c(uploaded = 0))) }
  if (!yes && !grepl("^y", tolower(.need_answer("\nStart uploading? (yes/no) ", "no")))) { message("Cancelled."); return(invisible(NULL)) }

  batch_ok <- TRUE                   # FALSE once we know the service gives only one link per request
  # one pass over some files; returns the counts and the files that failed
  run_pass <- function(files, parallel) {
    counts <- c(uploaded = 0, `already there` = 0, failed = 0)
    failed <- character()
    sizes <- file.size(files); sizes[is.na(sizes)] <- 0
    total <- sum(sizes); n_done <- 0; bytes_done <- 0
    t0 <- last <- Sys.time()
    tick <- function(force = FALSE) {
      now <- Sys.time()
      if (force || as.numeric(difftime(now, last, units = "secs")) >= .PROGRESS_SECONDS) {
        last <<- now
        message(.progress_line(n_done, length(files), bytes_done, total, as.numeric(difftime(now, t0, units = "secs")),
                               counts[["uploaded"]], counts[["failed"]]))
      }
    }
    lost <- function(k) {             # files that won't go through this time
      counts[["failed"]] <<- counts[["failed"]] + length(k); failed <<- c(failed, files[k])
      n_done <<- n_done + length(k); bytes_done <<- bytes_done + sum(sizes[k])
    }
    for (b in .batches(sizes)) {
      types <- unname(vapply(files[b], .file_type, ""))
      links <- rep(NA_character_, length(b))
      for (ty in unique(types)) {
        k <- which(types == ty)
        got <- if (batch_ok) tryCatch(.svc_links(svc, base, basename(files[b[k]]), ty), error = function(e) e) else NULL
        if (inherits(got, "error")) { .log(logp, files[b[k]], "PRESIGN", "FAIL", conditionMessage(got)); next }
        if (is.null(got)) {
          batch_ok <<- FALSE          # an older service: one link per file, as before
          for (kk in k) links[kk] <- tryCatch(.svc_link(svc, base, basename(files[b[kk]]), ty),
                                              error = function(e) { .log(logp, files[b[kk]], "PRESIGN", "FAIL", conditionMessage(e)); NA })
        } else links[k] <- unname(got[basename(files[b[k]])])
      }
      go <- which(!is.na(links) & grepl("^https?://", links, ignore.case = TRUE))
      lost(b[setdiff(seq_along(b), go)])
      if (length(go)) {
        res <- .put_many(links[go], files[b[go]], types[go], parallel, on_ok = function(j) {
          f <- files[b[go[j]]]
          .log(logp, f, "UPLOAD", "OK")
          counts[["uploaded"]] <<- counts[["uploaded"]] + 1
          n_done <<- n_done + 1; bytes_done <<- bytes_done + sizes[b[go[j]]]
          tick()
        })
        bad <- which(!res$ok)
        for (j in bad) .log(logp, files[b[go[j]]], "UPLOAD", "FAIL", res$why[j])
        lost(b[go[bad]])
      }
      tick()
    }
    if (length(files)) tick(TRUE)
    list(counts = counts, failed = failed)
  }
  r <- run_pass(files, parallel)
  counts <- r$counts
  if (length(r$failed)) {
    # a slow or patchy connection: one more go at the files that failed, one at a time
    n <- length(r$failed)
    message("\n", n, if (n == 1) " file" else " files", " didn't go through (usually a dropped connection). Trying ",
            if (n == 1) "it" else "them", " again, one at a time ...")
    again <- run_pass(r$failed, 1)
    counts[["uploaded"]] <- counts[["uploaded"]] + again$counts[["uploaded"]]
    counts[["failed"]] <- length(again$failed)
    r$failed <- again$failed
  }
  shown <- counts[counts > 0]
  message("\nFinished: ", paste(shown, names(shown), collapse = ", "), "\nLog: ", logp)
  if (counts[["failed"]]) {
    why <- .failure_reason(logp, basename(r$failed))
    message(counts[["failed"]], if (counts[["failed"]] == 1) " file" else " files", " still didn't go through",
            if (nzchar(why)) paste0(" (", why, ")"), ". Nothing is lost: run the same command again later, ",
            "and only those files are tried. If they keep failing, a slower but steadier upload often helps: parallel = 2")
  } else {
    message("Everything is uploaded.")
  }
  invisible(counts)
}

#' Your deployments
#'
#' The deployments your login can use on the UKCEH upload service (the ones UKCEH has given it, and
#' any you asked for), and whether each is active (ready for uploads) or pending (waiting for UKCEH to
#' check it). The same as `cehbio deployments list`.
#' @param country only this country
#' @param all include inactive and rejected ones
#' @return a data frame, invisibly
#' @export
cehbio_deployments <- function(country = NULL, all = FALSE) {
  deps <- .svc_deployments(.service())
  g <- function(d, k) if (is.null(d[[k]])) "" else as.character(d[[k]])
  t <- data.frame(id = vapply(deps, g, "", "deployment_id"), status = vapply(deps, g, "", "status"),
                  country = vapply(deps, g, "", "country"), site = vapply(deps, g, "", "location_name"),
                  device = vapply(deps, g, "", "camera_id"), start = vapply(deps, g, "", "start_date"),
                  end = vapply(deps, g, "", "end_date"), stringsAsFactors = FALSE)
  if (!is.null(country)) t <- t[grepl(tolower(country), tolower(t$country), fixed = TRUE), , drop = FALSE]
  if (!all) t <- t[t$status %in% c("active", "pending"), , drop = FALSE]
  t <- t[order(t$country, t$site, method = "radix"), , drop = FALSE]
  rownames(t) <- NULL
  if (!nrow(t)) message("No deployments found.", if (!all) " (all = TRUE includes inactive ones.)")
  else { print(t); message("\nOnly 'active' deployments can be uploaded to. 'pending' ones are waiting for UKCEH to check them.") }
  invisible(t)
}

#' Ask UKCEH for a new deployment
#'
#' One device at one site for one survey period. Asks step by step for anything not given, shows it all to
#' confirm, and sends it; it's then 'pending' until UKCEH checks it. The same as `cehbio deployments request`.
#' @param name,country,site,lat,lon,device_type,device_id,start,end,notes the details (asked if not given)
#' @param yes send without asking for confirmation
#' @export
cehbio_request_deployment <- function(name = NULL, country = NULL, site = NULL, lat = NULL, lon = NULL, device_type = NULL,
                                      device_id = NULL, start = NULL, end = NULL, notes = NULL, yes = FALSE) {
  svc <- .service()
  countries <- .svc_countries(svc)
  if (!length(countries))
    stop("The upload service didn't give a list of countries. Please email UKCEH the site name, latitude and ",
         "longitude, device ID and start date, and we'll set the deployment up.", call. = FALSE)
  message("Ask UKCEH for a new deployment: one device at one site for one survey period.\n")
  name <- name %||% .need_answer("Your full name: ")
  country <- .choose("Country:", countries, country)
  site <- site %||% .need_answer("Site name (short and clear, e.g. 'Wytham Woods 1'): ")
  num <- function(prompt, low, high, given) {
    repeat {
      v <- if (!is.null(given)) as.character(given) else .need_answer(paste0(prompt, ": "))
      x <- suppressWarnings(as.numeric(v))
      if (!is.na(x) && x >= low && x <= high) return(v)
      if (!is.null(given)) stop(prompt, ": must be a number between ", low, " and ", high, call. = FALSE)
      message("Please type a number between ", low, " and ", high, ", e.g. 51.6")
    }
  }
  day <- function(prompt, given, required) {
    repeat {
      v <- if (!is.null(given)) given else .need_answer(paste0(prompt, if (required) " (YYYY-MM-DD): " else " (YYYY-MM-DD, or leave empty): "))
      if ((!nzchar(v) && !required) || grepl("^\\d{4}-\\d{2}-\\d{2}$", v)) return(v)
      if (!is.null(given)) stop(prompt, ": use the form 2026-05-01", call. = FALSE)
      message("Please use the form 2026-05-01")
    }
  }
  if (is.null(lat) || is.null(lon)) message("Where exactly is the device? Decimal degrees, e.g. 51.7714 and -1.3389 (copy from a map app).")
  lat <- num("Latitude", -90, 90, lat)
  lon <- num("Longitude", -180, 180, lon)
  device_type <- device_type %||% .choose("Device type:", c("AMI trap", "LepiSense / AMI-mini", "AudioMoth", "Song Meter",
                                                            "Insect Detect", "Other"))
  device_id <- device_id %||% .need_answer("Device ID or serial number (as written on the device or in its file names): ")
  start <- day("First day of recording", start, TRUE)
  end <- day("Last day of recording", if (!is.null(end) || !yes) end else "", FALSE)
  notes <- if (!is.null(notes) || yes) notes %||% "" else .need_answer("Anything else UKCEH should know (or leave empty): ")
  message(sprintf("\n  %s / %s (%s, %s)\n  %s %s, from %s%s\n  requested by %s", country, site, lat, lon, device_type,
                  device_id, start, if (nzchar(end)) paste(" to", end) else "", name))
  if (!yes && !grepl("^y", tolower(.need_answer("\nSend this request? (yes/no) ", "no")))) { message("Not sent."); return(invisible(NULL)) }
  r <- tryCatch(.svc_post(svc, "request-deployment/", list(country = country, location_name = site, lat = lat, lon = lon,
                                                           camera_id = device_id, requested_by = name, device_type = device_type,
                                                           start_date = start, end_date = end, notes = notes)),
                error = function(e) {
                  m <- conditionMessage(e)
                  if (grepl("HTTP 422", m)) {
                    j <- tryCatch(jsonlite::fromJSON(sub("^[^:]*: [^:]*: ", "", m))$message, error = function(e2) NULL)
                    stop("UKCEH's service could not accept this request:\n  ", j %||% m, call. = FALSE)
                  }
                  stop(e)
                })
  message("\nSent. Your deployment ID is ", r$deployment_id, " (pending).\n",
          "UKCEH will check it and make it active; you'll then see it in cehbio_upload().\n",
          "Check with: cehbio_deployments()")
  invisible(r$deployment_id)
}

.find_deployment <- function(deps, given) {
  g <- tolower(trimws(given %||% ""))
  ids <- vapply(deps, function(d) tolower(d$deployment_id %||% ""), "")
  if (g %in% ids) return(deps[[match(g, ids)]])
  labels <- vapply(deps, function(d) tolower(paste(d$location_name %||% "", d$camera_id %||% "")), "")
  hits <- which(nzchar(g) & grepl(g, labels, fixed = TRUE))
  if (length(hits) == 1) return(deps[[hits]])
  shown <- paste(vapply(deps[if (length(hits)) hits else seq_along(deps)][seq_len(min(15, max(1, length(deps))))],
                        function(d) paste0(d$deployment_id, " (", d$location_name %||% "", ")"), ""), collapse = ", ")
  stop(if (length(hits)) "Several" else "No", " deployments match '", given, "'. Yours: ",
       if (length(deps)) shown else "none yet", call. = FALSE)
}

#' Files already stored for one of your deployments
#'
#' Asks the UKCEH upload service which files are stored for one of your deployments (finished ones too),
#' with your own upload login: no object-store key is needed, and you only see your own deployments.
#' The store gives 1,000 files at a time, so a big deployment takes a while; `name_prefix` (e.g. a date,
#' `"202605"`) lists part of it. The same as `cehbio uploaded` in the Python toolkit.
#'
#' @param deployment deployment ID (e.g. `"dep000123"`) or part of its site name
#' @param data_type e.g. `"snapshot_images"`, `"audible_recordings"`, `"ultrasound_recordings"`
#' @param name_prefix only files whose names start with this
#' @param out optional CSV file to write the list to
#' @return a data frame: `filename`, `size` (bytes), `stored` (when it was stored)
#' @export
cehbio_uploaded_files <- function(deployment, data_type = "snapshot_images", name_prefix = "", out = NULL) {
  svc <- .service()
  d <- .find_deployment(.svc_deployments(svc), deployment)
  base <- list(country = tolower(d$country_code), deployment = d$deployment_id, data_type = data_type)
  message("Listing ", d$deployment_id, " (", d$location_name %||% "", "), ", data_type,
          if (nzchar(name_prefix)) paste0(", names starting '", name_prefix, "'") else "", "...")
  files <- .svc_list_all(svc, base, name_prefix, say = function(n) message("  ", n, " files so far..."))
  t <- data.frame(filename = vapply(files, function(f) f$filename, ""),
                  size = vapply(files, function(f) as.numeric(f$size %||% NA), 0),
                  stored = vapply(files, function(f) f$stored %||% "", ""), stringsAsFactors = FALSE)
  message(nrow(t), " files (", format(round(sum(t$size, na.rm = TRUE) / 1e9, 2), nsmall = 2), " GB)")
  if (!is.null(out)) utils::write.csv(t, out, row.names = FALSE)
  attr(t, "deployment") <- base
  t
}

#' Download files from one of your deployments
#'
#' Downloads files stored for one of your deployments through the UKCEH upload service (no object-store
#' key needed). Files already in `dest` with the right size are skipped, so it's safe to run again.
#'
#' @param deployment deployment ID or part of its site name
#' @param filenames file names to download, e.g. from [cehbio_uploaded_files()] (all of them if `NULL`)
#' @param data_type as in [cehbio_uploaded_files()]
#' @param dest folder to download into
#' @return the paths of the downloaded files, invisibly
#' @export
cehbio_download_files <- function(deployment, filenames = NULL, data_type = "snapshot_images", dest = "downloads") {
  listed <- cehbio_uploaded_files(deployment, data_type)
  base <- attr(listed, "deployment")
  want <- if (is.null(filenames)) listed else listed[listed$filename %in% filenames, , drop = FALSE]
  if (!is.null(filenames) && length(missing <- setdiff(filenames, listed$filename)))
    warning("Not stored for this deployment: ", paste(utils::head(missing, 10), collapse = ", "), call. = FALSE)
  dir.create(dest, showWarnings = FALSE, recursive = TRUE)
  svc <- .service()
  paths <- character()
  for (i in seq_len(nrow(want))) {
    p <- file.path(dest, want$filename[i])
    if (!(file.exists(p) && isTRUE(file.size(p) == want$size[i]))) {
      link <- .retry(function() .svc_post(svc, "download-link/", c(base, list(filename = want$filename[i]))))$url
      h <- curl::new_handle()
      if (.Platform$OS.type == "windows") curl::handle_setopt(h, ssl_options = 2)
      curl::curl_download(link, p, handle = h, quiet = TRUE)
    }
    paths <- c(paths, p)
    if (i %% 50 == 0 || i == nrow(want)) message("  downloaded ", i, "/", nrow(want))
  }
  invisible(paths)
}
