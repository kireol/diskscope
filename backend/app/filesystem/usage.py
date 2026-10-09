"""Filesystem capacity (statvfs) with a timeout and a short cache.

``statvfs`` on a hung NFS/SMB mount can block indefinitely. Calls run on a
small dedicated pool and give up after a timeout so an API request never
hangs on an unavailable mount.
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="diskscope-statvfs")
_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_lock = threading.Lock()
CACHE_SECONDS = 30.0
TIMEOUT_SECONDS = 2.0


def _statvfs(path: str) -> dict[str, Any]:
    vfs = os.statvfs(path)
    total = vfs.f_blocks * vfs.f_frsize
    free = vfs.f_bavail * vfs.f_frsize
    used = (vfs.f_blocks - vfs.f_bfree) * vfs.f_frsize
    return {"total": total, "used": used, "free": free, "mounted": os.path.ismount(path)}


def disk_usage(path: str) -> dict[str, Any] | None:
    now = time.monotonic()
    with _lock:
        hit = _cache.get(path)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        result: dict[str, Any] | None = _pool.submit(_statvfs, path).result(timeout=TIMEOUT_SECONDS)
    except (OSError, FutureTimeout):
        result = None
    with _lock:
        _cache[path] = (now, result)
    return result
