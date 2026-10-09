from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from app.db.tree import get_root_entry
from app.scanner import ScanAborted, ScanCancelled, Scanner
from tests.conftest import GB, MB, add_root, is_root_user, make_file, rows_by_path


def scan(db, root_id, path, force=False, threads=4, **kw):
    return Scanner(db, root_id, str(path), threads=threads, **kw).scan(force=force)


@pytest.fixture
def spec_tree(fsroot: Path) -> Path:
    """The tree from the build specification (sparse files)."""
    make_file(fsroot / "a.txt", 10 * MB)
    make_file(fsroot / "b.iso", 4 * GB)
    make_file(fsroot / "movies" / "movie1.mkv", 2 * GB)
    make_file(fsroot / "movies" / "movie2.mkv", 3 * GB)
    make_file(fsroot / "movies" / "old" / "movie3.mkv", 1 * GB)
    return fsroot


def test_spec_tree_aggregates(db, spec_tree):
    rid = add_root(db, spec_tree)
    progress = scan(db, rid, spec_tree)
    rows = rows_by_path(db, rid)

    assert rows["/"]["total_size"] == 10 * MB + 10 * GB
    assert rows["/"]["file_count"] == 5
    assert rows["/"]["dir_count"] == 2
    assert rows["/"]["child_count"] == 3
    assert rows["/movies"]["total_size"] == 6 * GB
    assert rows["/movies"]["file_count"] == 3
    assert rows["/movies"]["dir_count"] == 1
    assert rows["/movies/old"]["total_size"] == 1 * GB
    assert rows["/movies/old"]["file_count"] == 1
    assert rows["/b.iso"]["total_size"] == 4 * GB
    assert rows["/b.iso"]["ext"] == "iso"
    assert rows["/b.iso"]["file_count"] == 1
    assert all(not r["pending"] for r in rows.values())
    assert progress.files == 5 and progress.dirs == 3


@pytest.mark.parametrize("threads", [1, 4])
def test_single_and_multi_threaded_agree(db, spec_tree, threads):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree, threads=threads)
    assert rows_by_path(db, rid)["/"]["total_size"] == 10 * MB + 10 * GB


