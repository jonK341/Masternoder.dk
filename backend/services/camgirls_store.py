"""Crash- and multi-process-safe JSON stores for the camgirls studio.

gunicorn runs several workers, and the old stores did `open(path, "w")` after an
unlocked read. Two requests at once lost updates, and a half-written file read as
"empty", so the next write wiped every unlock and age check.

This module gives the services three guarantees:

* writes go to a unique temp file and are moved into place with `os.replace`
* read-modify-write runs under an exclusive lock (`update_json`)
* a file that does not parse is moved aside (`.corrupt-<ts>`) and the last good
  `.bak` copy is used, instead of silently starting from `{}`
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import uuid
from typing import Any, Callable, Iterator

try:  # POSIX only; Windows dev boxes fall back to the in-process lock
    import fcntl  # type: ignore
except Exception:  # pragma: no cover - exercised on Windows only
    fcntl = None  # type: ignore

_thread_locks: dict[str, threading.RLock] = {}
_thread_locks_guard = threading.Lock()


def _thread_lock(path: str) -> threading.RLock:
    with _thread_locks_guard:
        lock = _thread_locks.get(path)
        if lock is None:
            lock = _thread_locks[path] = threading.RLock()
        return lock


@contextlib.contextmanager
def file_lock(path: str) -> Iterator[None]:
    """Exclusive lock for `path` across threads and gunicorn workers."""
    lock_path = path + ".lock"
    tlock = _thread_lock(lock_path)
    with tlock:
        fh = None
        try:
            os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
            fh = open(lock_path, "a+")
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except OSError:
            fh = None  # read-only dir: still serialise inside this process
        try:
            yield
        finally:
            if fh is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                finally:
                    fh.close()


def _quarantine(path: str) -> None:
    try:
        os.replace(path, f"{path}.corrupt-{int(time.time())}")
    except OSError:
        pass


def _load(path: str) -> tuple[bool, Any]:
    """Return (found, data). Corrupt files are quarantined and the .bak is tried."""
    for candidate, is_bak in ((path, False), (path + ".bak", True)):
        if not os.path.isfile(candidate):
            continue
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                return True, json.load(f)
        except Exception:
            if not is_bak:
                _quarantine(path)
            continue
    return False, None


def read_json(path: str, default: Any) -> Any:
    found, data = _load(path)
    return data if found else default


def write_json(path: str, data: Any) -> None:
    """Atomic replace. Callers that read first should use `update_json`."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        if os.path.isfile(path):
            try:
                with open(path, "rb") as src, open(path + ".bak.tmp", "wb") as dst:
                    dst.write(src.read())
                os.replace(path + ".bak.tmp", path + ".bak")
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def update_json(path: str, default: Any, mutate: Callable[[Any], Any]) -> Any:
    """Locked read-modify-write. `mutate(data)` may edit in place or return new data.

    Returns whatever `mutate` returned (`None` means "data was edited in place").
    The file is only written when `mutate` does not raise.
    """
    with file_lock(path):
        data = read_json(path, default)
        result = mutate(data)
        write_json(path, data if result is None else result)
        return result if result is not None else data


def append_jsonl(path: str, row: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    line = json.dumps(row) + "\n"
    with file_lock(path):
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()


def iter_jsonl(path: str) -> Iterator[dict]:
    """Yield valid rows; skip blank/partial lines."""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            if isinstance(row, dict):
                yield row


@contextlib.contextmanager
def money_lock(user_id: str, base_dir: str) -> Iterator[None]:
    """Serialise check -> debit -> grant for one user across workers (double clicks).

    Users hash into 64 lock files so the directory never grows without bound.
    """
    import hashlib

    bucket = int(hashlib.sha1(str(user_id).encode("utf-8")).hexdigest(), 16) % 64
    with file_lock(os.path.join(base_dir, "camgirls_locks", f"u{bucket:02d}")):
        yield
