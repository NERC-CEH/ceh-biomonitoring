fake_project <- function() {
  root <- file.path(tempfile("cehbio"), "results")
  data <- file.path(root, "images", "farm", "report", "data")
  dir.create(data, recursive = TRUE)
  utils::write.csv(data.frame(deployment_id = "trap-1", first_night = "2026-05-11", last_night = "2026-05-12",
                              nights_worked = 2, hours_worked = 9, files = 300, files_failed = 1, individuals = 40,
                              taxa = 3), file.path(data, "deployments.csv"), row.names = FALSE)
  utils::write.csv(data.frame(deployment_id = "trap-1", night = c("2026-05-11", "2026-05-12"), hours_worked = c(4, 5),
                              files = c(140, 160), individuals = c(10, 30), individuals_per_hour = c(2.5, 6),
                              in_deployment = c(TRUE, TRUE), temperature_mean_c = c(9.5, 12)),
                   file.path(data, "nights.csv"), row.names = FALSE)
  utils::write.csv(data.frame(deployment_id = "trap-1", kind = c("moth", "moth", "other insect"),
                              taxon = c("Noctua pronuba", "Biston betularia", "Diptera Brachycera"),
                              individuals = c(25, 5, 10), nights = c(2, 1, 2), first_night = "2026-05-11",
                              last_night = "2026-05-12", score_mean = c(0.9, 0.6, NA)),
                   file.path(data, "species.csv"), row.names = FALSE)
  utils::write.csv(data.frame(deployment_id = "trap-1", unit_id = "a", taxon = "Noctua pronuba"),
                   file.path(data, "individuals.csv"), row.names = FALSE)
  jsonlite::write_json(list(pipeline = "images", project = "farm", labels = list(unit = "individual insects"),
                            style = list(main = "#133b64")), file.path(data, "text.json"), auto_unbox = TRUE)
  root
}

test_that("report tables are read, with nights as dates", {
  withr_root <- fake_project()
  old <- options(cehbio.results = withr_root)
  on.exit(options(old))
  d <- read_report_data("images", "farm")
  expect_equal(nrow(d$nights), 2)
  expect_s3_class(d$nights$night, "Date")
  expect_equal(d$text$labels$unit, "individual insects")
  expect_error(read_report_data("bats", "farm"), "cehbio_report_data")
})

test_that("the charts are drawn in the report's colours", {
  skip_if_not_installed("ggplot2")
  old <- options(cehbio.results = fake_project())
  on.exit(options(old))
  d <- read_report_data("images", "farm")
  expect_s3_class(plot_working(d, "trap-1"), "ggplot")
  expect_s3_class(plot_activity(d, "trap-1"), "ggplot")
  expect_s3_class(plot_temperature(d, "trap-1"), "ggplot")
  g <- plot_groups(d, "trap-1")
  expect_setequal(as.character(g$data$label), c("Moths", "Diptera Brachycera"))
  expect_equal(report_style(d)$main, "#133b64")
  withr_opt <- options(cehbio.report_style = list(main = "#123456")); expect_equal(report_style(d)$main, "#123456"); options(withr_opt)
})

test_that("options become command-line flags", {
  expect_equal(cehbio:::.opt("project", "woods"), c("--project", "woods"))
  expect_equal(cehbio:::.opt("here", TRUE), "--here")
  expect_length(cehbio:::.opt("device", NULL), 0)
})

test_that("R drives the Python toolkit", {
  py <- Sys.getenv("CEHBIO_TEST_PYTHON")
  skip_if(!nzchar(py), "set CEHBIO_TEST_PYTHON to a python with the toolkit installed")
  old <- options(cehbio.python = py)
  on.exit(options(old))
  out <- cehbio("pipelines", echo = FALSE)
  expect_true(any(grepl("birds", out)))
  expect_true(nzchar(results_folder()))
})

test_that("apply-list builds the right command", {
  calls <- NULL
  testthat::local_mocked_bindings(cehbio = function(...) { calls <<- unlist(list(...)); invisible(0L) })
  cehbio_apply_list("farm1", "trap-1", "list.csv", action = "reweight")
  expect_equal(calls, c("apply-list", "images", "--project", "farm1", "--deployment", "trap-1",
                        "--species-list", "list.csv", "--action", "reweight"))
})

