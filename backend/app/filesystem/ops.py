"""Filesystem mutations: delete, rename, move, copy, create directory.

This module is the only place DiskScope modifies the filesystem. It is
deliberately separate from the scanner/browse/search code paths, which are
read-only.

Every operation:
1. resolves targets from cache entry ids (never client paths),
2. requires the root(s) to allow writes,
3. re-verifies each target on disk against the cache,
4. refuses to overwrite unless explicitly asked, and never replaces
   directories,
5. updates the cache for exactly the affected entries and propagates
   aggregate changes up the ancestor chain, then notifies clients.
"""

from __future__ import annotations

import errno
import logging
import os
import shutil
import stat
import uuid
from typing import Any

from app.db.connection import Database, transaction
from app.db.tree import Totals, find_child, propagate_delta
from app.scanner import Scanner
from app.services.errors import Conflict, Forbidden, Invalid, ServiceError
from app.services.events import EventBus
from app.services.jobs import Job, JobManager
from app.services.roots_service import Root, RootsService

from .names import InvalidName, extension, split_name, validate_new_name
from .paths import Resolved, check_contained, is_dir, resolve, verify_on_disk

log = logging.getLogger("app.fileops")

CHUNK = 8 * 1024 * 1024
_O_NOFOLLOW = os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _lexists(path: str) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