def test_rescan_without_changes_writes_nothing(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    before = {p: tuple(r) for p, r in rows_by_path(db, rid).items()}
    progress = scan(db, rid, spec_tree)
    assert progress.changes == 0
    assert {p: tuple(r) for p, r in rows_by_path(db, rid).items()} == before


def test_incremental_add_modify_delete(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    ids_before = {p: r["id"] for p, r in rows_by_path(db, rid).items()}

    make_file(spec_tree / "movies" / "old" / "new.mkv", 500 * MB)  # add file
    make_file(spec_tree / "movies" / "movie1.mkv", 1 * GB)  # shrink file
    os.remove(spec_tree / "a.txt")  # delete file
    make_file(spec_tree / "newdir" / "sub" / "x.bin", 7 * MB)  # add nested dirs

    progress = scan(db, rid, spec_tree)
    rows = rows_by_path(db, rid)
    assert progress.changes > 0
    assert "/a.txt" not in rows
    assert rows["/movies/old"]["total_size"] == 1 * GB + 500 * MB
    assert rows["/movies/old"]["file_count"] == 2
    assert rows["/movies"]["total_size"] == 1 * GB + 3 * GB + 1 * GB + 500 * MB
    assert rows["/newdir"]["total_size"] == 7 * MB
    assert rows["/newdir"]["dir_count"] == 1
    assert rows["/"]["file_count"] == 6
    assert rows["/"]["total_size"] == 4 * GB + 5 * GB + 500 * MB + 7 * MB
    # Unchanged rows keep their identity.
    assert rows["/movies"]["id"] == ids_before["/movies"]
    assert rows["/movies/movie1.mkv"]["id"] == ids_before["/movies/movie1.mkv"]


def test_delete_directory(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    import shutil

    shutil.rmtree(spec_tree / "movies")
    scan(db, rid, spec_tree)
    rows = rows_by_path(db, rid)
    assert not any(p.startswith("/movies") for p in rows)
    assert rows["/"]["total_size"] == 10 * MB + 4 * GB
    assert rows["/"]["dir_count"] == 0
    with db.session() as c:
        # FTS index follows cascaded deletes.
        hits = c.execute("SELECT count(*) FROM entries_fts WHERE entries_fts MATCH '\"movie\"'").fetchone()[0]
    assert hits == 0


def test_renamed_directory_keeps_subtree_ids(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    before = rows_by_path(db, rid)
    os.rename(spec_tree / "movies", spec_tree / "films")
    scan(db, rid, spec_tree)
    after = rows_by_path(db, rid)
    assert "/movies" not in after
    assert after["/films"]["id"] == before["/movies"]["id"]
    assert after["/films/old/movie3.mkv"]["id"] == before["/movies/old/movie3.mkv"]["id"]
    assert after["/films"]["total_size"] == 6 * GB


def test_moved_directory_across_parents(db, spec_tree):
    rid = add_root(db, spec_tree)
    (spec_tree / "zzz").mkdir()
    scan(db, rid, spec_tree)
    before = rows_by_path(db, rid)
    os.rename(spec_tree / "movies" / "old", spec_tree / "zzz" / "old")
    scan(db, rid, spec_tree)
    after = rows_by_path(db, rid)
    assert after["/zzz/old"]["id"] == before["/movies/old"]["id"]
    assert "/movies/old" not in after
    assert after["/movies"]["total_size"] == 5 * GB
    assert after["/zzz"]["total_size"] == 1 * GB
    assert after["/"]["total_size"] == 10 * MB + 10 * GB


def test_file_replaced_by_directory(db, fsroot):
    make_file(fsroot / "thing", 100)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    os.remove(fsroot / "thing")
    make_file(fsroot / "thing" / "inner", 300)
    scan(db, rid, fsroot)
    rows = rows_by_path(db, rid)
    assert rows["/thing"]["entry_type"] == "d"
    assert rows["/thing"]["total_size"] == 300
    assert rows["/"]["file_count"] == 1


def test_symlinks_are_not_followed(db, fsroot):
    make_file(fsroot / "big" / "data.bin", 5 * MB)
    (fsroot / "link_to_big").symlink_to(fsroot / "big")
    (fsroot / "link_to_file").symlink_to(fsroot / "big" / "data.bin")
    (fsroot / "broken").symlink_to(fsroot / "does-not-exist")
    (fsroot / "loop").symlink_to(fsroot)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    rows = rows_by_path(db, rid)
    assert rows["/link_to_big"]["entry_type"] == "l"
    assert rows["/link_to_big"]["link_target"] == str(fsroot / "big")
    assert rows["/broken"]["entry_type"] == "l"
    assert rows["/loop"]["entry_type"] == "l"
    assert rows["/"]["total_size"] == 5 * MB  # no target sizes counted
    assert rows["/"]["file_count"] == 1  # links are not files
    assert rows["/"]["child_count"] == 5
    assert not any(p.startswith("/link_to_big/") or p.startswith("/loop/") for p in rows)


@pytest.mark.skipif(is_root_user(), reason="root bypasses permission checks")
def test_permission_denied_directory(db, fsroot):
    make_file(fsroot / "ok.txt", 1000)
    make_file(fsroot / "private" / "secret.txt", 9 * MB)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    os.chmod(fsroot / "private", 0)
    try:
        progress = scan(db, rid, fsroot)
    finally:
        os.chmod(fsroot / "private", 0o755)
    rows = rows_by_path(db, rid)
    assert rows["/private"]["error"] == "Permission denied"
    assert rows["/private"]["total_size"] == 0  # never fabricated
    assert "/private/secret.txt" not in rows
    assert rows["/"]["error_count"] == 1
    assert rows["/"]["total_size"] == 1000
    assert progress.errors == 1
    # Becomes readable again -> recovered on next scan.
    scan(db, rid, fsroot)
    rows = rows_by_path(db, rid)
    assert rows["/private"]["error"] is None
    assert rows["/private"]["total_size"] == 9 * MB
    assert rows["/"]["error_count"] == 0


def test_invalid_utf8_names(db, fsroot):
    raw = b"bad-\xff\xfename.txt"
    with open(os.path.join(os.fsencode(str(fsroot)), raw), "wb") as fh:
        fh.write(b"x" * 10)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    rows = rows_by_path(db, rid)
    row = next(r for p, r in rows.items() if p.startswith("/bad-"))
    assert bytes(row["name_raw"]) == raw
    assert "�" in row["name"]
    assert rows["/"]["total_size"] == 10
    # Rescan matches the row by exact bytes (no churn).
    assert scan(db, rid, fsroot).changes == 0


def test_exclude_patterns(db, fsroot):
    make_file(fsroot / "keep.txt", 10)
    make_file(fsroot / ".snapshot" / "huge", 10 * GB)
    make_file(fsroot / "a" / "tmp" / "x", 5)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot, exclude=[".snapshot", "/a/tmp"])
    rows = rows_by_path(db, rid)
    # Excluded entries are listed as size-less placeholders and never descended into.
    for path in ("/.snapshot", "/a/tmp"):
        assert rows[path]["excluded"] == 1 and rows[path]["entry_type"] == "d"
        assert rows[path]["total_size"] == 0 and rows[path]["child_count"] == 0
    assert "/.snapshot/huge" not in rows and "/a/tmp/x" not in rows
    assert rows["/"]["total_size"] == 10
    assert rows["/"]["file_count"] == 1 and rows["/"]["dir_count"] == 1  # only /a counts
    assert rows["/"]["child_count"] == 3 and rows["/"]["error_count"] == 0
    assert scan(db, rid, fsroot, exclude=[".snapshot", "/a/tmp"]).changes == 0


def test_exclude_toggle_replaces_placeholder_and_subtree(db, fsroot):
    make_file(fsroot / "keep.txt", 10)
    make_file(fsroot / "big" / "sub" / "x", 5 * MB)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    assert rows_by_path(db, rid)["/"]["total_size"] == 10 + 5 * MB

    scan(db, rid, fsroot, exclude=["big"])
    rows = rows_by_path(db, rid)
    assert rows["/big"]["excluded"] == 1 and rows["/big"]["total_size"] == 0
    assert "/big/sub" not in rows and "/big/sub/x" not in rows  # cached subtree dropped
    assert rows["/"]["total_size"] == 10

    scan(db, rid, fsroot)
    rows = rows_by_path(db, rid)
    assert rows["/big"]["excluded"] == 0
    assert rows["/big/sub/x"]["total_size"] == 5 * MB
    assert rows["/"]["total_size"] == 10 + 5 * MB and rows["/"]["child_count"] == 2


def test_excluded_file_placeholder(db, fsroot):
    make_file(fsroot / "keep.txt", 10)
    make_file(fsroot / "skip.log", 1 * MB)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot, exclude=["*.log"])
    rows = rows_by_path(db, rid)
    assert rows["/skip.log"]["excluded"] == 1 and rows["/skip.log"]["entry_type"] == "f"
    assert rows["/skip.log"]["total_size"] == 0 and rows["/skip.log"]["file_count"] == 0
    assert rows["/"]["total_size"] == 10 and rows["/"]["file_count"] == 1


def test_missing_root_aborts_and_keeps_cache(db, spec_tree, tmp_path):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    with pytest.raises(ScanAborted):
        scan(db, rid, tmp_path / "nope")
    assert rows_by_path(db, rid)["/"]["total_size"] == 10 * MB + 10 * GB


def test_empty_root_guard(db, spec_tree, tmp_path):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    import shutil

    for child in list(spec_tree.iterdir()):
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    with pytest.raises(ScanAborted):
        scan(db, rid, spec_tree)
    assert rows_by_path(db, rid)["/"]["file_count"] == 5
    scan(db, rid, spec_tree, force=True)
    assert rows_by_path(db, rid)["/"]["file_count"] == 0


def test_cancel_keeps_committed_rows(db, fsroot):
    for i in range(30):
        make_file(fsroot / f"d{i}" / "f.bin", 10)
    rid = add_root(db, fsroot)
    cancel = threading.Event()
    seen = []

    def on_progress(p):
        seen.append(p.dirs)

    scanner = Scanner(db, rid, str(fsroot), threads=1, cancel=cancel, progress=on_progress)
    cancel.set()
    with pytest.raises(ScanCancelled):
        scanner.scan()
    # A later full scan completes normally.
    scan(db, rid, fsroot)
    assert rows_by_path(db, rid)["/"]["file_count"] == 30


def test_reconcile_child_updates_ancestors(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    rows = rows_by_path(db, rid)
    old_id = rows["/movies/old"]["id"]

    make_file(spec_tree / "movies" / "old" / "extra.bin", 2 * GB)
    Scanner(db, rid, str(spec_tree)).reconcile_child(old_id, "extra.bin")
    rows = rows_by_path(db, rid)
    assert rows["/movies/old"]["total_size"] == 3 * GB
    assert rows["/movies/old"]["child_count"] == 2
    assert rows["/movies"]["total_size"] == 8 * GB
    assert rows["/movies"]["file_count"] == 4
    assert rows["/"]["total_size"] == 10 * MB + 12 * GB

    os.remove(spec_tree / "movies" / "old" / "extra.bin")
    Scanner(db, rid, str(spec_tree)).reconcile_child(old_id, "extra.bin")
    rows = rows_by_path(db, rid)
    assert rows["/movies/old"]["child_count"] == 1
    assert rows["/"]["total_size"] == 10 * MB + 10 * GB

    # Directory reconcile scans the subtree.
    make_file(spec_tree / "movies" / "new" / "deep" / "f", 100)
    Scanner(db, rid, str(spec_tree)).reconcile_child(rows["/movies"]["id"], "new")
    rows = rows_by_path(db, rid)
    assert rows["/movies/new"]["total_size"] == 100
    assert rows["/movies"]["dir_count"] == 3
    assert rows["/"]["dir_count"] == 4
    assert rows["/"]["file_count"] == 6

    # The incremental result equals a full rescan.
    snapshot = {p: (r["total_size"], r["file_count"], r["dir_count"], r["child_count"]) for p, r in rows.items()}
    scan(db, rid, spec_tree)
    rows = rows_by_path(db, rid)
    assert {p: (r["total_size"], r["file_count"], r["dir_count"], r["child_count"]) for p, r in rows.items()} == snapshot


def test_top_entry_exists_after_scan(db, fsroot):
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    with db.session() as c:
        top = get_root_entry(c, rid)
    assert top is not None and top["name"] == "" and top["entry_type"] == "d"


def test_write_lock_released_while_listing_is_slow(db, fsroot, monkeypatch):
    """A hung network mount must not block other writers (logins, file ops)."""
    import time

    from app.scanner import lister

    for i in range(3):
        make_file(fsroot / f"d{i}" / "f", 1)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    make_file(fsroot / "d0" / "new", 1)  # forces writes during the rescan

    real = lister.list_dir
    started = threading.Event()

    def slow(path):
        if path.endswith("d1"):
            started.set()
            time.sleep(1.5)
        return real(path)

    monkeypatch.setattr(lister, "list_dir", slow)
    t = threading.Thread(target=lambda: scan(db, rid, fsroot, threads=1))
    t.start()
    assert started.wait(10)
    time.sleep(0.4)  # past the slow-listing threshold
    other = db.connect()
    other.execute("PRAGMA busy_timeout = 200")
    t0 = time.monotonic()
    other.execute("INSERT INTO settings (key, value) VALUES ('probe', '1')")
    assert time.monotonic() - t0 < 0.5
    other.close()
    t.join(10)
    assert rows_by_path(db, rid)["/"]["file_count"] == 4


def _entry_id(db, rid, path):
    return rows_by_path(db, rid)[path]["id"]


def test_refresh_dir_is_shallow_and_propagates(db, fsroot):
    make_file(fsroot / "keep.txt", 10)
    make_file(fsroot / "d" / "a.bin", 100)
    make_file(fsroot / "d" / "gone.bin", 50)
    make_file(fsroot / "d" / "sub" / "x", 1000)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)

    (fsroot / "d" / "gone.bin").unlink()
    make_file(fsroot / "d" / "a.bin", 300)  # grew
    make_file(fsroot / "d" / "new.bin", 7)
    make_file(fsroot / "d" / "newsub" / "y", 5000)
    make_file(fsroot / "d" / "sub" / "z", 99)  # inside a child: must not be picked up

    changes = Scanner(db, rid, str(fsroot), threads=1).refresh_dir(_entry_id(db, rid, "/d"))
    assert changes > 0
    rows = rows_by_path(db, rid)
    assert "/d/gone.bin" not in rows
    assert rows["/d/a.bin"]["total_size"] == 300 and rows["/d/new.bin"]["total_size"] == 7
    assert rows["/d/newsub"]["pending"] == 1 and "/d/newsub/y" not in rows  # children not listed
    assert "/d/sub/z" not in rows and rows["/d/sub"]["total_size"] == 1000  # cached aggregates kept
    assert rows["/d"]["total_size"] == 300 + 7 + 1000
    assert rows["/d"]["file_count"] == 3 and rows["/d"]["dir_count"] == 2 and rows["/d"]["child_count"] == 4
    assert rows["/"]["total_size"] == 10 + 300 + 7 + 1000 and rows["/"]["file_count"] == 4 and rows["/"]["dir_count"] == 3

    # A full scan afterwards agrees and fills in the new subdirectory.
    scan(db, rid, fsroot)
    rows = rows_by_path(db, rid)
    assert rows["/d/newsub"]["pending"] == 0 and rows["/"]["total_size"] == 10 + 300 + 7 + 1000 + 5000 + 99


def test_refresh_dir_without_changes_writes_nothing(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    before = {p: tuple(r) for p, r in rows_by_path(db, rid).items()}
    assert Scanner(db, rid, str(spec_tree), threads=1).refresh_dir(_entry_id(db, rid, "/")) == 0
    assert Scanner(db, rid, str(spec_tree), threads=1).refresh_dir(_entry_id(db, rid, "/movies")) == 0
    assert {p: tuple(r) for p, r in rows_by_path(db, rid).items()} == before


@pytest.mark.skipif(is_root_user(), reason="root ignores directory permissions")
def test_refresh_dir_unreadable_keeps_cache(db, fsroot):
    make_file(fsroot / "d" / "a.bin", 100)
    rid = add_root(db, fsroot)
    scan(db, rid, fsroot)
    os.chmod(fsroot / "d", 0)
    try:
        assert Scanner(db, rid, str(fsroot), threads=1).refresh_dir(_entry_id(db, rid, "/d")) == 0
        rows = rows_by_path(db, rid)
        assert rows["/d/a.bin"]["total_size"] == 100 and rows["/d"]["error"] is None
    finally:
        os.chmod(fsroot / "d", 0o755)


def test_scan_dir_rescans_only_that_subtree(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    movies = rows_by_path(db, rid)["/movies"]["id"]
    make_file(spec_tree / "movies" / "old" / "deep.mkv", 1 * GB)  # below the folder, two levels down
    (spec_tree / "movies" / "movie1.mkv").unlink()
    make_file(spec_tree / "outside.bin", 5 * MB)  # outside the folder: not picked up

    Scanner(db, rid, str(spec_tree)).scan_dir(movies)
    rows = rows_by_path(db, rid)
    assert "/movies/old/deep.mkv" in rows and "/movies/movie1.mkv" not in rows
    assert "/outside.bin" not in rows
    assert rows["/movies/old"]["total_size"] == 2 * GB
    assert rows["/movies"]["total_size"] == 5 * GB and rows["/movies"]["file_count"] == 3
    # The change is propagated to the ancestors.
    assert rows["/"]["total_size"] == 10 * MB + 9 * GB
    assert rows["/"]["file_count"] == 5 and rows["/"]["dir_count"] == 2


def test_scan_dir_of_vanished_folder(db, spec_tree):
    rid = add_root(db, spec_tree)
    scan(db, rid, spec_tree)
    old = rows_by_path(db, rid)["/movies/old"]["id"]
    for f in (spec_tree / "movies" / "old").iterdir():
        f.unlink()
    (spec_tree / "movies" / "old").rmdir()
    with pytest.raises(ScanAborted):
        Scanner(db, rid, str(spec_tree)).scan_dir(old)
    assert "/movies/old" in rows_by_path(db, rid)  # cache left alone; the next scan reconciles it
