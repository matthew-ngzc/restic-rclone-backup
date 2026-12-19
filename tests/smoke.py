#!/usr/bin/env python3
"""Run a disposable Docker integration smoke test for the backup image."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path


WAIT_SECONDS = 60


def docker(*arguments: str, check: bool = True, **kwargs):
    return subprocess.run(["docker", *arguments], check=check, text=True, **kwargs)


def write_config(config_dir: Path) -> None:
    (config_dir / "password").write_text("smoke-test-password\n", encoding="ascii")
    (config_dir / "rclone.conf").write_text("[local]\ntype = local\n", encoding="ascii")
    config = {
        "hostname": "smoke-host",
        "timezone": "UTC",
        "jobs": {
            # Dict order is intentional: this job must fail before the two
            # successful jobs, proving one failure does not stop the queue.
            "missing": {
                "schedule": "00:00",
                "repository": "rclone::local:/state/repos/missing",
                "password_file": "/config/password",
                "rclone_config": "/config/rclone.conf",
                "paths": ["/input/missing"],
                "retention": {"daily": 1, "weekly": 0},
                "initialize": True,
            },
            "alpha": {
                "schedule": "00:00",
                "repository": "rclone::local:/state/repos/alpha",
                "password_file": "/config/password",
                "rclone_config": "/config/rclone.conf",
                "paths": ["/input/source"],
                "retention": {"daily": 1, "weekly": 0},
                "initialize": True,
            },
            "beta": {
                "schedule": "00:00",
                "repository": "rclone::local:/state/repos/beta",
                "password_file": "/config/password",
                "rclone_config": "/config/rclone.conf",
                "paths": ["/input/source"],
                "retention": {"daily": 1, "weekly": 0},
                "initialize": True,
            },
        },
    }
    (config_dir / "jobs.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def stop_container(name: str) -> None:
    docker("stop", "--time", "5", name, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    docker("rm", "-f", name, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_smoke(image: str) -> None:
    uid_gid = f"{os.getuid()}:{os.getgid()}"
    container = f"restic-rclone-smoke-{secrets.token_hex(6)}"
    with tempfile.TemporaryDirectory(prefix="restic-rclone-smoke-") as temporary:
        root = Path(temporary)
        config = root / "config"
        state = root / "state"
        source = root / "source"
        restore = root / "restore"
        for directory in (config, state, source, restore):
            directory.mkdir()
        (source / "nested").mkdir()
        (source / "hello.txt").write_text("smoke fixture\n", encoding="utf-8")
        (source / "nested" / "data.txt").write_text("nested fixture\n", encoding="utf-8")
        write_config(config)

        command = [
            "docker",
            "run",
            "--name",
            container,
            "--user",
            uid_gid,
            "--network",
            "none",
            "-v",
            f"{config}:/config:ro",
            "-v",
            f"{state}:/state",
            "-v",
            f"{source}:/input/source:ro",
            "-v",
            f"{restore}:/restore",
            image,
            "serve",
        ]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        output = ""
        deadline = time.monotonic() + WAIT_SECONDS
        try:
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    output += process.stdout.read() if process.stdout else ""
                    raise AssertionError(f"backup container exited early ({process.returncode}):\n{output}")
                if all((state / f"{job}.last-success").exists() for job in ("alpha", "beta")):
                    break
                time.sleep(0.25)
            else:
                raise AssertionError(f"timed out waiting for successful jobs; output:\n{output}")

            # The missing job is first and has no source.  Its retry is delayed
            # by the scheduler, so seeing the later jobs succeed is sufficient
            # to prove the failure did not abort the sequence.  Keep the log
            # assertion as a guard against an accidentally skipped missing job.
            docker("stop", "--time", "5", container, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            process.wait(timeout=15)
            if process.stdout:
                output += process.stdout.read()
            if "missing" not in output or "source is unavailable" not in output:
                raise AssertionError(f"missing-source failure was not observed:\n{output}")

            alpha_repository = state / "repos" / "alpha"
            if not (alpha_repository / "config").is_file():
                raise AssertionError("initialize:true did not create the alpha Restic repository")
            if not (state / "repos" / "beta" / "config").is_file():
                raise AssertionError("beta did not create its distinct Restic repository")
            if not (state / "alpha.last-success").read_text(encoding="ascii").strip():
                raise AssertionError("alpha did not record a scheduler success")

            restore_command = [
                "run",
                "--rm",
                "--user",
                uid_gid,
                "-v",
                f"{config}:/config:ro",
                "-v",
                f"{state}:/state:ro",
                "-v",
                f"{restore}:/restore",
                "-e",
                "RCLONE_CONFIG=/config/rclone.conf",
                "--entrypoint",
                "restic",
                image,
                "--repo",
                "rclone::local:/state/repos/alpha",
                "--password-file",
                "/config/password",
                "--no-lock",
                "restore",
                "latest",
                "--host",
                "smoke-host",
                "--tag",
                "backup-alpha-verified",
                "--target",
                "/restore",
                "--verify",
            ]
            docker(*restore_command, capture_output=True)
            restored = list(restore.rglob("hello.txt"))
            nested = list(restore.rglob("data.txt"))
            if not restored or restored[0].read_text(encoding="utf-8") != "smoke fixture\n":
                raise AssertionError("Restic restore did not recover hello.txt")
            if not nested or nested[0].read_text(encoding="utf-8") != "nested fixture\n":
                raise AssertionError("Restic restore did not recover nested/data.txt")
        finally:
            stop_container(container)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", nargs="?", default="restic-rclone-backup:local", help="already-built image to test")
    args = parser.parse_args()
    try:
        run_smoke(args.image)
    except (AssertionError, OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        print(f"smoke test failed: {error}", file=sys.stderr)
        return 1
    print(f"smoke test passed for {args.image}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
