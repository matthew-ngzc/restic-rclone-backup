import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from healthchecks import monitor
from schedule import serve


STATE = Path("/state")
CONFIG = Path("/config/jobs.json")
JOB_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SNAPSHOT_ID = re.compile(r"[a-f0-9]{64}")
FORTNIGHT_START = date(1970, 1, 5)


@dataclass(frozen=True)
class Retention:
    daily: int = 0
    weekly: int = 0
    fortnightly: int = 0
    monthly: int = 0
    yearly: int = 0

    @property
    def enabled(self):
        return any((self.daily, self.weekly, self.fortnightly, self.monthly, self.yearly))


@dataclass(frozen=True)
class Job:
    name: str
    hostname: str
    schedule: time
    repository: str
    password_file: str | None
    rclone_config: str | None
    paths: list[str]
    export_command: list[str]
    retention: Retention
    initialize: bool
    healthchecks_url_file: str | None = None
    password_env: str | None = None
    healthchecks_url_env: str | None = None
    credential_env_names: frozenset[str] = frozenset()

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


def env_name(value, label):
    if value is None:
        return None
    if not ENV_NAME.fullmatch(text(value, label)):
        raise ValueError(f"{label} must be an environment variable name")
    return value


def env_value(name):
    value = os.environ.get(name) if name else None
    return value if value and value.strip() else None


def strings(value, label):
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list")
    return [text(item, label) for item in value]


def count(value, label):
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a nonnegative integer")
    return value


def retention_policy(settings):
    if not isinstance(settings, dict):
        raise ValueError("retention must be an object")
    fields = ("daily", "weekly", "fortnightly", "monthly", "yearly")
    unknown = set(settings) - set(fields)
    if unknown:
        raise ValueError(f"Unknown retention options: {', '.join(sorted(unknown))}")
    return Retention(**{
        field: count(value, f"{field} retention")
        for field, value in settings.items()
    })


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
        retention = retention_policy(spec.get("retention", {}))
        initialize = spec.get("initialize", False)
        if not isinstance(initialize, bool):
            raise ValueError(f"{name}: initialize must be true or false")
        healthchecks_file = spec.get("healthchecks_url_file")
        if healthchecks_file is not None:
            healthchecks_file = text(healthchecks_file, "healthchecks_url_file")
        healthchecks_env = env_name(spec.get("healthchecks_url_env"), "healthchecks_url_env")
        password_file = spec.get("password_file")
        if password_file is not None:
            password_file = text(password_file, "password_file")
        password_env = env_name(spec.get("password_env"), "password_env")
        if password_file is None and password_env is None:
            raise ValueError(f"{name}: provide password_file or password_env")
        jobs[name] = Job(
            name, hostname, schedule, repository, password_file, rclone_config,
            paths, export, retention, initialize, healthchecks_file,
            password_env, healthchecks_env,
        )
    if not jobs:
        raise ValueError("Configure at least one backup job")
    credential_env_names = frozenset(
        env for job in jobs.values() for env in (job.password_env, job.healthchecks_url_env)
        if env is not None
    )
    return {name: replace(job, credential_env_names=credential_env_names) for name, job in jobs.items()}, zone


class ResticError(RuntimeError):
    def __init__(self, operation, status):
        self.status = status
        super().__init__(f"restic {operation} exited with status {status}")


def child_environment(job):
    ignored = job.credential_env_names | {
        "RESTIC_PASSWORD", "RESTIC_PASSWORD_FILE", "RESTIC_PASSWORD_COMMAND",
    }
    return {name: value for name, value in os.environ.items() if name not in ignored}


def restic(job, *args, cwd=None):
    env = child_environment(job)
    password = env_value(job.password_env)
    if job.rclone_config:
        env["RCLONE_CONFIG"] = job.rclone_config
    command = ["restic", "--repo", job.repository]
    if password is not None:
        env["RESTIC_PASSWORD"] = password
    elif job.password_file is not None:
        command.extend(["--password-file", job.password_file])
    else:
        raise ValueError(f"{job.name}: set {job.password_env} or configure a password_file")
    result = subprocess.run(command + list(args), cwd=cwd, env=env, capture_output=True)
    if result.returncode:
        raise ResticError(args[0], result.returncode)
    return result.stdout


def list_snapshots(job, tag):
    result = json.loads(restic(job, "snapshots", "--host", job.hostname, "--tag", tag, "--json"))
    return result or []


def local_date(snapshot, zone):
    return datetime.fromisoformat(snapshot["time"]).astimezone(zone).date()


def retention_ids(complete, zone, policy):
    if not policy.enabled:
        return {item["id"] for item in complete}
    if not complete:
        return set()

    by_date = {}
    for snapshot in sorted(complete, key=lambda item: datetime.fromisoformat(item["time"]), reverse=True):
        by_date.setdefault(local_date(snapshot, zone), snapshot["id"])
    cutoff = max(by_date) - timedelta(days=policy.daily - 1)
    keep = {identifier for day, identifier in by_date.items() if day >= cutoff}

    tiers = (
        (policy.weekly, lambda day: day - timedelta(days=day.weekday())),
        (policy.fortnightly, lambda day: day - timedelta(days=(day - FORTNIGHT_START).days % 14)),
        (policy.monthly, lambda day: day.replace(day=1)),
        (policy.yearly, lambda day: day.replace(month=1, day=1)),
    )
    for limit, bucket_start in tiers:
        if limit == 0:
            continue
        buckets = {}
        for day, identifier in by_date.items():
            if day < cutoff:
                buckets.setdefault(bucket_start(day), identifier)
                if len(buckets) == limit:
                    break
        if buckets:
            keep.update(buckets.values())
            cutoff = min(buckets)
    return keep


def expire(job, zone, complete):
    if not job.retention.enabled:
        return
    keep = retention_ids(complete, zone, job.retention)
    if not keep:
        raise ValueError("Retention requires a verified snapshot")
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
        env = child_environment(job) | {"BACKUP_EXPORT_DIR": str(stage / "export")}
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
        with monitor(job.name, job.healthchecks_url_file, url=env_value(job.healthchecks_url_env)):
            backup(job, zone)


def backup(job, zone):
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
