"""Server-side path resolution for file operations.

Clients never send filesystem paths. Operations reference cache entry ids;
the server rebuilds the path from the configured root plus the cached
chain of names, then checks that:

* the path is lexically inside the root,
* the *parent* directory resolves (following any symlinks) inside the real
  root, so a directory swapped for a symlink cannot redirect an operation,
* the final component still matches the cached type and inode (the cache
  is not stale).

The final component itself is never resolved: operations act on a symlink,
never on its target.
"""

from __future__ import annotations

import os
import sqlite3
import stat
from dataclasses import dataclass

from app.db.tree import ancestors, fs_path, get_entry
from app.scanner.scanner import classify
from app.services.errors import Conflict, Forbidden, NotFound
from app.services.roots_service import Root, RootsService


def within(path: str, root: str) -> bool:
    root = root.rstrip(os.sep) or os.sep
    return path == root or path.startswith(root if root.endswith(os.sep) else root + os.sep)


def check_contained(root_path: str, path: str) -> None:
    norm = os.path.normpath(path)
    if not within(norm, os.path.normpath(root_path)):
        raise Forbidden("Path is outside the configured root")
    real_root = os.path.realpath(root_path)
    parent = os.path.dirname(norm) if norm != os.path.normpath(root_path) else norm
    if not within(os.path.realpath(parent), real_root):
        raise Forbidden("Path escapes the configured root through a symbolic link")


@dataclass
class Resolved:
    root: Root
    row: sqlite3.Row
    chain: list[sqlite3.Row]
    path: str

    @property
    def os_name(self) -> str:
        return os.path.basename(self.path)

    @property
    def parent_path(self) -> str:
        return os.path.dirname(self.path)

    @property
    def is_top(self) -> bool:
        return self.row["parent_id"] is None


def resolve(conn: sqlite3.Connection, roots: RootsService, entry_id: int, *, writable: bool) -> Resolved:
    row = get_entry(conn, entry_id)
    if row is None:
        raise NotFound("Item not found in cache; refresh and try again")
    root = roots.get(conn, row["root_id"])
    if not root.enabled:
        raise Forbidden("This root is disabled")
    if writable and not root.allow_writes:
        raise Forbidden(f"File operations are disabled for root '{root.name}'")
    if row["excluded"]:
        raise Forbidden("This item is excluded from scanning; it cannot be used for file operations or downloads")
    chain = ancestors(conn, entry_id)
    path = fs_path(root.path, chain)
    check_contained(root.path, path)
    return Resolved(root, row, chain, path)


def verify_on_disk(res: Resolved) -> os.stat_result:
    """lstat the target and make sure it is what the cache says it is."""
    try:
        st = os.lstat(res.path)
    except FileNotFoundError as exc:
        raise Conflict("The item no longer exists on disk; the view will refresh", code="stale") from exc
    except OSError as exc:
        raise Conflict(f"Cannot access item: {exc.strerror}", code="inaccessible") from exc
    if classify(st.st_mode) != res.row["entry_type"] or (res.row["inode"] is not None and st.st_ino != res.row["inode"]):
        raise Conflict("The item changed on disk since the last scan; refresh and try again", code="stale")
    return st


def is_dir(st: os.stat_result) -> bool:
    return stat.S_ISDIR(st.st_mode)
