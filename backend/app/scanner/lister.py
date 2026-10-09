"""Directory listing with bounded read-ahead.

Listing a directory (readdir + one lstat per entry) is the dominant cost of a
scan and is latency-bound on network filesystems. :class:`Lister` lets the
scanner request listings ahead of time on a fixed-size thread pool; the
number of in-flight listings is capped so memory stays bounded.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass

_OPEN_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
MAX_LINK_TARGET = 4096


@dataclass(slots=True)
class Item:
    name: str
    st: os.stat_result | None
    error: OSError | None
    link_target: str | None = None


@dataclass(slots=True)
class Listing:
    items: list[Item]
    error: OSError | None = None


def list_dir(path: str) -> Listing:
    """List ``path`` without following symlinks anywhere.

    The directory itself is opened with O_NOFOLLOW so a directory that was
    swapped for a symlink after its parent was listed is not traversed.
    """
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except OSError as exc:
        return Listing([], exc)
    try:
        items: list[Item] = []
        with os.scandir(fd) as it:
            for de in it:
                try:
                    st = de.stat(follow_symlinks=False)
                except OSError as exc:
                    items.append(Item(de.name, None, exc))
                    continue
                target = None
                if stat.S_ISLNK(st.st_mode):
                    try:
                        target = os.readlink(de.name, dir_fd=fd)[:MAX_LINK_TARGET]
                    except OSError:
                        target = None
                items.append(Item(de.name, st, None, target))
        return Listing(items)
    except OSError as exc:
        # I/O error part-way through (e.g. NFS server went away): report the
        # directory as failed rather than returning a truncated listing that
        # would make the scanner delete cached children.
        return Listing([], exc)
    finally:
        os.close(fd)


SLOW_LISTING_SECONDS = 0.25


class Lister:
    """Lists directories on a pool; ``threads - 1`` extra listings may be read ahead."""

    def __init__(self, threads: int, max_inflight: int | None = None):
        self._pool = ThreadPoolExecutor(max_workers=max(1, threads), thread_name_prefix="diskscope-list")
        self._readahead = threads > 1
        self._max = max_inflight if max_inflight is not None else threads * 8
        self._inflight: dict[str, Future[Listing]] = {}

    def prefetch(self, path: str) -> None:
        if not self._readahead or len(self._inflight) >= self._max or path in self._inflight:
            return
        self._inflight[path] = self._pool.submit(list_dir, path)

    def get(self, path: str, on_slow: Callable[[], None] | None = None) -> Listing:
        """Wait for a listing. ``on_slow`` runs once if it is not ready quickly,
        letting the caller release resources (the DB write lock) while a slow
        network filesystem responds."""
        fut = self._inflight.pop(path, None) or self._pool.submit(list_dir, path)
        try:
            return fut.result(timeout=SLOW_LISTING_SECONDS)
        except FutureTimeout:
            if on_slow is not None:
                on_slow()
            return fut.result()

    def close(self) -> None:
        for fut in self._inflight.values():
            fut.cancel()
        self._inflight.clear()
        self._pool.shutdown(wait=False, cancel_futures=True)
