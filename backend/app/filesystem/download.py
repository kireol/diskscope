"""Streaming downloads of files and (as tar archives) directories.

Downloads are always served as ``application/octet-stream`` attachments
with a sandboxing CSP, so a malicious HTML/SVG file in a root can never be
rendered in the DiskScope origin.
"""

from __future__ import annotations

import logging
import os
import queue
import stat
import tarfile
import threading
from collections.abc import Iterator
from urllib.parse import quote

log = logging.getLogger("app.fileops")

CHUNK = 1024 * 1024
_O_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "replace").decode().replace('"', "_").replace("\\", "_")
    ascii_name = "".join(ch if 32 <= ord(ch) < 127 else "_" for ch in ascii_name)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def open_file(path: str) -> tuple[int, int]:
    """Open a regular file without following symlinks. Returns (fd, size)."""
    fd = os.open(path, _O_FLAGS)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise IsADirectoryError(path)
    return fd, st.st_size


def iter_fd(fd: int) -> Iterator[bytes]:
    try:
        while True:
            chunk = os.read(fd, CHUNK)
            if not chunk:
                break
            yield chunk
    finally:
        os.close(fd)


class _QueueWriter:
    def __init__(self, q: queue.Queue[bytes | None], stop: threading.Event):
        self.q = q
        self.stop = stop

    def write(self, data: bytes) -> int:
        if self.stop.is_set():
            raise BrokenPipeError("client went away")
        # Copy: tarfile may reuse buffers.
        while True:
            try:
                self.q.put(bytes(data), timeout=1.0)
                return len(data)
            except queue.Full:
                if self.stop.is_set():
                    raise BrokenPipeError("client went away") from None


def iter_tar(path: str, arcname: str) -> Iterator[bytes]:
    """Stream ``path`` as an uncompressed tar. Symlinks are stored as links.

    Unreadable entries are skipped (and logged) rather than failing the
    whole archive.
    """
    q: queue.Queue[bytes | None] = queue.Queue(maxsize=32)
    stop = threading.Event()

    def produce() -> None:
        try:
            with tarfile.open(fileobj=_QueueWriter(q, stop), mode="w|", format=tarfile.PAX_FORMAT) as tar:  # type: ignore[call-overload]
                for dirpath, dirnames, filenames in os.walk(path, followlinks=False, onerror=None):
                    rel = os.path.relpath(dirpath, path)
                    base = arcname if rel == "." else os.path.join(arcname, rel)
                    _safe_add(tar, dirpath, base)
                    for name in filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
                        if stop.is_set():
                            return
                        _safe_add(tar, os.path.join(dirpath, name), os.path.join(base, name))
        except BrokenPipeError:
            pass
        except Exception:
            log.exception("tar stream failed", extra={"path": path})
        finally:
            try:
                q.put(None, timeout=5)
            except queue.Full:
                pass

    thread = threading.Thread(target=produce, name="diskscope-tar", daemon=True)
    thread.start()
    try:
        while True:
            chunk = q.get()
            if chunk is None:
                break
            yield chunk
    finally:
        stop.set()


def _safe_add(tar: tarfile.TarFile, full: str, arc: str) -> None:
    try:
        info = tar.gettarinfo(full, arcname=arc)
        if info.isreg():
            fd = os.open(full, _O_FLAGS)
            with os.fdopen(fd, "rb") as fh:
                tar.addfile(info, fh)
        elif info.isdir() or info.issym() or info.islnk():
            tar.addfile(info)
        # devices / FIFOs / sockets are skipped
    except BrokenPipeError:
        raise
    except OSError as exc:
        log.info("skipping unreadable entry in archive", extra={"path": full, "error": exc.strerror})
