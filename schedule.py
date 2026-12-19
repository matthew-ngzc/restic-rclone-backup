"""A small, persistent, serial scheduler for nightly backup jobs.

The scheduler deliberately knows nothing about how a job performs a backup.  A
job is any object with a validated :class:`datetime.time` ``schedule``
attribute; the runner supplies the callable that executes it.
"""

from __future__ import annotations

import fcntl
import logging
import os
import re
import tempfile
import time
from datetime import date, datetime, time as time_of_day, timedelta
from pathlib import Path
from types import TracebackType
from typing import Callable, Mapping, Protocol, TypeAlias
from zoneinfo import ZoneInfo


logger = logging.getLogger(__name__)

# A retry is intentionally infrequent: backup jobs can be expensive and a
# transient failure should not turn into a tight loop or a thundering herd.
RETRY_SECONDS = 5 * 60


class Job(Protocol):
    schedule: time_of_day


RunJob: TypeAlias = Callable[[Job], None]


def _state_name(job_name: str) -> str:
    return f"{job_name}.last-success"


def _state_path(state_dir: Path, job_name: str) -> Path:
    return state_dir / _state_name(job_name)


def _read_last_success(state_dir: Path, job_name: str) -> date | None:
    try:
        value = _state_path(state_dir, job_name).read_text(encoding="ascii").strip()
        return date.fromisoformat(value)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("ignoring invalid scheduler state for job %s", job_name)
        return None


def _write_last_success(state_dir: Path, job_name: str, due_date: date) -> None:
    """Atomically replace one job's last-success date."""

    target = _state_path(state_dir, job_name)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=state_dir)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(due_date.isoformat())
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, target)
        # Persist the directory entry as well as the file contents where the
        # filesystem supports it.  Failure here is still a failed state write.
        directory_fd = os.open(state_dir, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass
        raise


def _due_date(now: datetime, scheduled: time_of_day) -> date | None:
    """Return the most recent local calendar date whose schedule has passed."""

    if now.replace(tzinfo=None).time() >= scheduled:
        return now.date()
    return now.date() - timedelta(days=1)


def _next_due(now: datetime, scheduled: time_of_day) -> datetime:
    candidate = datetime.combine(now.date(), scheduled, tzinfo=now.tzinfo)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def _safe_error(error: BaseException) -> str:
    # Keep logs single-line and bounded.  Exception text can contain command
    # output, paths, or credentials supplied by a failed backup command.
    message = " ".join(str(error).split())
    message = re.sub(r"(?i)(password|token|secret)(\s*[=:]\s*)\S+", r"\1\2[redacted]", message)
    return message[:500] or error.__class__.__name__


class _SchedulerLock:
    def __init__(self, path: Path) -> None:
        self._stream = path.open("a+", encoding="ascii")

    def __enter__(self) -> "_SchedulerLock":
        try:
            fcntl.flock(self._stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._stream.close()
            raise
        return self

    def __exit__(
        self,
        exception_type: type[BaseException] | None,
        exception: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            fcntl.flock(self._stream.fileno(), fcntl.LOCK_UN)
        finally:
            self._stream.close()


def _sleep(seconds: float) -> None:
    time.sleep(max(0.0, seconds))


def serve(
    jobs: Mapping[str, Job],
    zone: ZoneInfo,
    state_dir: Path,
    run_job: RunJob,
) -> None:
    """Run ``jobs`` serially forever, recording successful local due dates.

    A fresh state directory gets at most one immediate catch-up per job: if the
    job's time has passed today it runs today, while a launch before that time
    waits.  Once state exists, a job runs the latest missed due date (rather
    than replaying every missed night), then retries the same due date every
    five minutes until it succeeds.
    """

    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    with _SchedulerLock(state_dir / ".scheduler.lock"):
        retry_after: dict[str, datetime] = {}
        while True:
            now = datetime.now(zone)
            wake_at: datetime | None = None
            did_work = False

            for name, job in jobs.items():
                retry_deadline = retry_after.get(name)
                if retry_deadline is not None and now < retry_deadline:
                    if wake_at is None or retry_deadline < wake_at:
                        wake_at = retry_deadline
                    continue

                scheduled = job.schedule
                due = _due_date(now, scheduled)
                last_success = _read_last_success(state_dir, name)

                # With no history, a launch before today's time waits for
                # today's schedule instead of treating yesterday as missed.
                if last_success is None and due is not None and due < now.date():
                    due = None

                # A first launch before today's schedule has nothing to do;
                # otherwise only run if this latest due date is unrecorded.
                if due is not None and (last_success is None or due > last_success):
                    try:
                        run_job(job)
                    except (OSError, RuntimeError, ValueError) as error:
                        logger.error("backup job %s failed: %s", name, _safe_error(error))
                        retry_deadline = now + timedelta(seconds=RETRY_SECONDS)
                        retry_after[name] = retry_deadline
                        if wake_at is None or retry_deadline < wake_at:
                            wake_at = retry_deadline
                        continue
                    _write_last_success(state_dir, name, due)
                    retry_after.pop(name, None)
                    did_work = True
                    now = datetime.now(zone)
                    continue

                candidate = _next_due(now, scheduled)
                if wake_at is None or candidate < wake_at:
                    wake_at = candidate

            if did_work:
                # Re-evaluate all jobs immediately after a successful run so
                # serial jobs due at the same time are handled in one pass.
                continue
            if wake_at is None:
                _sleep(RETRY_SECONDS)
            else:
                _sleep(min(RETRY_SECONDS, max(0.1, (wake_at - datetime.now(zone)).total_seconds())))
