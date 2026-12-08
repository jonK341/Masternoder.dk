"""Independent job threads for the limb daemon head.

Each job (rpc probe, every limb tick, scheduler, progress seeding) runs in its
own daemon thread with its own interval and its own error handling, so a slow,
hanging or failing job never blocks or kills the others.

Pattern per job::

    while not stop:
        try: job()
        except Exception: log
        wait(interval)
"""

from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

MIN_INTERVAL_SECONDS = 1.0


def _log(msg: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[limb-jobs {stamp}] {msg}", file=sys.stdout, flush=True)


@dataclass
class Job:
    name: str
    fn: Callable[[], Any]
    # Seconds between runs; may be a callable so config changes apply live.
    interval: Callable[[], float] | float = 30.0
    # Returns (ok, reason). When not ok the job is skipped this cycle (flag off).
    enabled: Callable[[], bool] | None = None
    # Returns True once the dependency (daemon RPC) is ready; otherwise wait/retry.
    ready: Callable[[], bool] | None = None
    # Shorter interval used while ``ready`` is False (startup wait/retry).
    retry_interval: float = 5.0
    # Runtime stats (read by status()).
    runs: int = 0
    errors: int = 0
    skipped: int = 0
    last_run_at: float | None = None
    last_ok_at: float | None = None
    last_duration: float | None = None
    last_error: str | None = None
    state: str = "new"
    start_delay: float = 0.0
    running_since: float | None = None
    _last_logged_state: str = field(default="", repr=False)
    _last_logged_error: str = field(default="", repr=False)


class JobRunner:
    """Runs registered jobs concurrently, one thread each."""

    def __init__(self, *, stop_event: threading.Event | None = None, log_ticks: bool = True) -> None:
        self.stop_event = stop_event or threading.Event()
        self.log_ticks = log_ticks
        self._jobs: dict[str, Job] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    def add(self, job: Job) -> Job:
        with self._lock:
            if job.name in self._jobs:
                raise ValueError(f"job_exists:{job.name}")
            self._jobs[job.name] = job
        return job

    def names(self) -> list[str]:
        return list(self._jobs)

    def start(self) -> None:
        for index, (name, job) in enumerate(list(self._jobs.items())):
            if name in self._threads:
                continue
            # Small stagger so threads do not all hit the daemon in the same instant.
            job.start_delay = 0.3 * index
            thread = threading.Thread(
                target=self._run_job, args=(job,), name=f"limb-job-{name}", daemon=True
            )
            self._threads[name] = thread
            thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Signal every job to stop and wait up to ``timeout`` seconds in total."""
        self.stop_event.set()
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in list(self._threads.values()):
            thread.join(timeout=max(0.0, deadline - time.monotonic()))

    @staticmethod
    def _interval(job: Job) -> float:
        raw = job.interval() if callable(job.interval) else job.interval
        try:
            return max(MIN_INTERVAL_SECONDS, float(raw))
        except (TypeError, ValueError):
            return 30.0

    def _note_state(self, job: Job, state: str, detail: str = "") -> None:
        job.state = state
        if state != job._last_logged_state:
            job._last_logged_state = state
            _log(f"job={job.name} {state}{(' ' + detail) if detail else ''}")

    def run_once(self, job: Job) -> float:
        """One cycle of a job. Never raises. Returns seconds to wait before the next cycle."""
        interval = self._interval(job)
        try:
            if job.enabled is not None and not job.enabled():
                job.skipped += 1
                self._note_state(job, "skipped_disabled")
                return interval
            if job.ready is not None and not job.ready():
                job.skipped += 1
                self._note_state(job, "waiting_for_daemon_ready", "retrying")
                return min(interval, max(MIN_INTERVAL_SECONDS, job.retry_interval))
        except Exception as exc:  # noqa: BLE001 - a broken guard must not kill the thread
            job.skipped += 1
            job.last_error = f"guard:{exc}"[:300]
            self._note_state(job, "guard_error", job.last_error)
            return interval

        started = time.monotonic()
        job.running_since = time.time()
        job.last_run_at = time.time()
        job.state = "running"
        err: str | None = None
        try:
            result = job.fn()
            if isinstance(result, dict) and result.get("ok") is False and not result.get("skipped"):
                err = str(result.get("error") or result.get("reason") or "job_reported_failure")
        except Exception as exc:  # noqa: BLE001
            err = f"{type(exc).__name__}:{exc}"
        finally:
            job.running_since = None
        job.runs += 1
        job.last_duration = round(time.monotonic() - started, 3)
        if err is None:
            job.last_ok_at = time.time()
            job.last_error = None
            job._last_logged_error = ""
            job._last_logged_state = "ok"
            job.state = "ok"
            if self.log_ticks:
                _log(f"job={job.name} tick ok run={job.runs} {job.last_duration}s next={interval:g}s")
        else:
            job.errors += 1
            job.last_error = err[:300]
            job.state = "error"
            job._last_logged_state = "error"
            # Log first occurrence, every change, and every 10th repeat.
            if err != job._last_logged_error or job.errors % 10 == 0:
                job._last_logged_error = err
                _log(f"job={job.name} ERROR run={job.runs} errors={job.errors}: {err[:300]}")
        return interval

    def _run_job(self, job: Job) -> None:
        if self.stop_event.wait(timeout=job.start_delay):
            return
        _log(f"job={job.name} thread started")
        while not self.stop_event.is_set():
            wait = self.run_once(job)
            if self.stop_event.wait(timeout=wait):
                break
        job.state = "stopped"
        _log(f"job={job.name} stopped")

    def status(self) -> list[dict[str, Any]]:
        now = time.time()
        rows = []
        for job in self._jobs.values():
            thread = self._threads.get(job.name)
            rows.append(
                {
                    "name": job.name,
                    "state": job.state,
                    "alive": bool(thread and thread.is_alive()),
                    "interval_seconds": self._interval(job),
                    "runs": job.runs,
                    "errors": job.errors,
                    "skipped": job.skipped,
                    "last_run_at": job.last_run_at,
                    "last_ok_at": job.last_ok_at,
                    "last_duration_seconds": job.last_duration,
                    "running_for_seconds": (
                        round(now - job.running_since, 1) if job.running_since else None
                    ),
                    "last_error": job.last_error,
                }
            )
        return rows
