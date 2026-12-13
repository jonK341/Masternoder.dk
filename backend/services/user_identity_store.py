"""Shared helpers for creating and identifying users safely.

Why this exists
---------------
Several services keep user records in JSON files (identifier maps, sessions,
IP/MAC users, login attempts) and every gunicorn worker writes to them. The old
pattern was read -> modify -> `open(path, "w")`, which loses updates and can
leave a half-written file that the next reader treats as "empty" and wipes.

This module gives them one pattern, the same one the unified points store uses:
cross-process `flock` + a unique temp file + `os.replace`.

It also holds the rules for what counts as a creatable user id and which
requests are not real visitors (crawlers), so every creation path applies the
same checks.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Optional, Tuple

try:  # POSIX only; on Windows dev boxes the thread lock still applies.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_THREAD_LOCKS: dict = {}
_THREAD_LOCKS_GUARD = threading.Lock()

# ---------------------------------------------------------------- user ids

# Ids we are willing to CREATE. Existing legacy ids (for example "Sander Sahk")
# keep working for lookups; they are never re-validated against this pattern.
USER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]{1,63}$")

PLACEHOLDER_IDS = frozenset({
    "default_user", "undefined", "null", "none", "nan", "[object promise]", "anonymous", "guest",
})


def normalize_user_id(raw: Any) -> str:
    if raw is None or isinstance(raw, (dict, list, tuple, set, bool)):
        return ""
    return str(raw).strip()


def validate_new_user_id(raw: Any) -> Tuple[bool, str, str]:
    """Return (ok, normalized_id, reason). Only used when a NEW user would be created."""
    uid = normalize_user_id(raw)
    if not uid:
        return False, uid, "user_id is required"
    if uid.lower() in PLACEHOLDER_IDS:
        return False, uid, "placeholder user ids cannot be registered"
    if ".." in uid:
        return False, uid, "user_id may not contain '..'"
    if not USER_ID_RE.match(uid):
        return False, uid, "user_id must be 2-64 characters: letters, digits, _ . @ : - (starting with a letter or digit)"
    return True, uid, ""


def safe_filename_id(user_id: Any) -> Optional[str]:
    """The id if it is safe to use as a file name, else None (blocks path traversal)."""
    uid = normalize_user_id(user_id)
    if not uid or len(uid) > 128 or uid in (".", "..") or "/" in uid or "\\" in uid or "\x00" in uid:
        return None
    if ".." in uid:
        return None
    return uid


def stable_hash_id(prefix: str, *parts: Any, length: int = 16) -> str:
    raw = "|".join(str(p or "") for p in parts)
    return f"{prefix}{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:length]}"


_BOT_UA_RE = re.compile(
    r"(bot\b|bot/|crawl|spider|slurp|facebookexternalhit|bingpreview|lighthouse|headlesschrome|"
    r"python-requests|python-urllib|aiohttp|go-http-client|curl/|wget/|libwww|okhttp|scrapy|"
    r"httpclient|axios/|node-fetch|uptime|monitor|pingdom|semrush|ahrefs|mj12|dotbot|petalbot|"
    r"baiduspider|sogou|yandex|duckduck|ia_archiver)",
    re.IGNORECASE,
)


def is_bot_user_agent(user_agent: Any) -> bool:
    """True for crawlers, scripts and empty user agents. They never get an anonymous account."""
    ua = str(user_agent or "").strip()
    if not ua:
        return True
    return bool(_BOT_UA_RE.search(ua))


# ---------------------------------------------------------------- locking


def _thread_lock(key: str) -> threading.RLock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


@contextmanager
def file_lock(path: str) -> Iterator[None]:
    """Exclusive lock across threads and processes for `path` (uses `path + '.lock'`)."""
    lock_path = path + ".lock"
    tlock = _thread_lock(lock_path)
    with tlock:
        handle = None
        try:
            if fcntl is not None:
                os.makedirs(os.path.dirname(lock_path) or ".", exist_ok=True)
                handle = open(lock_path, "a+")
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            if handle is not None:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)  # type: ignore[union-attr]
                finally:
                    handle.close()


_CREATE_STRIPES = 64


@contextmanager
def creation_lock(user_id: str, base_dir: Optional[str] = None) -> Iterator[None]:
    """Serialise creation of one user id across workers (striped, so no per-user lock files pile up)."""
    stripe = int(hashlib.sha256(normalize_user_id(user_id).lower().encode("utf-8")).hexdigest()[:4], 16) % _CREATE_STRIPES
    path = os.path.join(base_dir or BASE_DIR, "logs", "user_locks", f"create_{stripe:02d}")
    with file_lock(path):
        yield


# ---------------------------------------------------------------- json io


def atomic_write_json(path: str, payload: Any, *, indent: Optional[int] = 2) -> None:
    """Write JSON via unique temp file + fsync + os.replace. Never a shared `.tmp` name."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=indent, ensure_ascii=False)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: str, default: Any) -> Any:
    """Read JSON. A corrupt file is moved aside (never silently treated as empty) and
    the last good `.bak` copy is used if there is one."""
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        if not raw.strip():
            return default
        return json.loads(raw)
    except (ValueError, OSError):
        try:
            os.replace(path, f"{path}.corrupt-{int(time.time())}")
        except OSError:
            pass
        bak = path + ".bak"
        if os.path.exists(bak):
            try:
                with open(bak, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (ValueError, OSError):
                pass
        return default


def locked_json_update(path: str, mutate: Callable[[Any], Any], default: Any = None) -> Any:
    """Read-modify-write under a cross-process lock.

    `mutate(data)` may change `data` in place or return a replacement. Returns the
    data that was written. The previous file is kept as `path.bak`.
    """
    if default is None:
        default = {}
    with file_lock(path):
        data = read_json(path, default)
        replaced = mutate(data)
        if replaced is not None:
            data = replaced
        if os.path.exists(path):
            try:
                with open(path, "rb") as src, open(path + ".bak", "wb") as dst:
                    dst.write(src.read())
            except OSError:
                pass
        atomic_write_json(path, data)
        return data