class FileOps:
    def __init__(self, db: Database, roots: RootsService, jobs: JobManager, bus: EventBus):
        self.db = db
        self.roots = roots
        self.jobs = jobs
        self.bus = bus

    # ---------------------------------------------------------------- helpers

    def _reconcile(self, root: Root, parent_id: int, os_name: str) -> None:
        Scanner(self.db, root.id, root.path, threads=1).reconcile_child(parent_id, os_name)

    def _changed(self, root_id: int, *dir_ids: int) -> None:
        self.bus.publish("cache_changed", {"root_id": root_id, "dir_ids": sorted(set(dir_ids))})

    def _resolve_many(self, ids: list[int], *, writable: bool) -> list[Resolved]:
        if not ids:
            raise Invalid("No items selected")
        if len(ids) > 10_000:
            raise Invalid("Too many items selected")
        seen: set[int] = set()
        out = []
        with self.db.session() as conn:
            for entry_id in ids:
                if entry_id in seen:
                    continue
                seen.add(entry_id)
                res = resolve(conn, self.roots, entry_id, writable=writable)
                if res.is_top:
                    raise Forbidden("The root directory itself cannot be modified")
                out.append(res)
        return out

    def _resolve_dest(self, dest_id: int) -> Resolved:
        with self.db.session() as conn:
            dest = resolve(conn, self.roots, dest_id, writable=True)
        if dest.row["entry_type"] != "d":
            raise Invalid("Destination is not a directory")
        verify_on_disk(dest)
        return dest

    @staticmethod
    def _check_not_inside(src: Resolved, dest: Resolved) -> None:
        if src.row["entry_type"] == "d" and any(r["id"] == src.row["id"] for r in dest.chain):
            raise Invalid(f"Cannot put '{src.row['name']}' inside itself")

    @staticmethod
    def _check_target(dst: str, overwrite: bool, src_is_dir: bool, name: str) -> os.stat_result | None:
        existing = _lexists(dst)
        if existing is None:
            return None
        if not overwrite:
            raise Conflict(f"'{name}' already exists in the destination", code="exists", details={"name": name})
        if stat.S_ISDIR(existing.st_mode) or src_is_dir:
            raise Conflict(f"Cannot replace '{name}': directories are never overwritten", code="exists_dir")
        return existing

    # ----------------------------------------------------------------- delete

    def delete(self, ids: list[int], *, recursive: bool, actor: str) -> dict[str, Any]:
        targets = self._resolve_many(ids, writable=True)
        deleted: list[int] = []
        errors: list[dict[str, Any]] = []
        for t in targets:
            try:
                st = verify_on_disk(t)
                if is_dir(st):
                    if recursive:
                        shutil.rmtree(t.path)
                    else:
                        try:
                            os.rmdir(t.path)
                        except OSError as exc:
                            if exc.errno in (errno.ENOTEMPTY, errno.EEXIST):
                                raise Conflict(f"'{t.row['name']}' is not empty", code="not_empty") from exc
                            raise
                else:
                    os.unlink(t.path)
                deleted.append(t.row["id"])
                log.info("delete", extra={"actor": actor, "root_id": t.root.id, "path": t.path, "recursive": recursive})
            except ServiceError as exc:
                errors.append({"id": t.row["id"], "name": t.row["name"], "code": exc.code, "message": exc.message})
            except OSError as exc:
                log.warning("delete failed", extra={"actor": actor, "path": t.path, "error": str(exc)})
                errors.append({"id": t.row["id"], "name": t.row["name"], "code": "os_error",
                               "message": f"{exc.strerror or exc}"})  # fmt: skip
            finally:
                # Also after partial failures (e.g. rmtree stopped half-way).
                self._reconcile(t.root, t.row["parent_id"], t.os_name)
        for root_id in {t.root.id for t in targets}:
            self._changed(root_id, *[t.row["parent_id"] for t in targets if t.root.id == root_id])
        return {"deleted": deleted, "errors": errors}

    # ----------------------------------------------------------------- rename

    def rename(self, entry_id: int, new_name: str, *, overwrite: bool, actor: str) -> dict[str, Any]:
        (t,) = self._resolve_many([entry_id], writable=True)
        try:
            validate_new_name(new_name)
        except InvalidName as exc:
            raise Invalid(str(exc)) from exc
        src_st = verify_on_disk(t)
        if new_name == t.os_name:
            return {"id": entry_id}
        dst = os.path.join(t.parent_path, new_name)
        check_contained(t.root.path, dst)
        existing = _lexists(dst)
        replaced = False
        if existing is not None and not os.path.samestat(existing, src_st):  # case-only renames are fine
            self._check_target(dst, overwrite, is_dir(src_st), new_name)
            replaced = True
        os.rename(t.path, dst)
        log.info("rename", extra={"actor": actor, "root_id": t.root.id, "path": t.path, "new_name": new_name})
        display, raw = split_name(new_name)
        with self.db.session() as conn, transaction(conn):
            if replaced:
                old = find_child(conn, t.row["parent_id"], new_name)
                if old is not None and old["id"] != entry_id:
                    conn.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                    propagate_delta(conn, t.row["parent_id"], Totals() - Totals.of_row(old), child_delta=-1)
            ext = extension(display) if t.row["entry_type"] == "f" else ""
            conn.execute("UPDATE entries SET name = ?, name_raw = ?, ext = ? WHERE id = ?", (display, raw, ext, entry_id))
        self._changed(t.root.id, t.row["parent_id"])
        return {"id": entry_id}

    # ------------------------------------------------------------------ mkdir

    def mkdir(self, parent_id: int, name: str, *, actor: str) -> dict[str, Any]:
        with self.db.session() as conn:
            parent = resolve(conn, self.roots, parent_id, writable=True)
        if parent.row["entry_type"] != "d":
            raise Invalid("Parent is not a directory")
        try:
            validate_new_name(name)
        except InvalidName as exc:
            raise Invalid(str(exc)) from exc
        verify_on_disk(parent)
        path = os.path.join(parent.path, name)
        check_contained(parent.root.path, path)
        try:
            os.mkdir(path)
        except FileExistsError as exc:
            raise Conflict(f"'{name}' already exists", code="exists") from exc
        log.info("mkdir", extra={"actor": actor, "root_id": parent.root.id, "path": path})
        self._reconcile(parent.root, parent_id, name)
        self._changed(parent.root.id, parent_id)
        with self.db.session() as conn:
            row = find_child(conn, parent_id, name)
        return {"id": row["id"] if row is not None else None}

    # ------------------------------------------------------------- copy/move

    def _prepare(self, ids: list[int], dest_id: int, *, move: bool, overwrite: bool, new_name: str | None
                 ) -> tuple[list[Resolved], Resolved, list[str]]:  # fmt: skip
        sources = self._resolve_many(ids, writable=move)
        dest = self._resolve_dest(dest_id)
        if new_name is not None:
            if len(sources) != 1:
                raise Invalid("A new name can only be given when copying a single item")
            try:
                validate_new_name(new_name)
            except InvalidName as exc:
                raise Invalid(str(exc)) from exc
        names = []
        for src in sources:
            self._check_not_inside(src, dest)
            name = new_name or src.os_name
            if move and src.row["parent_id"] == dest.row["id"] and name == src.os_name:
                raise Invalid(f"'{src.row['name']}' is already in this directory")
            src_st = verify_on_disk(src)
            dst = os.path.join(dest.path, name)
            check_contained(dest.root.path, dst)
            existing = _lexists(dst)
            if existing is not None and os.path.samestat(existing, src_st):
                raise Conflict(f"'{name}' already exists in the destination", code="exists", details={"name": name})
            self._check_target(dst, overwrite, is_dir(src_st), name)
            names.append(name)
        return sources, dest, names

    def copy(self, ids: list[int], dest_id: int, *, overwrite: bool, actor: str, new_name: str | None = None) -> Job:
        sources, dest, names = self._prepare(ids, dest_id, move=False, overwrite=overwrite, new_name=new_name)

        def run(job: Job) -> dict[str, Any]:
            job.bytes_total = sum(s.row["total_size"] for s in sources)
            job.items_total = sum(s.row["file_count"] + s.row["dir_count"] + 1 for s in sources)
            copied = []
            try:
                for src, name in zip(sources, names, strict=True):
                    job.check()
                    verify_on_disk(src)
                    dst = os.path.join(dest.path, name)
                    self._check_target(dst, overwrite, src.row["entry_type"] == "d", name)
                    self._copy_entry(src.path, dst, job)
                    copied.append(name)
                    log.info("copy", extra={"actor": actor, "src": src.path, "dst": dst})
            finally:
                for name in names:
                    self._reconcile(dest.root, dest.row["id"], name)
                self._changed(dest.root.id, dest.row["id"])
            return {"copied": copied}

        desc = f"Copy {len(sources)} item(s) to {dest.row['name'] or dest.root.name}"
        return self.jobs.submit("copy", desc, run)

    def move(self, ids: list[int], dest_id: int, *, overwrite: bool, actor: str) -> Job:
        sources, dest, names = self._prepare(ids, dest_id, move=True, overwrite=overwrite, new_name=None)

        def run(job: Job) -> dict[str, Any]:
            job.bytes_total = sum(s.row["total_size"] for s in sources)
            job.items_total = len(sources)
            moved = []
            for src, name in zip(sources, names, strict=True):
                job.check()
                src_st = verify_on_disk(src)
                dst = os.path.join(dest.path, name)
                replaced = self._check_target(dst, overwrite, is_dir(src_st), name) is not None
                job.current = src.row["name"]
                try:
                    os.rename(src.path, dst)
                    renamed = True
                except OSError as exc:
                    if exc.errno != errno.EXDEV:
                        raise
                    renamed = False
                if renamed:
                    job.advance(src.row["total_size"], 1)
                    if src.root.id == dest.root.id:
                        self._cache_move(src, dest, name, replaced)
                    else:
                        self._reconcile(src.root, src.row["parent_id"], src.os_name)
                        self._reconcile(dest.root, dest.row["id"], name)
                else:
                    # Different filesystem: copy, then remove the source.
                    try:
                        self._copy_entry(src.path, dst, job)
                    finally:
                        self._reconcile(dest.root, dest.row["id"], name)
                    if is_dir(src_st):
                        shutil.rmtree(src.path)
                    else:
                        os.unlink(src.path)
                    self._reconcile(src.root, src.row["parent_id"], src.os_name)
                    job.advance(0, 1)
                log.info("move", extra={"actor": actor, "src": src.path, "dst": dst})
                moved.append(name)
                self._changed(src.root.id, src.row["parent_id"])
            self._changed(dest.root.id, dest.row["id"])
            return {"moved": moved}

        desc = f"Move {len(sources)} item(s) to {dest.row['name'] or dest.root.name}"
        return self.jobs.submit("move", desc, run)

    def _cache_move(self, src: Resolved, dest: Resolved, name: str, replaced: bool) -> None:
        """Re-parent a cached entry in place (same root, rename(2) succeeded)."""
        display, raw = split_name(name)
        with self.db.session() as conn, transaction(conn):
            if replaced:
                old = find_child(conn, dest.row["id"], name)
                if old is not None and old["id"] != src.row["id"]:
                    conn.execute("DELETE FROM entries WHERE id = ?", (old["id"],))
                    propagate_delta(conn, dest.row["id"], Totals() - Totals.of_row(old), child_delta=-1)
            row = conn.execute("SELECT * FROM entries WHERE id = ?", (src.row["id"],)).fetchone()
            totals = Totals.of_row(row)
            propagate_delta(conn, src.row["parent_id"], Totals() - totals, child_delta=-1)
            conn.execute(
                "UPDATE entries SET parent_id = ?, name = ?, name_raw = ? WHERE id = ?",
                (dest.row["id"], display, raw, src.row["id"]),
            )
            propagate_delta(conn, dest.row["id"], totals, child_delta=1)

    # ------------------------------------------------------------ copy engine

    def _copy_entry(self, src: str, dst: str, job: Job) -> None:
        st = os.lstat(src)
        if stat.S_ISREG(st.st_mode):
            # Files clean up their own partial output; an existing target is
            # replaced atomically only after the copy completed.
            self._copy_file(src, dst, job, replace=_lexists(dst) is not None)
            return
        if stat.S_ISDIR(st.st_mode):
            os.mkdir(dst)
        elif stat.S_ISLNK(st.st_mode):
            os.symlink(os.readlink(src), dst)
            job.advance(0, 1)
            return
        else:
            raise Invalid("Special files (devices, sockets, FIFOs) cannot be copied")
        # Only reached for a directory this call created itself.
        try:
            self._copy_tree(src, dst, job)
        except BaseException:
            self._cleanup(dst)
            raise

    @staticmethod
    def _cleanup(path: str) -> None:
        st = _lexists(path)
        if st is None:
            return
        try:
            if stat.S_ISDIR(st.st_mode):
                shutil.rmtree(path)
            else:
                os.unlink(path)
        except OSError:
            log.warning("could not clean up partial copy", extra={"path": path})

    def _copy_tree(self, src: str, dst: str, job: Job) -> None:
        """Copy the contents of ``src`` into the (new, empty) directory ``dst``."""
        pending = [(src, dst)]
        made = [(src, dst)]
        while pending:
            s, d = pending.pop()
            with os.scandir(s) as it:
                for de in it:
                    job.check()
                    sp, dp = os.path.join(s, de.name), os.path.join(d, de.name)
                    est = de.stat(follow_symlinks=False)
                    if stat.S_ISDIR(est.st_mode):
                        os.mkdir(dp)
                        pending.append((sp, dp))
                        made.append((sp, dp))
                        job.advance(0, 1, sp)
                    elif stat.S_ISLNK(est.st_mode):
                        os.symlink(os.readlink(sp), dp)
                        job.advance(0, 1)
                    elif stat.S_ISREG(est.st_mode):
                        self._copy_file(sp, dp, job)
                    else:
                        job.result["skipped_special"] = int(job.result.get("skipped_special", 0)) + 1
        for s, d in reversed(made):
            try:
                shutil.copystat(s, d, follow_symlinks=False)
            except OSError:
                pass
        job.advance(0, 1)

    def _copy_file(self, src: str, dst: str, job: Job, replace: bool = False) -> None:
        target = os.path.join(os.path.dirname(dst), f".diskscope-{uuid.uuid4().hex}.tmp") if replace else dst
        sfd = os.open(src, os.O_RDONLY | _O_NOFOLLOW)
        created = False
        try:
            dfd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600)
            created = True
            try:
                job.current = src
                while True:
                    job.check()
                    buf = os.read(sfd, CHUNK)
                    if not buf:
                        break
                    view = memoryview(buf)
                    while view:
                        written = os.write(dfd, view)
                        view = view[written:]
                    job.advance(len(buf))
            finally:
                os.close(dfd)
            shutil.copystat(src, target, follow_symlinks=False)
            if replace:
                os.replace(target, dst)
        except BaseException:
            if created:
                try:
                    os.unlink(target)
                except OSError:
                    pass
            raise
        finally:
            os.close(sfd)
        job.advance(0, 1)