test_that("a newer version is noticed, checked at most once a day, and quiet when turned off", {
  withr_dir <- tempfile(); dir.create(withr_dir)
  old <- Sys.getenv(c("CEHBIO_CONFIG_DIR", "CEHBIO_NO_UPDATE_CHECK", "SLURM_JOB_ID"), unset = NA)
  on.exit(for (k in names(old)) if (is.na(old[[k]])) Sys.unsetenv(k) else do.call(Sys.setenv, as.list(old[k])))
  Sys.setenv(CEHBIO_CONFIG_DIR = withr_dir); Sys.unsetenv(c("CEHBIO_NO_UPDATE_CHECK", "SLURM_JOB_ID"))
  expect_true(cehbio:::.version_newer("0.10.0", "0.9.9"))
  expect_false(cehbio:::.version_newer("v0.4.0", "0.4.0"))
  n <- 0
  testthat::local_mocked_bindings(.lookup_latest = function(timeout = 3) { n <<- n + 1; "0.4.0" })
  expect_match(cehbio:::.new_version_notice("0.3.2"), "0.4.0.*cehbio_update")
  expect_match(cehbio:::.new_version_notice("0.3.2"), "0.4.0")
  expect_equal(n, 1)                                         # the second time came from the note
  expect_null(cehbio:::.new_version_notice("0.4.0"))
  Sys.setenv(CEHBIO_NO_UPDATE_CHECK = "1")
  expect_null(cehbio:::.new_version_notice("0.3.2"))
})

test_that("cehbio_run passes dates and name filters", {
  calls <- NULL
  testthat::local_mocked_bindings(cehbio = function(...) { calls <<- unlist(list(...)); invisible(0L) })
  cehbio_run("images", project = "p", deployment = "d", from = "2027-06", to = "2027-06-30", only = c("a", "b"))
  expect_true(all(c("--from", "2027-06", "--to", "2027-06-30") %in% calls))
  expect_equal(sum(calls == "--only"), 2)
})

test_that("uploads leave out recordings whose sample rate is the other type", {
  wav <- function(path, rate, extra = raw()) {
    dir.create(dirname(path), recursive = TRUE, showWarnings = FALSE)
    le <- function(x, n) writeBin(as.integer(x), raw(), size = n, endian = "little")
    fmt <- c(le(1, 2), le(1, 2), le(rate, 4), le(rate * 2, 4), le(2, 2), le(16, 2))
    body <- c(charToRaw("WAVE"), extra, charToRaw("fmt "), le(length(fmt), 4), fmt, charToRaw("data"), le(20000, 4))
    writeBin(c(charToRaw("RIFF"), le(length(body) + 20000, 4), body, raw(20000)), path)
  }
  d <- tempfile(); on.exit(unlink(d, recursive = TRUE))
  wav(file.path(d, "audio", "a1.wav"), 48000)
  wav(file.path(d, "audio", "a2.wav"), 48000, c(charToRaw("LIST"), as.raw(c(5, 0, 0, 0)), charToRaw("abcde"), as.raw(0)))
  wav(file.path(d, "ultrasonic", "u1.wav"), 384000)
  writeBin(as.raw(rep(1, 20000)), file.path(d, "audio", "odd.wav"))
  expect_equal(cehbio:::.wav_rate(file.path(d, "audio", "a2.wav")), 48000)
  files <- cehbio:::.find_files(d, "audible_recordings")
  expect_message(kept <- cehbio:::.sort_by_rate(files, "audible_recordings"),
                 "Left out 1 file that looks like ultrasound \\(bat\\) recordings \\(sample rate 384 kHz\\)")
  expect_equal(sort(basename(kept)), c("a1.wav", "a2.wav", "odd.wav"))
  kept <- suppressMessages(cehbio:::.sort_by_rate(files, "ultrasound_recordings"))
  expect_equal(sort(basename(kept)), c("odd.wav", "u1.wav"))
  expect_error(suppressMessages(cehbio:::.sort_by_rate(file.path(d, "ultrasonic", "u1.wav"), "audible_recordings")),
               "None of the recordings")
})
