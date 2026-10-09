"""Incremental filesystem scanner.

The scanner walks a root depth-first and reconciles every directory's
on-disk children with the cached rows:

* new entries are inserted, vanished entries deleted, changed metadata
  (size, mtime, inode, mode, type, link target, error) updated;
* unchanged rows are not written at all, so a rescan of a quiet filesystem
  performs almost no database writes;
* directory aggregates (recursive size / file count / dir count / error
  count) are computed post-order from the children, and a directory row is
  only rewritten when its values changed;
* a directory that disappears from one place and appears elsewhere with the
  same (device, inode) is re-parented instead of deleted and re-inserted,
  preserving its cached subtree (rename/move detection);
* symbolic links are recorded but never followed and contribute nothing to
  aggregates;
* unreadable entries are recorded with an error and never given a size.

Writes are batched into transactions committed every ``COMMIT_OPS`` changes
or ``COMMIT_SECONDS``, so the API keeps serving (and sees progress) while a
scan runs. The scanner has no FastAPI dependency and is tested directly.
"""

from __future__ import annotations

import errno
import fnmatch
import logging
import os
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from app.db.connection import Database
from app.db.tree import ENTRY_COLUMNS, Totals, ancestors, find_child, fs_path, get_root_entry, propagate_delta
from app.filesystem.names import extension, name_key, split_name

from .lister import Item, Lister

log = logging.getLogger(__name__)

COMMIT_OPS = 5000
COMMIT_SECONDS = 1.0
PROGRESS_SECONDS = 0.5

_DENIED = {errno.EACCES, errno.EPERM}
_VANISHED = {errno.ENOENT, errno.ENOTDIR}


class ScanCancelled(Exception):
    pass


class ScanAborted(Exception):
    """The scan could not run (root missing, unmounted, ...). Cache untouched."""


def describe_error(exc: OSError) -> str:
    code = exc.errno
    if code in _DENIED:
        return "Permission denied"
    if code == errno.ENOENT:
        return "Not found"
    if code == errno.ENAMETOOLONG:
        return "Path too long"
    if code in (errno.ETIMEDOUT, getattr(errno, "ESTALE", -1), errno.EHOSTDOWN, errno.ENOTCONN, errno.EIO):
        return f"I/O error ({exc.strerror or code})"
    if code == errno.ELOOP:
        return "Symbolic link (not followed)"
    return exc.strerror or str(exc)


def classify(mode: int) -> str:
    if stat.S_ISDIR(mode):
        return "d"
    if stat.S_ISLNK(mode):
        return "l"
    if stat.S_ISREG(mode):
        return "f"
    return "o"


@dataclass
class ScanProgress:
    root_id: int
    started_at: float = field(default_factory=time.time)
    files: int = 0
    dirs: int = 0
    links: int = 0
    others: int = 0
    errors: int = 0
    bytes: int = 0
    changes: int = 0
    current_path: str = ""
    estimated_total: int | None = None

    @property
    def entries(self) -> int:
        return self.files + self.dirs + self.links + self.others

    def as_dict(self) -> dict[str, object]:
        pct = None
        if self.estimated_total:
            pct = min(99.0, round(100.0 * self.entries / self.estimated_total, 1))
        return {
            "root_id": self.root_id,
            "started_at": self.started_at,
            "elapsed": round(time.time() - self.started_at, 1),
            "files": self.files,
            "dirs": self.dirs,
            "links": self.links,
            "others": self.others,
            "errors": self.errors,
            "bytes": self.bytes,
            "changes": self.changes,
            "current_path": self.current_path,
            "estimated_total": self.estimated_total,
            "percent": pct,
        }


