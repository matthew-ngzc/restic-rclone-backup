import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from schedule import serve


STATE = Path("/state")
CONFIG = Path("/config/jobs.json")
JOB_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
SNAPSHOT_ID = re.compile(r"[a-f0-9]{64}")


@dataclass(frozen=True)
class Job:
    name: str
    hostname: str
    schedule: time
    repository: str
    password_file: str
    rclone_config: str | None
    paths: list[str]
    export_command: list[str]
    daily: int
    weekly: int
    initialize: bool

    @property
    def ready(self):
        return f"backup-{self.name}-verified"

    @property
    def pending(self):
        return f"backup-{self.name}-pending"


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonempty string")
    return value


def strings(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list")
    return [text(item, label) for item in value]


def count(value, label, minimum):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be an integer of at least {minimum}")
    return value


def load_config(path):
    config = json.loads(path.read_bytes())
    hostname = text(config["hostname"], "hostname")
    zone = ZoneInfo(text(config["timezone"], "timezone"))
    jobs = {}
    for name, spec in config["jobs"].items():
        if not JOB_NAME.fullmatch(name):
            raise ValueError(f"Invalid job name {name!r}")
        when = text(spec["schedule"], "schedule")
        if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", when):
            raise ValueError(f"{name}: schedule must use HH:MM")
        schedule = time.fromisoformat(when)
        paths = strings(spec.get("paths", []), "paths")
        export = strings(spec.get("export_command", []), "export_command")
        if not paths and not export:
            raise ValueError(f"{name}: provide paths, an export command, or both")
        if any(not Path(source).is_absolute() or source.startswith("//") for source in paths):
            raise ValueError(f"{name}: source paths must be absolute container paths")
        repository = text(spec["repository"], "repository")
        rclone_config = spec.get("rclone_config")
        if repository.startswith("rclone:") or rclone_config is not None:
            rclone_config = text(rclone_config, "rclone_config")
        retention = spec["retention"]
        initialize = spec.get("initialize", False)
        if not isinstance(initialize, bool):
            raise ValueError(f"{name}: initialize must be true or false")
        jobs[name] = Job(
            name, hostname, schedule, repository,
            text(spec["password_file"], "password_file"), rclone_config, paths, export,
            count(retention["daily"], "daily retention", 1),
            count(retention["weekly"], "weekly retention", 0),
            initialize,
        )
    if not jobs:
        raise ValueError("Configure at least one backup job")
    return jobs, zone


class ResticError(RuntimeError):
    def __init__(self, operation, status):
        self.status = status
        super().__init__(f"restic {operation} exited with status {status}")


def restic(job, *args, cwd=None):
    env = os.environ.copy()
    if job.rclone_config:
        env["RCLONE_CONFIG"] = job.rclone_config
    command = ["restic", "--repo", job.repository, "--password-file", job.password_file]
    result = subprocess.run(command + list(args), cwd=cwd, env=env, capture_output=True)
    if result.returncode:
        raise ResticError(args[0], result.returncode)
    return result.stdout


def list_snapshots(job, tag):
    result = json.loads(restic(job, "snapshots", "--host", job.hostname, "--tag", tag, "--json"))
    return result or []


def local_date(snapshot, zone):
    return datetime.fromisoformat(snapshot["time"]).astimezone(zone).date()


def expire(job, zone, complete):
    by_date = {}
    for snapshot in sorted(complete, key=lambda item: datetime.fromisoformat(item["time"]), reverse=True):
        by_date.setdefault(local_date(snapshot, zone), snapshot["id"])
    cutoff = max(by_date) - timedelta(days=job.daily - 1)
    keep = {identifier for day, identifier in by_date.items() if day >= cutoff}
    weeks = {}
    for day, identifier in by_date.items():
        if day < cutoff:
            weeks.setdefault(day.isocalendar()[:2], identifier)
    keep.update(list(weeks.values())[:job.weekly])
    expired = [item["id"] for item in complete if item["id"] not in keep]
    expired.extend(item["id"] for item in list_snapshots(job, job.pending))
    if any(not SNAPSHOT_ID.fullmatch(identifier) for identifier in expired):
        raise ValueError("Restic returned an invalid snapshot ID")
    marker = STATE / f"{job.name}.prune-pending"
    if expired:
        marker.touch()
        restic(job, "forget", *expired)
    if marker.exists():
        restic(job, "prune")
        restic(job, "check")
        marker.unlink()


def collect(job, stage):
    for source in job.paths:
        if not Path(source).exists():
            raise ValueError(f"Backup source is unavailable: {source}")
    if job.export_command:
        env = os.environ | {"BACKUP_EXPORT_DIR": str(stage / "export")}
        (stage / "export").mkdir(mode=0o700)
        result = subprocess.run(job.export_command, cwd=stage, env=env, capture_output=True)
        if result.returncode:
            raise RuntimeError(f"Export command exited with status {result.returncode}")
        if not any(item.is_file() for item in (stage / "export").rglob("*")):
            raise ValueError("Export command produced no files")
    manifest = {"job": job.name, "sources": job.paths, "has_export": bool(job.export_command)}
    manifest_data = (json.dumps(manifest) + "\n").encode()
    (stage / "backup-manifest.json").write_bytes(manifest_data)
    return manifest_data


def run_job(job, zone):
    with (STATE / "runner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        opened = STATE / f"{job.name}.repository-opened"
        try:
            initial = list_snapshots(job, job.ready)
        except ResticError as error:
            if error.status != 10 or not job.initialize or opened.exists():
                raise
            restic(job, "init")
            initial = list_snapshots(job, job.ready)
        opened.touch()
        before = {item["id"] for item in initial}
        stage = STATE / f"{job.name}.staging"
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(mode=0o700)
        try:
            manifest = collect(job, stage)
            events = restic(
                job, "backup", "--json", "--host", job.hostname, "--tag", job.pending,
                "--", ".", *job.paths, cwd=stage,
            )
            identifier = json.loads(events.splitlines()[-1])["snapshot_id"]
            if not SNAPSHOT_ID.fullmatch(identifier):
                raise ValueError("Restic returned an invalid snapshot ID")
            saved_manifest = restic(job, "dump", identifier, "backup-manifest.json")
            if saved_manifest != manifest:
                raise ValueError("The uploaded manifest differs from the collected manifest")
        finally:
            shutil.rmtree(stage)

        restic(job, "tag", "--add", job.ready, "--remove", job.pending, identifier)
        complete = list_snapshots(job, job.ready)
        published = [item["id"] for item in complete if item["id"] not in before]
        if len(published) != 1:
            raise ValueError("Could not identify the verified snapshot")
        expire(job, zone, complete)
        print(f"{job.name}: verified backup {published[0]}", flush=True)


def shutdown(_signal, _frame):
    raise SystemExit(143)


def main():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, shutdown)
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=CONFIG)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("serve")
    sub.add_parser("check-config")
    sub.add_parser("run").add_argument("job")
    sub.add_parser("init").add_argument("job")
    args = parser.parse_args()
    jobs, zone = load_config(args.config)
    if args.mode == "check-config":
        print(f"Configuration is valid for {len(jobs)} backup jobs", flush=True)
        return
    if args.mode == "serve":
        serve(jobs, zone, STATE, lambda job: run_job(job, zone))
        return
    job = jobs.get(args.job)
    if job is None:
        raise ValueError(f"Unknown backup job {args.job!r}")
    if args.mode == "init":
        restic(job, "init")
        print(f"{job.name}: repository initialized", flush=True)
        return
    run_job(job, zone)


if __name__ == "__main__":
    try:
        main()
    except (AttributeError, IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError, ZoneInfoNotFoundError) as error:
        print(f"Backup failed: {error}", file=sys.stderr)
        sys.exit(1)
