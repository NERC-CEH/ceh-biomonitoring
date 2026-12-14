"""cehbio: one command for every pipeline.

  cehbio pipelines                         which pipelines exist, and which are installed
  cehbio check                             settings, credentials and object-store access
  cehbio run bats --folder E:/cards/wood-1 --project my-woods --deployment wood-1
                                           list files, split them into parts, send them to the cluster
                                           (or run them here if this machine has no Slurm)
  cehbio run images --deployment dep000123 --from-ukceh
                                           run on files you've uploaded to UKCEH (your upload login)
  cehbio status                            every run, and how far it has got
  cehbio status bats --project my-woods --deployment wood-1 --watch
  cehbio combine bats --project my-woods --deployment wood-1
  cehbio tidy                              move results made before Nov 2026 into the new folders

Settings for a run go in a YAML file (--config) or on the command line (--set key=value).
See `cehbio <command> --help` for details.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")   # hide TensorFlow's start-up chatter
from pathlib import Path

import yaml

from importlib import metadata

from . import __version__, chunks, countries, devices, layout, objectstore, pipelines, progress, runner, slurm
from .settings import USER_SETTINGS, Settings


def _settings(args) -> Settings:
    return Settings.load(profile=getattr(args, "profile", None))


def _device(pipeline, args) -> dict | None:
    if not getattr(args, "device", None):
        return None
    d = devices.get(args.device)
    devices.check_compatible(d, pipeline)
    return d


def config_path(spec: str) -> Path:
    """A settings file: a path, or pkg:<package>/<file> for one shipped in an installed package
    (e.g. a plug-in's tuned settings)."""
    if str(spec).startswith("pkg:"):
        from importlib import resources
        pkg, _, rel = str(spec)[4:].partition("/")
        return Path(str(resources.files(pkg).joinpath(rel)))
    return Path(spec).expanduser()


def _params(pipeline, args, device: dict | None = None) -> dict:
    """pipeline defaults < machine/team settings (pipeline_defaults.<name>) < device < --config < --set"""
    over: dict = dict((_settings(args).get(f"pipeline_defaults.{pipeline.name}") or {}))
    over.update(devices.pipeline_params(device, pipeline.name) if device else {})
    if getattr(args, "config", None):
        cfg = yaml.safe_load(config_path(args.config).read_text(encoding="utf-8")) or {}
        over.update(cfg.get(pipeline.name, cfg))
    for item in getattr(args, "set", None) or []:
        k, _, v = item.partition("=")
        over[k.strip()] = yaml.safe_load(v)
    unknown = sorted(set(over) - set(pipeline.defaults))
    if unknown:
        raise SystemExit(f"Unknown setting(s) for {pipeline.name}: {', '.join(unknown)}. "
                         f"Known: {', '.join(sorted(pipeline.defaults))}")
    return pipeline.params(over)


# ---------------------------------------------------------------------------- commands
def cmd_pipelines(args):
    print(f"ceh-biomonitoring {__version__}\n")
    for name, title, extra, ok, msg in pipelines.available():
        mark = "installed" if ok else f'not installed: run the installer again with {extra}, or in R cehbio_install("{extra}")'
        print(f"  {name:10s} {title}\n  {'':10s} [{mark}]\n")


def cmd_upload(args):
    from . import upload
    upload.run(args, _settings(args))


def cmd_devices(args):
    print("Devices (use with --device):\n")
    for name, d in sorted(devices.available().items()):
        mask = ("  needs a mask per deployment" if d.get("needs_mask") else
                "  ring light found in the photos" if (d.get("params") or {}).get("images", {}).get("ring_light") else "")
        print(f"  {name:12s} {d.get('title', '')}\n  {'':12s} [{d.get('media', '?')}]{mask}\n")


def cmd_check(args):
    s = _settings(args)
    from . import newversion
    print(f"Toolkit version : {newversion.status_line()}")
    print(f"Machine profile : {s.profile}")
    print(f"Settings file   : {USER_SETTINGS} ({'found' if USER_SETTINGS.exists() else 'not there: only needed to change the defaults'})")
    later = "not made yet: it appears the first time you run something"
    print(f"Results folder  : {s.outputs_root}" + ("" if Path(s.outputs_root).exists() else f"  ({later})"))
    if s.get("_old_default"):
        print("  NOTE: this is the old default folder, inside ~/ceh-biomonitoring (where the code often is). "
              "`cehbio tidy` moves it to ~/ceh-biomonitoring-results.")
    print(f"Temporary files : {s.tmp_root}" + ("" if Path(s.tmp_root).exists() else f"  ({later})"))
    print(f"Cluster (Slurm) : {'yes: big jobs are sent to the cluster' if s.get('slurm.enabled') else 'no: runs on this computer'}")
    if s.get("slurm.enabled") and not s.get("slurm.account") and s.get("checks.slurm_account_needed"):
        print(f"  NOTE: set your Slurm account in {USER_SETTINGS}:\n        slurm:\n          account: <your account>")
    temp = s.get("checks.temporary_outputs")
    if temp and temp in str(s.outputs_root):
        print(f"  NOTE: results are going to a temporary area ({temp}), which is cleared after a while. "
              f"Set outputs_root in {USER_SETTINGS}.")
    cred = objectstore.credentials_path(s)
    print(f"Credentials     : {cred}" + ("" if Path(cred).exists() else
                                       "  (not there: only needed for an upload login or object-store key, "
                                       "e.g. the file UKCEH sends you)"))
    ok, msg = objectstore.check_access(s, args.bucket)
    used = bool(args.bucket) or _object_store_set_up(s)
    if ok:
        print(f"Object store    : OK, {msg}")
    elif used:
        print(f"Object store    : PROBLEM: {msg}")
    else:
        print("Object store    : not set up (only needed if your data are in an S3 object store)")
    missing = []
    for name, title, extra, inst, _ in pipelines.available():
        print(f"Pipeline {name:7s}: {'installed' if inst else 'not installed'}")
        if not inst:
            missing.append(extra)
    if missing:
        from .pipelines.base import install_hint
        print(f"\nTo add a pipeline (e.g. {missing[0]}):\n{install_hint(missing[0])}")
    sys.exit(0 if ok or not used else 1)


def _object_store_set_up(s) -> bool:
    """Has this person set up an object-store key (in the credentials file or the environment)?"""
    import json
    import os
    if os.environ.get("AWS_ACCESS_KEY_ID"):
        return True
    try:
        creds = json.loads(objectstore.credentials_path(s).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return bool(creds.get("AWS_ACCESS_KEY_ID") or creds.get("AWS_SECRET_ACCESS_KEY"))


def _where(s, args, need_source: bool = True) -> dict:
    """Country row, a project bucket, or a local folder. Sets args.country to the output folder name.
    status/combine only read results, so with no place given they look at local-folder runs."""
    folder = getattr(args, "folder", None)
    if need_source and getattr(args, "from_ukceh", False):
        from . import fromukceh
        c = fromukceh.place(s, args)
        args.project = getattr(args, "project", None) or c["country_folder"]
        args.country, args.place = c["country_folder"], args.project
        return c
    if not args.country and not args.bucket and not folder:
        if need_source:
            raise SystemExit("Give --folder (files on disk) or --bucket (an object-store bucket).")
        folder = "local"
    if folder or (args.country == "local" and not args.bucket):
        name = args.country or "local"
        c = {"country_name": name, "country_folder": name, "bucket_code": "local"}
    elif args.bucket:
        folder = args.country or args.bucket
        c = {"country_name": folder, "country_folder": folder, "bucket_code": args.bucket}
    else:
        c = countries.get(s, args.country)
    args.country = c["country_folder"]
    args.place = getattr(args, "project", None) or c["country_folder"]
    return c


def _place_args(args, c) -> str:
    """The options that find this run again, for the 'next step' hints."""
    if getattr(args, "project", None):
        return f" --project {args.project}"
    if c.get("bucket_code") == "local":
        return f" --project {args.place}" if args.place != "local" else ""
    if args.bucket:
        return f" --bucket {args.bucket}" + (f" --country {args.country}" if args.country != args.bucket else "")
    return f" --country {args.country}"


def list_local(folder: Path, extensions, max_files=None) -> list[str]:
    exts = {e.lower() for e in extensions}
    files = sorted(str(p.resolve()) for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in exts)
    return files[:max_files] if max_files else files


def _list_keys(s, p, deployment, args, c, exts, max_files=None, device=None) -> tuple[list[str], str, dict]:
    """Every file of the deployment (or the first max_files): keys, data type, where they came from."""
    where = {}
    if getattr(args, "folder", None):
        folder = Path(args.folder)
        if not folder.is_dir():
            raise SystemExit(f"Folder not found: {folder}")
        print(f"Listing {folder} ...", flush=True)
        keys = list_local(folder, exts, max_files)
        data_type, where["source"], where["folder"] = "local", "local", str(folder.resolve())
        if not keys:
            raise SystemExit(f"No {', '.join(exts)} files in {folder}")
        return keys, data_type, where
    data_type = args.data_type or (device or {}).get("data_type") or p.data_type
    if c.get("bucket_code") == "ukceh":
        from . import fromukceh
        b = fromukceh.base(c, deployment, data_type)
        keys = fromukceh.list_keys(s, b, exts, max_files)
        if not keys:
            raise SystemExit(f"No {', '.join(exts)} files stored for {deployment} ({data_type}) on the UKCEH store. "
                             f"`cehbio uploaded --deployment {deployment}` lists what is there; --data-type picks another type.")
        return keys, data_type, {"source": "ukceh", "ukceh": b}
    prefix = f"{deployment}/{data_type}/"
    print(f"Listing s3://{c['bucket_code']}/{prefix} ...", flush=True)
    keys = objectstore.list_keys(objectstore.client(s), c["bucket_code"], prefix, exts, max_keys=max_files,
                                 progress=lambda d: print(f"  {d['matching_keys']} files found", flush=True))
    if not keys:
        raise SystemExit(f"No {', '.join(exts)} files under s3://{c['bucket_code']}/{prefix}")
    return keys, data_type, where


def _listed_keys(paths, key_field: str) -> set[str]:
    out: set[str] = set()
    for f in paths:
        try:
            out.update(json.loads(Path(f).read_text(encoding="utf-8")).get(key_field) or [])
        except (OSError, ValueError):
            pass
    return out


def _manifest(rp) -> dict:
    try:
        return json.loads(rp.manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _set_test_aside(rp, n: int) -> Path:
    """A full run after a --max-files test: move the test's list and parts aside, so every file is listed."""
    import shutil
    from datetime import datetime
    dest = rp.working / f"test_run_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    dest.mkdir(parents=True, exist_ok=True)
    for d in (rp.file_lists, rp.chunks):
        if d.exists():
            shutil.move(str(d), str(dest / d.name))
    (rp.root / f"{rp.root.name}_qa.json").unlink(missing_ok=True)
    print(f"The earlier run was a test on {n} file{'s' if n != 1 else ''}: it is kept in {dest}, and every file is listed now.",
          flush=True)
    return dest


def _check_earlier_list(s, p, deployment, args, c, device, rp, existing) -> None:
    """Running again: say if the earlier list was for other dates or files, or misses files added since."""
    from . import selection
    man = _manifest(rp)
    rec = man.get("selection") or {}
    before, now = selection.Selection.from_record(rec), selection.Selection.from_args(args)
    new_project = (f"To run on other files, give this run a new --project (e.g. --project <name>-2), "
                   f"or delete {rp.file_lists} to list the files again (only if nothing in it has run).")
    if (now or args.max_files) and not before.same_as(now):
        print(f"NOTE: this deployment's files were listed before"
              f"{' (' + before.describe(p.name) + ')' if before else ''}; that list is used, not "
              f"{now.describe(p.name) or 'this one'}. {new_project}", flush=True)
        return
    if getattr(args, "no_new_check", False) or rec.get("max_files"):
        return
    exts = tuple(device.get("extensions") or p.extensions) if device else p.extensions
    try:
        keys, _, _ = _list_keys(s, p, deployment, args, c, exts, device=device)
    except SystemExit:
        return
    if before:
        keys, _ = before.apply(keys, p.name, device, man.get("timestamp_pattern"))
    new = sorted(set(keys) - _listed_keys(existing, p.key_field))
    if not new:
        print("No files added since this deployment was listed.", flush=True)
        return
    when = str(man.get("created_at", ""))[:10]
    days = [d for d in (selection.file_day(k, p.name, device, man.get("timestamp_pattern")) for k in new) if d]
    listed_days = [d for d in (selection.file_day(k, p.name, device, man.get("timestamp_pattern"))
                               for k in sorted(_listed_keys(existing, p.key_field))[-2000:]) if d]
    msg = (f"WARNING: {len(new):,} file{'s have' if len(new) != 1 else ' has'} been added since this deployment was listed"
           f"{' on ' + when if when else ''} (e.g. {Path(new[0]).name}). This run doesn't include them: "
           f"it carries on with the earlier list.")
    if days and listed_days and min(days) > max(listed_days):
        msg += (f" They are all from {min(days)} on, so to run on them: the same command with a new --project and "
                f"--from {min(days)}.")
    else:
        msg += " To run on them, use a new --project (with --from and --to for the dates you want)."
    print(msg, flush=True)


def _make_keys(s, p, place, deployment, args, c, device=None) -> list[Path]:
    from . import selection
    rp = runner.paths(s, p, place, deployment)
    existing = sorted(f for f in rp.file_lists.glob("*.json") if f.name != "manifest.json")
    test = (_manifest(rp).get("selection") or {}).get("max_files") if existing else None
    if test and (not args.max_files or args.max_files > test):
        _set_test_aside(rp, test)
        existing = []
    if existing:
        print(f"Carrying on with the {len(existing)} parts already listed in {rp.file_lists}")
        _check_earlier_list(s, p, deployment, args, c, device, rp, existing)
        return existing
    exts = tuple(device.get("extensions") or p.extensions) if device else p.extensions
    extra = {"device": device["name"]} if device else {}
    if getattr(args, "project", None):
        extra["project"] = args.project
    if getattr(args, "timestamp_pattern", None):
        extra["timestamp_pattern"] = args.timestamp_pattern
    sel = selection.Selection.from_args(args)
    keys, data_type, where = _list_keys(s, p, deployment, args, c, exts, None if sel else args.max_files, device)
    extra.update(where)
    if sel:
        keys, n = sel.apply(keys, p.name, device, extra.get("timestamp_pattern"))
        if not keys:
            raise SystemExit(selection.nothing_kept(sel, n, p.name))
        print(selection.report(sel, n, p.name), flush=True)
        if args.max_files:
            keys = keys[:args.max_files]
    sample = None
    if device or extra.get("timestamp_pattern"):
        sample = devices.parse_filename(keys[0], device, extra.get("timestamp_pattern"))
        if sample["file_datetime"]:
            print(f"Date/time from file names, e.g. {Path(keys[0]).name} -> {sample['file_datetime']}"
                  + (f" (device {sample['device_serial']})" if sample["device_serial"] else ""))
        else:
            print(f"WARNING: could not read a date/time from {Path(keys[0]).name}. "
                  f"Give the pattern with --timestamp-pattern, e.g. \"SERIAL-YYYYMMDDThhmmss\".")
    per = args.files_per_chunk or p.files_per_chunk or s.get("chunking.files_per_chunk", 100)
    groups = p.group_files(keys, device, extra.get("timestamp_pattern"))
    paths = chunks.write_chunks(rp.file_lists, c, deployment, keys, per, p.key_field, data_type, extra,
                                groups=groups, manifest=rp.manifest)
    try:                                   # what was asked for, so running again can tell what changed
        man = json.loads(rp.manifest.read_text(encoding="utf-8"))
        man["selection"] = {**sel.record(), "max_files": args.max_files}
        man["timestamp_pattern"] = extra.get("timestamp_pattern")
        rp.manifest.write_text(json.dumps(man, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass
    print(f"{len(keys)} files -> {len(paths)} parts" + (f" ({len(groups)} nights, never split)" if groups else ""))
    return paths


SETTINGS_THAT_DONT_CHANGE_RESULTS = {"batch_size", "device"}


def _same_settings_as_before(rp, params: dict) -> None:
    """Stop before a rerun mixes settings: finished parts are kept as they are, so running again with
    different settings would leave some parts made one way and the rest (and the combined results) another."""
    done = [f for f in rp.chunks.glob("*_summary.json")
            if json.loads(f.read_text(encoding="utf-8")).get("status") == "complete"] if rp.chunks.is_dir() else []
    if not done or not rp.params.exists():
        return
    try:
        before = json.loads(rp.params.read_text(encoding="utf-8")).get("params") or {}
    except (OSError, ValueError):
        return
    ignore = set(SETTINGS_THAT_DONT_CHANGE_RESULTS)
    if not before.get("save_outlines") and not params.get("save_outlines"):
        ignore.add("pixels_per_mm")          # the scale only sizes outlines: no outlines, no difference
    changed = {k: (before[k], params.get(k)) for k in before
               if k in params and k not in ignore and before[k] != params.get(k)}
    if not changed:
        return
    lines = "\n".join(f"  {k}: {old!r} before, {new!r} now" for k, (old, new) in changed.items())
    again = " ".join(f"--set {k}={'' if old is None else old}" for k, (old, _) in changed.items())
    raise SystemExit(
        f"This deployment already has {len(done)} finished part{'s' if len(done) != 1 else ''}, made with "
        f"different settings:\n{lines}\n\nRunning now would mix the two: finished parts are kept as they are, and "
        f"the rest (and the combined results) would use the new settings. Either:\n"
        f"  - run with the same settings as before:  {again}\n"
        f"  - or start again with the new settings: add --redo (every part runs again)\n"
        f"To change only the species list on finished moth results: cehbio apply-list.")


def cmd_run(args):
    s = _settings(args)
    p = pipelines.get(args.pipeline)
    p.check_installed()
    device = _device(p, args)
    params = _params(p, args, device)
    c = _where(s, args)
    place, dep = args.place, args.deployment
    rp = runner.paths(s, p, place, dep)
    if rp.legacy:
        print(f"(This run is in the old folder layout, {rp.root}. `cehbio tidy` moves it.)")
    layout.readme_top(s)
    if not getattr(args, "redo", False):
        _same_settings_as_before(rp, params)
    if getattr(args, "redo", False):
        cleared = 0
        for f in rp.chunks.glob("*_summary.json"):
            f.unlink()
            cleared += 1
        (rp.root / f"{rp.root.name}_qa.json").unlink(missing_ok=True)
        print(f"Redoing every part ({cleared} earlier part{'s' if cleared != 1 else ''} will run again).")
    paths = _make_keys(s, p, place, dep, args, c, device)
    runner.save_run_params(s, p, place, dep, params)
    if not rp.legacy:
        layout.readme_run(rp, p.name, place, dep)
    where = _place_args(args, c)
    print("Settings:", json.dumps(params))
    print(f"Results folder: {rp.root}")
    if not s.get("slurm.enabled") or args.here:
        print(f"Running {len(paths)} parts on this machine, one after another. "
              f"If it stops, run the same command again: finished parts are kept.\n")
        for i, chunk in enumerate(paths, 1):
            runner.run_chunk(s, p, chunk, params, keep_temp=args.keep_temp)
            print(f"[{i}/{len(paths)}] " + progress.summary_line(progress.run_progress(rp, check_slurm=False)),
                  flush=True)
        _finished(runner.combine(s, p, place, dep), rp, dep)
        return
    gpu = True if args.gpu else False if args.cpu else None
    script = slurm.write_job(s, p, place, dep, paths, rp.jobs, use_gpu=gpu, params=params)
    if args.dry_run:
        print(f"Job script written (not submitted): {script}\n")
        print(script.read_text())
        return
    job = slurm.submit(script)
    record = {"job_id": job, "submitted_at": chunks.now_utc(), "n_tasks": len(paths), "script": str(script),
              "logs": str(rp.jobs / "logs")}
    if not args.no_auto_combine:
        argv = ["combine", p.name, "--deployment", dep, *where.split()]
        cscript = slurm.write_command_job(s, f"combine_{p.name}_{dep}", argv, rp.jobs,
                                          mem=(s.get("slurm") or {}).get("combine_mem") or None)
        record["combine_job_id"] = slurm.submit(cscript, after=job)
    chunks.write_json(rp.jobs / "job.json", record)
    progress.write_progress_file(rp, p.name, place, dep, where)
    print(f"Sent to the cluster as job {job}: {len(paths)} parts, up to "
          f"{(s.get('slurm') or {}).get('max_parallel', 25)} at a time.")
    if record.get("combine_job_id"):
        print("The results are joined automatically when the last part finishes.")
    print(f"\nHow far has it got?   cehbio status {p.name}{where} --deployment {dep}   (add --watch to follow it)")
    print(f"Or open               {rp.progress_file}")
    if args.no_auto_combine:
        print(f"When it has finished: cehbio combine {p.name}{where} --deployment {dep}")


def _finished(qa: dict, rp, dep: str) -> None:
    failed = qa.get("files_by_status", {}).get("failed", 0)
    total = qa.get("files_expected", 0)
    if total and failed >= total:
        print(f"\nFAILED: every one of the {total:,} files failed, so there are no results. The 'error' column of "
              f"{dep}_files.csv (in {rp.root}) says why. Fix that, then run the same command again with --redo.")
        return
    print(f"\n{'Finished' if qa.get('complete') else 'NOT finished'}: {qa.get('files_expected', 0):,} files, "
          f"{qa.get('n_detections', 0):,} detections"
          + (f"; {failed:,} files couldn't be read (they're listed in {dep}_files.csv)" if failed else ""))
    print(f"Results: {rp.root}")
    if not qa.get("complete"):
        print(f"{len(qa['chunks_missing'])} parts are missing. Run the same `cehbio run` command again to finish them.")


def cmd_run_chunk(args):
    s = _settings(args)
    p = pipelines.get(args.pipeline)
    runner.run_chunk(s, p, Path(args.chunk_json), keep_temp=args.keep_temp, force=args.force)


BUSY = ("running", "waiting", "finished: joining")


def _status_once(s, args) -> bool:
    """Print the status. True when nothing shown is still going (so --watch can stop)."""
    runs = layout.all_runs(s.outputs_root)
    if args.pipeline:
        runs = [r for r in runs if r[0] == args.pipeline]
    want = args.project or args.country or args.bucket
    if want:
        runs = [r for r in runs if r[1] == want]
    if args.deployment:
        runs = [r for r in runs if r[2] == args.deployment]
        if not runs:
            print(f"No run called {args.deployment} in {s.outputs_root}. `cehbio status` lists every run.")
            return True
        if len(runs) == 1:
            pipe, place, dep, rp = runs[0]
            info = progress.run_progress(rp)
            print(progress.describe(rp, pipe, place, dep, info, f" --project {place}"))
            return not info["state"].startswith(BUSY)
    busy = False
    if not runs:
        print(f"No runs yet in {s.outputs_root}")
    else:
        print(f"Runs in {s.outputs_root}\n")
        names = [f"{r[0]} / {r[1]} / {r[2]}" for r in runs]
        w = max(map(len, names))
        for name, (pipe, place, dep, rp) in zip(names, runs):
            info = progress.run_progress(rp)
            busy |= info["state"].startswith(BUSY)
            print(f"  {name:{w}s}  {progress.summary_line(info)}" + ("   (old layout)" if rp.legacy else ""))
        print("\nOne run in detail: cehbio status <pipeline> --project <project> --deployment <deployment>")
    jobs = progress.other_jobs(s)
    if jobs:
        print("\nOther jobs (last 14 days):")
        for j in jobs:
            busy |= j["state"].startswith(BUSY)
            print(f"  job {j['job_id']:>9s}  {j['what']:50s} {j['state']}\n  {'':13s} logs: {j['logs']}")
    return not busy


def cmd_status(args):
    import time
    s = _settings(args)
    if not args.watch:
        _status_once(s, args)
        return
    try:
        while True:
            print("\033[2J\033[H", end="")            # clear the screen
            done = _status_once(s, args)
            if done:
                print("\nNothing left running.")
                return
            print(f"\n(Checking every {args.watch} s. Ctrl+C stops watching; the jobs carry on.)")
            time.sleep(args.watch)
    except KeyboardInterrupt:
        print()


def cmd_combine(args):
    s = _settings(args)
    _where(s, args, need_source=False)
    p = pipelines.get(args.pipeline)
    qa = runner.combine(s, p, args.place, args.deployment)
    _finished(qa, runner.paths(s, p, args.place, args.deployment), args.deployment)


def cmd_apply_list(args):
    """Apply a species list (or none) to a finished moth run, without running the models again."""
    from .species_lists import keep_unlikely
    s = _settings(args)
    _where(s, args, need_source=False)
    p = pipelines.get(args.pipeline)
    if p.name != "images":
        raise SystemExit("apply-list works on moth photo runs (images). For birds and bats, the species list is "
                         "applied to the results as they are: run again with --set species_list=<file>.")
    rp = runner.paths(s, p, args.place, args.deployment)
    saved = runner.load_run_params(s, p, args.place, args.deployment)
    over = {k: v for k, v in (("species_list_action", args.action), ("species_list_weights", args.weights),
                              ("species_list_unlikely", args.unlikely), ("species_sure_score", args.sure_score))
            if v is not None}
    params = {**saved, **over}
    lst = None if str(args.species_list).lower() == "none" else args.species_list
    if lst and not Path(lst).exists():
        raise SystemExit(f"Can't find the species list {lst}")
    from .pipelines.images import relist
    from .pipelines.images import species as SP
    action, weights = SP.list_settings(params)
    report = SP.Hierarchy.for_run(params) if SP.approach(params) == "hierarchical" else None
    note = relist.apply(rp.root, args.deployment, lst, action, weights,
                        keep_unlikely(params), params.get("species_sure_score"), report=report)
    how = ("no list: the model's own guesses" if not lst else
           f"{Path(lst).name}, " + ("reweighted " + "/".join(f"{w:g}" for w in note["weights"])
                                    if note["action"] == "reweight" else "only species on the list"))
    print(f"Species list applied to {args.deployment} ({how}): {note['crops']:,} insects, {note['tracks']:,} tracks.\n"
          f"Updated in {rp.root}: the species columns of {args.deployment}_analysis_ready.parquet, "
          f"_tracks.parquet and _detections, and a note in {args.deployment}_qa.json. "
          f"Run it again with another list (or 'none') at any time.")


def cmd_benchmark(args):
    """cehbio benchmark images: score the species step on expert-labelled crops."""
    from . import modelstore
    from .pipelines.images import benchmark, model_list, no_compiler_fallback, species_model_name
    from .pipelines.images import species as SP
    no_compiler_fallback()
    p = pipelines.get(args.pipeline)
    params = _params(p, args)
    s = _settings(args)
    ml = model_list()
    name = species_model_name(params, ml)
    if not name:
        raise SystemExit("No species model: give --set region=... (or species_approach=hierarchical).")
    entry = ml["models"][name]
    dev = params.get("device", "auto")
    if dev == "auto":
        import torch
        dev = "cuda" if torch.cuda.is_available() else "cpu"
    get = lambda m, part: modelstore.fetch(s, ml, m, part)  # noqa: E731
    model = SP.load(name, entry, get, dev, params, modelstore.cache_dir(s))
    benchmark.run(Path(args.labels), Path(args.out), params, model, root=Path(args.root) if args.root else None,
                  batch_size=args.batch_size)


def cmd_pack(args):
    """cehbio pack build / info."""
    from .pipelines.images import packs
    if args.pack_command == "info":
        if not args.pack:
            found = packs.installed()
            print("Installed country packs:" if found else "No country packs are installed (make one with "
                  "`cehbio pack build`).")
            for name, folder in sorted(found.items()):
                print(f"  {name:12s} {folder}")
            return
        pack = packs.load(packs.find(args.pack))
        m = pack.meta
        print(f"{m.get('title', pack.name)}  ({pack.folder})")
        sm = m.get("species_model", {})
        print(f"  made {m.get('made')} by {m.get('made_by') or '?'}, with {sm.get('name')} "
              f"(extra views: {sm.get('extra_views', 'none')})")
        print(f"  {m.get('photos', 0):,} expert-checked photos; {m.get('labels', {}).get('species', 0)} species or "
              f"morphospecies; by rank: {m.get('labels', {}).get('by_rank')}")
        print(f"  new species? cut-off {m.get('new_species', {}).get('cutoff')}; model share "
              f"{pack.setting('model_share')}; species missing from the report levels: {m.get('unlisted_level')}")
        print(f"  species list: {m.get('species_list') or 'none'}; report levels: {m.get('report_levels') or 'none'}")
        if pack.groups:
            groups = sorted(set(pack.groups.values()))
            print(f"  look-alike groups ({len(groups)}; used with --set look_alikes=yes):")
            for g in groups:
                print(f"    {g}")
        return
    from . import modelstore
    from .pipelines.images import latest, model_list, no_compiler_fallback
    from .pipelines.images import species as SP
    no_compiler_fallback()
    s = _settings(args)
    ml = model_list()
    name = args.species_model or latest("species", "global", ml)
    if name not in ml["models"]:
        raise SystemExit(f"Unknown species model '{name}'. See: cehbio models")
    entry = ml["models"][name]
    dev = args.device
    if dev == "auto":
        import torch
        dev = "cuda" if torch.cuda.is_available() else "cpu"
    params = {"species_extra_views": args.extra_views}
    get = lambda m, part: modelstore.fetch(s, ml, m, part)  # noqa: E731
    model = SP.load(name, entry, get, dev, params, modelstore.cache_dir(s))
    print(f"Making the country pack '{args.name}' with {name} (extra views {args.extra_views}) ...", flush=True)
    meta = packs.build(Path(args.labels), Path(args.out), model, entry, args.name, title=args.title,
                       species_list=Path(args.species_list) if args.species_list else None,
                       report_levels=args.report_levels,
                       unlisted_level=args.unlisted_level, made_by=args.made_by,
                       root=Path(args.root) if args.root else None, settings={"model_share": args.model_share},
                       cache=Path(args.cache) if args.cache else None)
    print(f"Done: {args.out} ({meta['photos']:,} photos, {meta['labels']['species']} species or morphospecies).\n"
          f"Use it with:  --set species_approach=hierarchical --set country_pack={args.out}")


def cmd_models(args):
    from . import modelstore
    from .pipelines.images import MODEL_LIST, NOTICE, latest
    ml = modelstore.load_list(MODEL_LIST)
    s = _settings(args)
    print(NOTICE)
    print("* = newest: used unless you choose another. Keep up to date with: cehbio update")
    print()
    newest = {latest(st, models=ml) for st in ("detector", "binary", "order")}
    newest |= {latest("species", m["region"], ml) for m in ml["models"].values() if m.get("stage") == "species"}
    titles = {"detector": "Finding insects", "binary": "Moth or not", "order": "Order",
              "species": "Species (a country's model: --set region=...; the global model: "
                         "--set species_approach=hierarchical)"}
    for stage, title in titles.items():
        print(title)
        for name, m in ml["models"].items():
            if m.get("stage") != stage:
                continue
            w = (m.get("files") or {}).get("weights")
            if w:
                here = (modelstore.cache_dir(s) / (w.get("asset") or w["name"])).exists() or any(
                    modelstore._local_index(d).get(w["name"]) for d in modelstore.search_dirs(s))
            else:                                    # fetched by its own package (e.g. MAMBO, from Hugging Face)
                here = any((modelstore.cache_dir(s) / "huggingface").glob("models--*"))
            region = f"region={m['region']:<13}" if m.get("region") else " " * 20
            print(f" {'*' if name in newest else ' '} {name:30s} {region} {str(m.get('released', '')):10s} "
                  f"{m.get('licence', '')[:30]:30s} {'(on this machine)' if here else ''}")
        print()


# ---------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--profile", help="machine profile, e.g. local, or a cluster's from a plug-in (default: detected)")

    dep = argparse.ArgumentParser(add_help=False)
    dep.add_argument("pipeline", help="e.g. birds, bats")
    dep.add_argument("--country", help="country (needs a country table from a plug-in)")
    dep.add_argument("--bucket", help="an object-store bucket")
    dep.add_argument("--folder", help="files on disk instead of the object store (originals are never changed)")
    dep.add_argument("--project", help="the folder the results go in, e.g. my-woods-2026 (default: the bucket "
                                       "or country, or 'local' for files on disk)")
    dep.add_argument("--deployment", required=True, help="deployment ID, e.g. dep000081")

    ap =argparse.ArgumentParser(prog="cehbio", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("pipelines", parents=[common], help="list pipelines").set_defaults(func=cmd_pipelines)

    c = sub.add_parser("check", parents=[common], help="check settings, credentials and object store")
    c.add_argument("--bucket", help="also check this bucket, e.g. gbr")
    c.set_defaults(func=cmd_check)

    sub.add_parser("devices", parents=[common], help="list device profiles").set_defaults(func=cmd_devices)

    u = sub.add_parser("upload", parents=[common], help="upload recordings/images to UKCEH (asks step by step)",
                       description="Upload files to UKCEH through the UKCEH upload service. With no options it asks "
                                   "each question; give options to run unattended. Run again to resume.")
    u.add_argument("--folder", help="folder with the files, e.g. the SD card")
    u.add_argument("--country", help="country as listed by the service, or Test")
    u.add_argument("--deployment", help='deployment as "<location> - <camera id>" (part of it is enough)')
    u.add_argument("--data-type", help="snapshot_images, audible_recordings, ultrasound_recordings, ...")
    u.add_argument("--name", help="your full name")
    u.add_argument("--test", action="store_true", help="upload 10 random files only")
    u.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    u.add_argument("--skip-remote-check", action="store_true",
                   help="don't check what's already on the UKCEH store first (this computer's upload log still is)")
    u.add_argument("--any-sample-rate", action="store_true",
                   help="upload every .wav file, without leaving out ones whose sample rate looks like the other "
                        "type (up to 96 kHz = audible, higher = ultrasound)")
    u.add_argument("--parallel", type=int, default=8, help="files at once (default 8; 2 on a patchy connection)")
    u.add_argument("--log-dir", help="where to keep the upload log (default: <outputs>/upload_logs)")
    u.set_defaults(func=cmd_upload)

    from .uploaded import add_command as _add_uploaded
    _add_uploaded(sub, common)
    from .specieslist import add_command as _add_species_list
    _add_species_list(sub, common)

    r = sub.add_parser("run", parents=[common, dep], help="run a pipeline on a deployment")
    r.add_argument("--device", help="recorder, e.g. audiomoth, song-meter (see `cehbio devices`)")
    r.add_argument("--timestamp-pattern", metavar="PATTERN",
                   help='how dates appear in file names, e.g. "SERIAL-YYYYMMDDThhmmss" or "*_YYYYMMDD_hhmmss" '
                        "(YYYY MM DD hh mm ss = date/time, SERIAL = device ID, * = anything)")
    r.add_argument("--config", help="YAML file of settings for this pipeline")
    r.add_argument("--set", action="append", metavar="KEY=VALUE", help="one setting, e.g. --set model=perch")
    r.add_argument("--files-per-chunk", type=int)
    r.add_argument("--max-files", type=int, help="only the first N files (for testing)")
    r.add_argument("--from", dest="date_from", metavar="DATE",
                   help="only files from this date on, from their names: YYYY-MM-DD, YYYY-MM or YYYY "
                        "(photos and bats: by night, so photos before noon count as the night before)")
    r.add_argument("--to", dest="date_to", metavar="DATE", help="only files up to this date (as --from)")
    r.add_argument("--only", action="append", metavar="TEXT",
                   help="only files whose path contains TEXT (any case), or whose name matches a pattern with * "
                        "(e.g. \"2027*\"); give it more than once for any of several")
    r.add_argument("--no-new-check", action="store_true",
                   help="running again: don't look for files added since the deployment was listed")
    r.add_argument("--data-type", help="object-store folder, if not the pipeline's usual one")
    r.add_argument("--from-ukceh", action="store_true",
                   help="run on files you've already uploaded to UKCEH, fetched a batch at a time with your upload "
                        "login (no object-store key needed; results go in --project, default the country)")
    r.add_argument("--here", action="store_true", help="run on this machine even if Slurm is available")
    r.add_argument("--dry-run", action="store_true", help="write the Slurm script but don't submit it")
    r.add_argument("--gpu", action="store_true", help="force a GPU job")
    r.add_argument("--cpu", action="store_true", help="force a CPU job")
    r.add_argument("--redo", action="store_true",
                   help="run every part again, even ones already finished (e.g. after every file failed)")
    r.add_argument("--keep-temp", action="store_true", help="keep downloaded files (debugging)")
    r.add_argument("--no-auto-combine", action="store_true",
                   help="on a cluster: don't join the results automatically when the last part finishes")
    r.set_defaults(func=cmd_run)

    rc = sub.add_parser("run-chunk", parents=[common], help="run one chunk (used inside Slurm jobs)")
    rc.add_argument("pipeline")
    rc.add_argument("--chunk-json", required=True)
    rc.add_argument("--force", action="store_true", help="redo even if already complete")
    rc.add_argument("--keep-temp", action="store_true")
    rc.set_defaults(func=cmd_run_chunk)

    mo = sub.add_parser("models", parents=[common], help="list image models (detector, moth/non-moth, order, species)")
    mo.set_defaults(func=cmd_models)

    up = sub.add_parser("update", parents=[common], help="get the newest code, packages and models for every pipeline")
    up.add_argument("--no-pull", action="store_true", help="don't git pull, just upgrade packages and models")
    up.add_argument("--no-models", action="store_true", help="don't fetch models now (they download when first used)")
    up.set_defaults(func=lambda a: __import__("ceh_biomonitoring.update", fromlist=["update"]).update(
        pull=not a.no_pull, fetch_models=not a.no_models))
    sub.add_parser("versions", parents=[common], help="package and model versions in use").set_defaults(
        func=lambda a: __import__("ceh_biomonitoring.update", fromlist=["show_versions"]).show_versions())

    from .pipelines.images.masktool import add_command as _add_mask
    _add_mask(sub, common)

    from .sites import add_command as _add_deployments
    _add_deployments(sub, common)

    from .examples import add_command as _add_examples
    _add_examples(sub, common)

    from .validation import add_command as _add_validate
    _add_validate(sub, common)

    st = sub.add_parser("status", parents=[common], help="how far your runs have got (all of them, or one)",
                        description="With nothing else: every run and how far it has got. Name a pipeline, "
                                    "project or deployment to narrow it down; one deployment shows the details.")
    st.add_argument("pipeline", nargs="?", help="only this pipeline, e.g. bats")
    st.add_argument("--project", help="only this project folder")
    st.add_argument("--bucket", help="only runs from this bucket")
    st.add_argument("--country", help="only runs for this country")
    st.add_argument("--deployment", help="one deployment, in detail")
    st.add_argument("--watch", nargs="?", type=int, const=60, metavar="SECONDS",
                    help="keep checking (every 60 s, or as given) until nothing is running")
    st.set_defaults(func=cmd_status)
    from .tidy import add_command as _add_tidy
    _add_tidy(sub, common)
    from .clockcheck import add_command as _add_clock
    _add_clock(sub, common)
    from .reporting.data import add_command as _add_report_data
    _add_report_data(sub, common)
    from .reporting.copernicus import add_command as _add_weather_setup
    _add_weather_setup(sub, common)
    from .videos.night import add_command as _add_video
    _add_video(sub, common)
    from .videos.soundscape import add_command as _add_soundscape
    _add_soundscape(sub, common)
    from .pipelines.images.trackreview import add_command as _add_tracks
    _add_tracks(sub, common)
    from .reporting.html import add_command as _add_report
    _add_report(sub, common)
    sub.add_parser("combine", parents=[common, dep], help="merge chunk outputs + QA").set_defaults(func=cmd_combine)
    al = sub.add_parser("apply-list", parents=[common, dep],
                        help="moths: change the species list of a finished run, without running the models again",
                        description="Applies a species list (or 'none') to the guesses a moth run kept for every "
                                    "insect, and rewrites the species columns of its results. The models aren't run "
                                    "again, so it takes seconds. If you combine the run again later, apply the list "
                                    "again too.")
    al.add_argument("--species-list", required=True, help="CSV with a 'species' column (and optionally month and "
                    "likelihood), or 'none' for the model's own guesses")
    al.add_argument("--action", choices=["remove", "reweight"], help="remove: only species on the list; reweight: "
                    "every species, scores weighted by the list (default: as the run was set)")
    al.add_argument("--weights", help="reweight: expected that month, on the list, not on the list (default 1,0.5,0.1; "
                    "1,0.5,0.01 for hierarchical runs)")
    al.add_argument("--unlikely", choices=["flag", "remove"], help="species the list marks unlikely that month")
    al.add_argument("--sure-score", type=float, help="adds species_sure / track_species_sure at this score (one you chose from expert checks)")
    al.set_defaults(func=cmd_apply_list)

    pk = sub.add_parser("pack", parents=[common],
                        help="moths: make or look at a country pack (reference bank of expert-checked photos)",
                        description="A country pack adds what a country's experts know to the hierarchical approach "
                                    "(--set species_approach=hierarchical): a reference bank of expert-checked crops, "
                                    "a 'new species?' check and, optionally, a species list and report levels. "
                                    "See docs/images.md.")
    pk_sub = pk.add_subparsers(dest="pack_command", required=True)
    pb = pk_sub.add_parser("build", help="make a pack from expert labels",
                           description="Runs the species model on every labelled crop (its fingerprints make the "
                                       "bank) and sets the 'new species?' cut-off by testing the bank on nights it "
                                       "hasn't seen. The labels file needs: label (scientific name or "
                                       "morphospecies), rank (species, morphospecies, genus, family, order or "
                                       "'not insect'), and crop_path (a crop image) or image_path + x_min, y_min, "
                                       "x_max, y_max. Optional: genus, family, site, night.")
    pb.add_argument("labels", help="CSV of expert labels, one row per crop")
    pb.add_argument("--name", required=True, help="the pack's name, e.g. the region it is for (uk)")
    pb.add_argument("--out", required=True, help="folder to write the pack to")
    pb.add_argument("--title", default="", help="a longer description")
    pb.add_argument("--species-model", default="", help="default: the global model (as the hierarchical approach uses)")
    pb.add_argument("--extra-views", choices=["on", "off"], default="on",
                    help="must match how the pack will be used (species_extra_views); default on")
    pb.add_argument("--species-list", help="the country's species list, used when a run gives none")
    pb.add_argument("--report-levels", default="auto", help="auto (default: worked out from the labels, with "
                    "reasons), none, or your own CSV: name, level (species, genus, family, moth), why")
    pb.add_argument("--unlisted-level", default="genus", choices=["species", "genus", "family", "moth"],
                    help="how far to name species with no expert-checked photos in the pack (default genus)")
    pb.add_argument("--model-share", type=float, default=0.25, help="how much the model's scores count against "
                    "the bank's votes (default 0.25)")
    pb.add_argument("--made-by", default="", help="who made it (recorded in pack.yml)")
    pb.add_argument("--root", help="folder the crop/image paths are relative to (default: the labels file's folder)")
    pb.add_argument("--device", default="auto", help="auto, cpu or cuda")
    pb.add_argument("--cache", help="a file to keep the model's results in: making the pack again from the same "
                    "labels (e.g. with other settings) then takes minutes, not hours")
    pi = pk_sub.add_parser("info", help="what a pack is and what made it")
    pi.add_argument("pack", nargs="?", default="", help="a pack name or folder (default: list the installed packs)")
    pk.set_defaults(func=cmd_pack)

    bm = sub.add_parser("benchmark", parents=[common],
                        help="moths: how well the species step names expert-checked crops",
                        description="Runs the species step on crops experts have named, without and with your "
                                    "species list, and (for --set species_approach=hierarchical) how far each name "
                                    "went and how often it was right. The labels file is the one `cehbio pack build` "
                                    "reads. Test only on photos the model and any country pack haven't seen.")
    bm.add_argument("pipeline", choices=["images"])
    bm.add_argument("labels", help="CSV of expert labels, one row per crop (label, rank, crop_path ...)")
    bm.add_argument("--out", required=True, help="folder for summary.csv and crops.csv")
    bm.add_argument("--set", action="append", metavar="NAME=VALUE",
                    help="settings as for `cehbio run images`, e.g. region=uk, species_list=..., "
                         "species_approach=hierarchical, species_extra_views=off, country_pack=none")
    bm.add_argument("--config", help="a settings file, as for cehbio run")
    bm.add_argument("--root", help="folder the crop/image paths are relative to (default: the labels file's folder)")
    bm.add_argument("--batch-size", type=int, default=32)
    bm.set_defaults(func=cmd_benchmark)

    # Plug-ins (e.g. the internal repo) add commands via entry-point group "ceh_biomonitoring.commands":
    # each entry point is a function add(subparsers, common_parser) that registers its own sub-command.
    # A plug-in command with the same name as a built-in one replaces it (e.g. UKCEH's fuller species-list).
    for ep in metadata.entry_points(group="ceh_biomonitoring.commands"):
        try:
            if ep.name in sub.choices:
                sub._name_parser_map.pop(ep.name, None)
                sub._choices_actions[:] = [c for c in sub._choices_actions if c.dest != ep.name]
            ep.load()(sub, common)
        except Exception as e:  # noqa: BLE001 - a broken plug-in must not break the core command
            print(f"[warning] plug-in command '{ep.name}' could not load: {e}", file=sys.stderr)
    return ap


START = """UKCEH biomonitoring toolkit ({version})

Where to start:
  cehbio check                    is everything set up? where do results go?
  cehbio examples run birds       try it on example data (or bats, images)
  cehbio run birds --folder E:/my_recordings --project my-woods --deployment wood-1 --max-files 20
  cehbio status                   how far every run has got
  cehbio upload                   send recordings or photos to UKCEH

Step by step, from install to report:
  https://github.com/NERC-CEH/ceh-biomonitoring/blob/main/docs/walkthroughs/README.md

Every command:  cehbio --help        One command in detail:  cehbio run --help"""


def _new_version_notice() -> None:
    """One line if a newer release is out (looked up at most once a day; never stops a command)."""
    try:
        from . import newversion
        msg = newversion.notice()
    except Exception:  # noqa: BLE001
        msg = None
    if msg:
        print(msg + "\n", file=sys.stderr, flush=True)


def _trust_this_computer() -> None:
    """Use the computer's own trusted certificates for downloads (models, GBIF, uploads). Organisation networks
    that check web traffic (e.g. UKCEH's) re-sign it with their own certificate, which Python's built-in list
    doesn't know, so first-time model downloads fail. CEHBIO_NO_TRUSTSTORE=1 switches this off."""
    import os
    if os.environ.get("CEHBIO_NO_TRUSTSTORE"):
        return
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:  # noqa: BLE001 - not installed, or this Python can't: keep the built-in list
        pass


def main(argv: list[str] | None = None) -> None:
    import sys as _sys
    _trust_this_computer()
    argv = _sys.argv[1:] if argv is None else argv
    if not argv:
        try:
            from importlib.metadata import version
            v = version("ceh-biomonitoring")
        except Exception:  # noqa: BLE001
            v = "?"
        print(START.format(version=v))
        return
    args = build_parser().parse_args(argv)
    from .pipelines.base import NotInstalled
    if getattr(args, "func", None) in (cmd_run, cmd_status, cmd_pipelines):
        _new_version_notice()
    try:
        args.func(args)
    except NotInstalled as e:
        raise SystemExit(str(e)) from None


if __name__ == "__main__":
    main()