# Column order for inserting/updating non-directory rows.
_FILE_INSERT = (
    "INSERT INTO entries (root_id, parent_id, name, name_raw, entry_type, ext, size_bytes, total_size, "
    "file_count, mtime_ns, inode, device, mode, link_target, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)
_FILE_UPDATE = (
    "UPDATE entries SET name=?, name_raw=?, entry_type=?, ext=?, size_bytes=?, total_size=?, file_count=?, "
    "mtime_ns=?, inode=?, device=?, mode=?, link_target=?, error=? WHERE id=?"
)
_DIR_INSERT = (
    "INSERT INTO entries (root_id, parent_id, name, name_raw, entry_type, mtime_ns, inode, device, mode, "
    "size_bytes, pending) VALUES (?,?,?,?,'d',?,?,?,?,?,1)"
)
_EXCLUDED_INSERT = (
    "INSERT INTO entries (root_id, parent_id, name, name_raw, entry_type, ext, size_bytes, total_size, "
    "file_count, mtime_ns, inode, device, mode, link_target, error, excluded) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)"
)
_FILE_FIELDS = ("name", "name_raw", "entry_type", "ext", "size_bytes", "total_size", "file_count",
                "mtime_ns", "inode", "device", "mode", "link_target", "error")  # fmt: skip


@dataclass
class _Frame:
    entry_id: int
    path: str
    rel: str
    row: sqlite3.Row | None
    st: os.stat_result | None
    subdirs: list[tuple[int, str, str, sqlite3.Row | None, os.stat_result]] = field(default_factory=list)
    next: int = 0
    acc: Totals = field(default_factory=Totals)
    child_count: int = 0
    error: OSError | None = None
    vanished: bool = False


class _Writer:
    """Batches row changes into short transactions.

    A transaction is opened lazily on the first write and committed every
    COMMIT_OPS changes / COMMIT_SECONDS, and whenever the scanner is about
    to wait on slow I/O, so the write lock is never held while blocked.
    """

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.inserts: list[tuple[object, ...]] = []
        self.updates: list[tuple[object, ...]] = []
        self.deletes: list[tuple[int]] = []
        self.ops = 0
        self.active = False
        self.began = time.monotonic()

    def _ensure(self) -> None:
        if not self.active:
            self.conn.execute("BEGIN IMMEDIATE")
            self.active = True
            self.began = time.monotonic()

    def execute(self, sql: str, params: Iterable[object] = ()) -> sqlite3.Cursor:
        self._ensure()
        self.ops += 1
        return self.conn.execute(sql, tuple(params))

    def flush(self) -> None:
        if not (self.deletes or self.inserts or self.updates):
            return
        self._ensure()
        if self.deletes:
            self.conn.executemany("DELETE FROM entries WHERE id = ?", self.deletes)
            self.deletes.clear()
        if self.inserts:
            self.conn.executemany(_FILE_INSERT, self.inserts)
            self.inserts.clear()
        if self.updates:
            self.conn.executemany(_FILE_UPDATE, self.updates)
            self.updates.clear()

    def pending(self) -> bool:
        return self.active or bool(self.deletes or self.inserts or self.updates)

    def maybe_commit(self) -> None:
        if self.ops >= COMMIT_OPS or (self.pending() and time.monotonic() - self.began >= COMMIT_SECONDS):
            self.commit()

    def commit(self) -> None:
        self.flush()
        if self.active:
            self.conn.execute("COMMIT")
            self.active = False
        self.ops = 0
        self.began = time.monotonic()

    def rollback(self) -> None:
        self.inserts.clear()
        self.updates.clear()
        self.deletes.clear()
        if self.conn.in_transaction:
            self.conn.execute("ROLLBACK")
        self.active = False


class Scanner:
    def __init__(
        self,
        db: Database,
        root_id: int,
        root_path: str,
        *,
        threads: int = 4,
        exclude: Iterable[str] = (),
        progress: Callable[[ScanProgress], None] | None = None,
        cancel: threading.Event | None = None,
    ):
        self.db = db
        self.root_id = root_id
        self.root_path = os.path.normpath(root_path)
        self.threads = max(1, min(64, threads))
        self.exclude = [p for p in exclude if p]
        self.progress_cb = progress
        self.cancel = cancel or threading.Event()
        self.progress = ScanProgress(root_id)
        self._last_progress = 0.0
        self._claimed: set[int] = set()
        self._missing_dirs: dict[int, int] = {}
        self._detect_moves = False
        self.conn: sqlite3.Connection | None = None
        self.w: _Writer | None = None
        self.lister: Lister | None = None

    # ------------------------------------------------------------------ public

    def scan(self, *, force: bool = False) -> ScanProgress:
        """Full incremental scan of the root. Raises ScanAborted/ScanCancelled."""
        try:
            root_st = os.lstat(self.root_path)
        except OSError as exc:
            raise ScanAborted(f"Root path is not available ({describe_error(exc)}). Is the filesystem mounted?") from exc
        if not stat.S_ISDIR(root_st.st_mode):
            raise ScanAborted("Root path is not a directory")
        try:
            with os.scandir(self.root_path) as it:
                root_empty = next(iter(it), None) is None
        except OSError as exc:
            raise ScanAborted(f"Root path cannot be read ({describe_error(exc)})") from exc

        self.conn = self.db.connect(cache_kib=65_536)
        self.lister = Lister(self.threads)
        self._detect_moves = True
        try:
            top = get_root_entry(self.conn, self.root_id)
            if root_empty and top is not None and top["child_count"] > 0 and not force:
                raise ScanAborted(
                    "Root directory is empty but the cache holds data; the filesystem may not be mounted. "
                    "Run a forced scan to accept the empty root."
                )
            self.progress.estimated_total = self._estimate(top)
            self.w = _Writer(self.conn)
            if top is None:
                cur = self.w.execute(
                    "INSERT INTO entries (root_id, parent_id, name, entry_type, mtime_ns, inode, device, mode, pending) "
                    "VALUES (?, NULL, '', 'd', ?, ?, ?, ?, 1)",
                    (self.root_id, root_st.st_mtime_ns, root_st.st_ino, root_st.st_dev, root_st.st_mode),
                )
                top_id, top_row = int(cur.lastrowid or 0), None
            else:
                top_id, top_row = top["id"], top
            self._scan_tree(top_id, self.root_path, "", top_row, root_st)
            self._delete_missing_dirs()
            self.w.commit()
            self._emit(force=True)
            return self.progress
        except ScanCancelled:
            # Keep work already done: rows are consistent individually and
            # aggregates of unfinished directories are fixed by the next scan.
            if self.w is not None:
                try:
                    self.w.commit()
                except sqlite3.Error:
                    log.exception("failed to commit cancelled scan")
            raise
        except BaseException:
            if self.w is not None:
                try:
                    self.w.rollback()
                except sqlite3.Error:
                    log.exception("failed to roll back scan transaction")
            raise
        finally:
            self._close()

    def scan_dir(self, entry_id: int) -> ScanProgress:
        """Recursive incremental rescan of one directory's subtree.

        Like :meth:`scan` but limited to ``entry_id``: everything below it is
        reconciled with disk and the resulting change in its aggregates is
        propagated to its ancestors. Move detection is off (a directory moved
        in from outside the subtree is indexed afresh; one moved out is
        dropped until the next full scan finds it). Raises
        ScanAborted/ScanCancelled.
        """
        self.conn = self.db.connect(cache_kib=65_536)
        self.lister = Lister(self.threads)
        self._detect_moves = False
        try:
            row = self.conn.execute(f"SELECT {ENTRY_COLUMNS} FROM entries WHERE id = ?", (entry_id,)).fetchone()
            if row is None or row["root_id"] != self.root_id or row["entry_type"] != "d" or row["excluded"]:
                raise ScanAborted("The folder is no longer in the index")
            chain = ancestors(self.conn, entry_id)
            if not chain or chain[0]["parent_id"] is not None:
                raise ScanAborted("The folder is no longer in the index")
            path = fs_path(self.root_path, chain)
            rel = "/" + "/".join(r["name"] for r in chain[1:]) if len(chain) > 1 else ""
            try:
                st = os.lstat(path)
            except OSError as exc:
                raise ScanAborted(f"Folder is not available ({describe_error(exc)})") from exc
            if not stat.S_ISDIR(st.st_mode):
                raise ScanAborted("Folder is no longer a directory")
            if not row["pending"] and (row["file_count"] + row["dir_count"]) > 0:
                self.progress.estimated_total = int(row["file_count"] + row["dir_count"] + row["child_count"] // 4)
            self.w = _Writer(self.conn)
            new = self._scan_tree(entry_id, path, rel, row, st)
            self.w.flush()
            if row["parent_id"] is not None:
                gone = self.conn.execute("SELECT 1 FROM entries WHERE id = ?", (entry_id,)).fetchone() is None
                delta = new - Totals.of_row(row)
                if gone or not delta.is_zero():
                    propagate_delta(self.conn, row["parent_id"], delta, child_delta=-1 if gone else 0)
            self.w.commit()
            self._emit(force=True)
            return self.progress
        except ScanCancelled:
            # As in scan(): keep the work done; ancestors' aggregates are fixed by the next scan.
            if self.w is not None:
                try:
                    self.w.commit()
                except sqlite3.Error:
                    log.exception("failed to commit cancelled scan")
            raise
        except BaseException:
            if self.w is not None:
                try:
                    self.w.rollback()
                except sqlite3.Error:
                    log.exception("failed to roll back scan transaction")
            raise
        finally:
            self._close()

    def reconcile_child(self, parent_id: int, os_name: str) -> None:
        """Bring the cache in line with disk for one child of ``parent_id``.

        Used after file operations: stats the child, inserts/updates/deletes
        its row (rescanning its subtree if it is a directory) and propagates
        the aggregate change to the ancestors only.
        """
        self.conn = self.db.connect()
        self.lister = Lister(1)
        self._detect_moves = False
        try:
            chain = ancestors(self.conn, parent_id)
            if not chain or chain[0]["parent_id"] is not None:
                raise ValueError("parent entry not found")
            parent_path = fs_path(self.root_path, chain)
            rel_parent = "/" + "/".join(r["name"] for r in chain[1:])
            path = os.path.join(parent_path, os_name)
            self.w = _Writer(self.conn)
            old = find_child(self.conn, parent_id, os_name)
            old_totals = Totals.of_row(old)
            try:
                st: os.stat_result | None = os.lstat(path)
            except FileNotFoundError:
                st = None
            if st is None:
                if old is not None:
                    self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                    self.w.flush()
                    propagate_delta(self.conn, parent_id, Totals() - old_totals, child_delta=-1)
                self.w.commit()
                return
            etype = classify(st.st_mode)
            display, raw = split_name(os_name)
            existed = old is not None
            if old is not None and old["excluded"]:
                self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                old = None
            if etype == "d":
                if old is not None and old["entry_type"] == "d":
                    new_totals = self._scan_tree(old["id"], path, os.path.join(rel_parent, display), old, st)
                    if old["name"] != display or old["name_raw"] != raw:
                        self.w.execute("UPDATE entries SET name=?, name_raw=? WHERE id=?", (display, raw, old["id"]))
                else:
                    if old is not None:
                        self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                    new_id = self._insert_dir(parent_id, display, raw, st)
                    new_totals = self._scan_tree(new_id, path, os.path.join(rel_parent, display), None, st)
            else:
                item = Item(os_name, st, None, _readlink(path) if etype == "l" else None)
                values = self._file_values(item, display, raw)
                if old is not None and old["entry_type"] != "d":
                    self.w.updates.append((*values, old["id"]))
                else:
                    if old is not None:
                        self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                    self.w.inserts.append((self.root_id, parent_id, *values))
                new_totals = _totals_of_values(values)
            self.w.flush()
            propagate_delta(self.conn, parent_id, new_totals - old_totals, child_delta=0 if existed else 1)
            self.w.commit()
        except BaseException:
            if self.w is not None:
                self.w.rollback()
            raise
        finally:
            self._close()

    def refresh_dir(self, entry_id: int) -> int:
        """Shallow refresh: re-list one directory and reconcile its direct children.

        Used before showing a directory. Files are measured; existing
        subdirectories keep their cached aggregates and are not descended
        into; new subdirectories are inserted as ``pending`` (size unknown
        until the next scan). The directory's aggregates are recomputed from
        its children and the change is propagated to its ancestors. If the
        directory cannot be listed the cache is left untouched. Returns the
        number of changed rows.
        """
        self.conn = self.db.connect()
        self.lister = Lister(1)  # no read-ahead: children are never listed
        self._detect_moves = False
        try:
            row = self.conn.execute(f"SELECT {ENTRY_COLUMNS} FROM entries WHERE id = ?", (entry_id,)).fetchone()
            if row is None or row["root_id"] != self.root_id or row["entry_type"] != "d" or row["excluded"]:
                return 0
            chain = ancestors(self.conn, entry_id)
            if not chain or chain[0]["parent_id"] is not None:
                return 0
            path = fs_path(self.root_path, chain)
            rel = "/" + "/".join(r["name"] for r in chain[1:]) if len(chain) > 1 else ""
            try:
                st = os.lstat(path)
            except OSError:
                return 0
            if not stat.S_ISDIR(st.st_mode):
                return 0
            self.w = _Writer(self.conn)
            frame = self._open(entry_id, path, rel, row, st)
            if frame.error is not None or frame.vanished:
                self.w.rollback()
                return 0
            self.w.flush()
            agg = self.conn.execute(
                """
                SELECT COALESCE(SUM(total_size), 0), COALESCE(SUM(file_count), 0),
                       COALESCE(SUM(CASE WHEN entry_type = 'd' AND excluded = 0 THEN dir_count + 1 ELSE 0 END), 0),
                       COALESCE(SUM(error_count + (error IS NOT NULL)), 0), COUNT(*)
                FROM entries WHERE parent_id = ?
                """,
                (entry_id,),
            ).fetchone()
            new = Totals(agg[0], agg[1], agg[2], agg[3])
            old = Totals(row["total_size"], row["file_count"], row["dir_count"], row["error_count"] + (1 if row["error"] else 0))
            values = (new.size, new.files, new.dirs, new.errors, agg[4],
                      st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev, st.st_mode)  # fmt: skip
            current = (row["total_size"], row["file_count"], row["dir_count"], row["error_count"], row["child_count"],
                       row["size_bytes"], row["mtime_ns"], row["inode"], row["device"], row["mode"])  # fmt: skip
            if values != current or row["error"] is not None:
                self.w.execute(
                    "UPDATE entries SET total_size=?, file_count=?, dir_count=?, error_count=?, child_count=?, "
                    "size_bytes=?, mtime_ns=?, inode=?, device=?, mode=?, error=NULL WHERE id=?",
                    (*values, entry_id),
                )
                self.progress.changes += 1
            delta = new - old
            if row["parent_id"] is not None and not delta.is_zero():
                propagate_delta(self.conn, row["parent_id"], delta)
            self.w.commit()
            return self.progress.changes
        except BaseException:
            if self.w is not None:
                self.w.rollback()
            raise
        finally:
            self._close()

    # --------------------------------------------------------------- internals

    def _close(self) -> None:
        if self.lister is not None:
            self.lister.close()
            self.lister = None
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        self.w = None

    def _estimate(self, top: sqlite3.Row | None) -> int | None:
        if top is not None and not top["pending"] and (top["file_count"] + top["dir_count"]) > 0:
            return int(top["file_count"] + top["dir_count"] + top["child_count"] // 4)
        try:
            if os.path.ismount(self.root_path):
                vfs = os.statvfs(self.root_path)
                used = vfs.f_files - vfs.f_ffree
                if used > 0:
                    return int(used)
        except OSError:
            pass
        return None

    def _emit(self, force: bool = False) -> None:
        if self.progress_cb is None:
            return
        now = time.monotonic()
        if force or now - self._last_progress >= PROGRESS_SECONDS:
            self._last_progress = now
            try:
                self.progress_cb(self.progress)
            except Exception:  # progress reporting must never break a scan
                log.exception("progress callback failed")

    def _excluded(self, display: str, rel: str) -> bool:
        for pattern in self.exclude:
            target = rel if "/" in pattern else display
            if fnmatch.fnmatchcase(target, pattern):
                return True
        return False

    def _insert_dir(self, parent_id: int, display: str, raw: bytes | None, st: os.stat_result) -> int:
        assert self.w is not None
        cur = self.w.execute(
            _DIR_INSERT,
            (self.root_id, parent_id, display, raw, st.st_mtime_ns, st.st_ino, st.st_dev, st.st_mode, st.st_size),
        )
        self.progress.changes += 1
        return int(cur.lastrowid or 0)

    def _write_excluded(self, parent_id: int, item: Item, display: str, raw: bytes | None, old: sqlite3.Row | None) -> None:
        """Record a size-less placeholder for an entry matched by an exclude pattern."""
        assert self.w is not None
        st = item.st
        etype = classify(st.st_mode) if st is not None else "o"
        values = (display, raw, etype, "", 0, 0, 0, st.st_mtime_ns if st is not None else 0,
                  st.st_ino if st is not None else None, st.st_dev if st is not None else None,
                  st.st_mode if st is not None else None, None, None)  # fmt: skip
        if old is not None and old["excluded"]:
            if any(old[f] != v for f, v in zip(_FILE_FIELDS, values, strict=True)):
                self.w.updates.append((*values, old["id"]))
                self.w.ops += 1
                self.progress.changes += 1
            return
        if old is not None:
            # Previously indexed: dropping the row cascades to its cached subtree.
            self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
        self.w.execute(_EXCLUDED_INSERT, (self.root_id, parent_id, *values))
        self.progress.changes += 1

    def _file_values(self, item: Item, display: str, raw: bytes | None) -> tuple[object, ...]:
        """Row values (in _FILE_FIELDS order) for a non-directory item."""
        st = item.st
        if st is None:
            assert item.error is not None
            return (display, raw, "o", "", 0, 0, 0, 0, None, None, None, None, describe_error(item.error))
        etype = classify(st.st_mode)
        if etype == "f":
            size, total, files, ext = st.st_size, st.st_size, 1, extension(display)
        elif etype == "l":
            size, total, files, ext = st.st_size, 0, 0, ""
        else:
            size, total, files, ext = 0, 0, 1, ""
        target = split_name(item.link_target)[0] if item.link_target is not None else None
        return (display, raw, etype, ext, size, total, files, st.st_mtime_ns, st.st_ino, st.st_dev, st.st_mode, target, None)

    def _find_moved_dir(self, st: os.stat_result) -> sqlite3.Row | None:
        assert self.conn is not None
        for row in self.conn.execute(
            f"SELECT {ENTRY_COLUMNS} FROM entries WHERE root_id = ? AND device = ? AND inode = ? AND entry_type = 'd' "
            "AND excluded = 0",
            (self.root_id, st.st_dev, st.st_ino),
        ):
            if row["parent_id"] is not None and row["id"] not in self._claimed:
                return row
        return None

    def _open(self, entry_id: int, path: str, rel: str, row: sqlite3.Row | None, st: os.stat_result | None) -> _Frame:
        """List a directory and reconcile its direct children."""
        assert self.w is not None and self.lister is not None and self.conn is not None
        if self.cancel.is_set():
            raise ScanCancelled()
        frame = _Frame(entry_id, path, rel, row, st)
        self._claimed.add(entry_id)
        self.progress.dirs += 1
        self.progress.current_path = rel or "/"
        listing = self.lister.get(path, on_slow=self.w.commit)
        if listing.error is not None:
            exc = listing.error
            if exc.errno in _VANISHED and rel:
                frame.vanished = True
            else:
                frame.error = exc
                self.progress.errors += 1
                if exc.errno in _DENIED:
                    # Nothing below an unreadable directory is known; drop any
                    # previously cached children rather than show stale data.
                    cur = self.w.execute("DELETE FROM entries WHERE parent_id = ?", (entry_id,))
                    self.progress.changes += max(0, cur.rowcount)
                log.info(
                    "directory not readable", extra={"root_id": self.root_id, "path": rel or "/", "error": describe_error(exc)}
                )
            return frame

        existing: dict[bytes, sqlite3.Row] = {}
        if row is not None:
            for child in self.conn.execute(f"SELECT {ENTRY_COLUMNS} FROM entries WHERE parent_id = ?", (entry_id,)):
                existing[name_key(child["name"], child["name_raw"])] = child

        for item in listing.items:
            display, raw = split_name(item.name)
            child_rel = f"{rel}/{display}"
            old = existing.pop(name_key(display, raw), None)
            if self.exclude and self._excluded(display, child_rel):
                if item.st is None and item.error is not None and item.error.errno in _VANISHED:
                    if old is not None:
                        existing[name_key(display, raw)] = old  # treat as missing below
                    continue
                self._write_excluded(entry_id, item, display, raw, old)
                frame.child_count += 1
                continue
            if old is not None and old["excluded"]:
                # No longer excluded: drop the placeholder and index it afresh.
                self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                self.progress.changes += 1
                old = None
            if item.st is None and item.error is not None and item.error.errno in _VANISHED:
                if old is not None:
                    existing[name_key(display, raw)] = old  # treat as missing below
                continue
            frame.child_count += 1
            etype = classify(item.st.st_mode) if item.st is not None else "o"
            child_path = os.path.join(path, item.name)
            if etype == "d":
                assert item.st is not None
                if old is not None and old["entry_type"] == "d":
                    child_id, child_row = old["id"], old
                else:
                    if old is not None:
                        self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                        self.progress.changes += 1
                    moved = self._find_moved_dir(item.st) if self._detect_moves else None
                    if moved is not None:
                        self.w.execute(
                            "UPDATE entries SET parent_id = ?, name = ?, name_raw = ? WHERE id = ?",
                            (entry_id, display, raw, moved["id"]),
                        )
                        self._missing_dirs.pop(moved["id"], None)
                        self.progress.changes += 1
                        child_id, child_row = moved["id"], moved
                    else:
                        child_id, child_row = self._insert_dir(entry_id, display, raw, item.st), None
                self._claimed.add(child_id)
                frame.subdirs.append((child_id, child_path, child_rel, child_row, item.st))
                self.lister.prefetch(child_path)
                continue

            values = self._file_values(item, display, raw)
            if old is not None and old["entry_type"] != "d":
                if any(old[f] != v for f, v in zip(_FILE_FIELDS, values, strict=True)):
                    self.w.updates.append((*values, old["id"]))
                    self.w.ops += 1
                    self.progress.changes += 1
            else:
                if old is not None:
                    self.w.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                self.w.inserts.append((self.root_id, entry_id, *values))
                self.w.ops += 1
                self.progress.changes += 1
            totals = _totals_of_values(values)
            frame.acc.size += totals.size
            frame.acc.files += totals.files
            frame.acc.errors += totals.errors
            if etype == "l":
                self.progress.links += 1
            elif etype == "f":
                self.progress.files += 1
                self.progress.bytes += totals.size
            else:
                self.progress.others += 1
            if totals.errors:
                self.progress.errors += 1

        for old in existing.values():
            if old["entry_type"] == "d" and self._detect_moves:
                self._missing_dirs[old["id"]] = entry_id
            else:
                self.w.deletes.append((old["id"],))
                self.w.ops += 1
            self.progress.changes += 1
        self.w.maybe_commit()
        self._emit()
        return frame

    def _finish(self, frame: _Frame) -> Totals:
        """Write a directory's aggregates; return its contribution to the parent."""
        assert self.w is not None
        row = frame.row
        if frame.vanished:
            self.w.execute("DELETE FROM entries WHERE id = ?", (frame.entry_id,))
            self.progress.changes += 1
            return Totals()
        err_text = describe_error(frame.error) if frame.error is not None else None
        if frame.error is not None and frame.error.errno not in _DENIED and row is not None:
            # Transient failure: keep the last known (measured) aggregates.
            size, files, dirs, errors, children = (row["total_size"], row["file_count"], row["dir_count"],
                                                   row["error_count"], row["child_count"])  # fmt: skip
        else:
            size, files, dirs, errors, children = (frame.acc.size, frame.acc.files, frame.acc.dirs,
                                                   frame.acc.errors, frame.child_count)  # fmt: skip
        st = frame.st
        new = {
            "size_bytes": st.st_size if st is not None else (row["size_bytes"] if row is not None else 0),
            "total_size": size,
            "file_count": files,
            "dir_count": dirs,
            "error_count": errors,
            "child_count": children,
            "mtime_ns": st.st_mtime_ns if st is not None else (row["mtime_ns"] if row is not None else 0),
            "inode": st.st_ino if st is not None else (row["inode"] if row is not None else None),
            "device": st.st_dev if st is not None else (row["device"] if row is not None else None),
            "mode": st.st_mode if st is not None else (row["mode"] if row is not None else None),
            "error": err_text,
            "pending": 0,
        }
        if row is None or any(row[k] != v for k, v in new.items()):
            cols = ", ".join(f"{k} = ?" for k in new)
            self.w.execute(f"UPDATE entries SET {cols} WHERE id = ?", (*new.values(), frame.entry_id))
            if row is not None:
                self.progress.changes += 1
        self.w.maybe_commit()
        return Totals(size, files, dirs + 1, errors + (1 if err_text else 0))

    def _scan_tree(self, entry_id: int, path: str, rel: str, row: sqlite3.Row | None, st: os.stat_result) -> Totals:
        """Depth-first reconcile of the subtree at ``entry_id``; returns its totals."""
        stack = [self._open(entry_id, path, rel, row, st)]
        result = Totals()
        while stack:
            frame = stack[-1]
            if frame.error is None and not frame.vanished and frame.next < len(frame.subdirs):
                child_id, child_path, child_rel, child_row, child_st = frame.subdirs[frame.next]
                frame.next += 1
                stack.append(self._open(child_id, child_path, child_rel, child_row, child_st))
                continue
            stack.pop()
            totals = self._finish(frame)
            if frame.vanished and stack:
                stack[-1].child_count -= 1
            if stack:
                parent = stack[-1].acc
                parent.size += totals.size
                parent.files += totals.files
                parent.dirs += totals.dirs
                parent.errors += totals.errors
            else:
                result = totals
        return result

    def _delete_missing_dirs(self) -> None:
        assert self.w is not None
        for dir_id, expected_parent in self._missing_dirs.items():
            if dir_id in self._claimed:
                continue
            # Only delete if it was not re-parented by a concurrent change.
            self.w.execute("DELETE FROM entries WHERE id = ? AND parent_id = ?", (dir_id, expected_parent))
            self.w.maybe_commit()
        self._missing_dirs.clear()


def _totals_of_values(values: tuple[object, ...]) -> Totals:
    # values are in _FILE_FIELDS order: total_size at 5, file_count at 6, error at 12.
    return Totals(int(values[5] or 0), int(values[6] or 0), 0, 1 if values[12] else 0)  # type: ignore[call-overload]


def _readlink(path: str) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None
