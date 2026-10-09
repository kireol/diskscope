from __future__ import annotations

import io
import os
import tarfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Config
from app.main import create_app
from tests.conftest import GB, MB, make_file

H = {"X-DiskScope-Request": "1"}


def wait_idle(client: TestClient, root_id: int | None = None, timeout: float = 20) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        roots = client.get("/api/v1/scans").json()["roots"]
        if all(r["state"] == "idle" for r in roots if root_id is None or r["root_id"] == root_id):
            return
        time.sleep(0.05)
    raise AssertionError("scan did not finish")


def wait_job(client: TestClient, job_id: str, timeout: float = 20) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def make_config(tmp_path: Path, **kw) -> Config:
    return Config(data_dir=tmp_path / "data", roots_dir=None, scan_on_startup=False, static_dir=None, **kw)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "storage"
    make_file(root / "a.txt", 10 * MB)
    make_file(root / "b.iso", 4 * GB)
    make_file(root / "movies" / "Movie.One.mkv", 2 * GB)
    make_file(root / "movies" / "movie2.MKV", 3 * GB)
    make_file(root / "movies" / "old" / "movie3.mkv", 1 * GB)
    make_file(root / "Movie Collection" / "readme.txt", 100)
    make_file(root / "MyMovie.iso", 700 * MB)
    (root / "link").symlink_to(root / "movies")
    return root


@pytest.fixture
def client(tmp_path: Path, tree: Path):
    app = create_app(make_config(tmp_path))
    with TestClient(app, headers=H) as c:
        r = c.post("/api/v1/roots", json={"name": "Main Storage", "path": str(tree), "allow_writes": True})
        assert r.status_code == 201, r.text
        c.root_id = r.json()["id"]  # type: ignore[attr-defined]
        wait_idle(c)
        yield c


def browse(client, **params):
    params.setdefault("root_id", client.root_id)
    r = client.get("/api/v1/browse", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def names(listing):
    return [i["name"] for i in listing["items"]]


# ------------------------------------------------------------------ system


def test_health_and_info(client):
    assert client.get("/api/v1/health").json()["status"] == "ok"
    info = client.get("/api/v1/info").json()
    assert info["name"] == "DiskScope" and info["auth"]["enabled"] is False


def test_security_headers(client):
    r = client.get("/api/v1/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_csrf_header_required_for_mutations(client):
    r = client.post("/api/v1/scans", json={}, headers={"X-DiskScope-Request": ""})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def test_unknown_api_endpoint_is_json_404(client):
    r = client.get("/api/v1/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


# ------------------------------------------------------------------ browse


def test_root_listing_and_aggregates(client):
    roots = client.get("/api/v1/roots").json()["items"]
    assert roots[0]["name"] == "Main Storage"
    assert roots[0]["scan_status"] == "complete"
    assert roots[0]["file_count"] == 7
    assert roots[0]["usage"]["total"] > 0
    data = browse(client)
    assert data["path"] == "/"
    assert data["dir"]["total_size"] == 10 * MB + 4 * GB + 6 * GB + 100 + 700 * MB
    movies = next(i for i in data["items"] if i["name"] == "movies")
    assert movies["type"] == "dir"
    assert movies["total_size"] == 6 * GB
    assert movies["file_count"] == 3
    link = next(i for i in data["items"] if i["name"] == "link")
    assert link["type"] == "link" and link["link_target"].endswith("movies")


def test_sort_by_size_mixes_files_and_dirs(client):
    data = browse(client, sort="size", order="desc")
    assert names(data)[:3] == ["movies", "b.iso", "MyMovie.iso"]
    asc = browse(client, sort="size", order="asc")
    assert names(asc) == list(reversed(names(data)))


def test_sort_by_name_and_dirs_first(client):
    data = browse(client, sort="name", order="asc")
    assert names(data) == sorted(names(data), key=str.lower)
    data = browse(client, sort="name", order="asc", dirs_first=True)
    kinds = [i["type"] == "dir" for i in data["items"]]
    assert kinds == sorted(kinds, reverse=True)
    for key in ("files", "items", "mtime", "type"):
        assert browse(client, sort=key)["total"] == 6


def test_navigate_into_directory_and_breadcrumbs(client):
    root = browse(client)
    movies = next(i for i in root["items"] if i["name"] == "movies")
    sub = browse(client, dir_id=movies["id"])
    assert sub["path"] == "/movies"
    assert [b["name"] for b in sub["breadcrumbs"]] == ["", "movies"]
    assert sub["dir"]["parent_id"] == root["dir"]["id"]  # ".." target
    old = next(i for i in sub["items"] if i["name"] == "old")
    deeper = browse(client, dir_id=old["id"])
    assert deeper["path"] == "/movies/old"
    by_path = browse(client, path="/movies/old")
    assert by_path["dir"]["id"] == old["id"]


def test_path_traversal_rejected(client):
    for bad in ("/../../etc", "/movies/../..", "/.."):
        r = client.get("/api/v1/browse", params={"root_id": client.root_id, "path": bad})
        assert r.status_code == 404
    # dir id from another root / nonexistent
    r = client.get("/api/v1/browse", params={"root_id": client.root_id, "dir_id": 999999})
    assert r.status_code == 404


def test_pagination_keyset(client, tree):
    big = tree / "big"
    for i in range(57):
        make_file(big / f"f{i:03d}.bin", i * 10)
    client.post("/api/v1/scans", json={"root_id": client.root_id})
    wait_idle(client)
    dir_id = next(i for i in browse(client)["items"] if i["name"] == "big")["id"]
    seen = []
    page = browse(client, dir_id=dir_id, sort="size", order="desc", limit=20)
    assert page["total"] == 57 and page["start_index"] == 0 and page["prev_cursor"] is None
    while True:
        seen += names(page)
        if not page["next_cursor"]:
            break
        page = browse(client, dir_id=dir_id, sort="size", order="desc", limit=20, cursor=page["next_cursor"])
    assert seen == [f"f{i:03d}.bin" for i in range(56, -1, -1)]
    assert page["start_index"] == 40
    prev = browse(client, dir_id=dir_id, sort="size", order="desc", limit=20, cursor=page["prev_cursor"], direction="prev")
    assert names(prev) == seen[20:40]
    # Cursor from another sort is rejected.
    r = client.get(
        "/api/v1/browse", params={"root_id": client.root_id, "dir_id": dir_id, "sort": "name", "cursor": page["prev_cursor"]}
    )
    assert r.status_code == 422


def test_focus_returns_page_containing_entry(client, tree):
    for i in range(100):
        make_file(tree / "many" / f"n{i:03d}", 1)
    client.post("/api/v1/scans", json={"root_id": client.root_id})
    wait_idle(client)
    hit = client.get("/api/v1/search", params={"q": "n077"}).json()["items"][0]
    page = browse(client, dir_id=hit["parent_id"], sort="name", order="asc", limit=20, focus=hit["id"])
    assert "n077" in names(page)
    assert page["start_index"] == 67
    assert page["prev_cursor"] and page["next_cursor"]


def test_entry_details(client):
    item = next(i for i in browse(client)["items"] if i["name"] == "movies")
    d = client.get(f"/api/v1/entries/{item['id']}").json()
    assert d["path"] == "/movies" and d["writable"] is True


# ------------------------------------------------------------------ search


def search(client, q, **params):
    r = client.get("/api/v1/search", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_search_substring_case_insensitive(client):
    found = {i["name"] for i in search(client, "movie")["items"]}
    assert {"Movie.One.mkv", "movie2.MKV", "movie3.mkv", "Movie Collection", "MyMovie.iso", "movies"} <= found


def test_search_case_sensitive(client):
    found = {i["name"] for i in search(client, "Movie", case_sensitive=True)["items"]}
    assert found == {"Movie.One.mkv", "Movie Collection", "MyMovie.iso"}


def test_search_short_terms(client):
    assert {i["name"] for i in search(client, "b.")["items"]} == {"b.iso"}
    assert {i["name"] for i in search(client, "a.", case_sensitive=True)["items"]} == {"a.txt"}


def test_search_extension_and_size_filters(client):
    assert {i["name"] for i in search(client, "*.mkv")["items"]} == {"Movie.One.mkv", "movie2.MKV", "movie3.mkv"}
    assert {i["name"] for i in search(client, "*.mkv >1.5GB")["items"]} == {"Movie.One.mkv", "movie2.MKV"}
    assert {i["name"] for i in search(client, "ext:iso <1G")["items"]} == {"MyMovie.iso"}
    assert {i["name"] for i in search(client, "type:dir movie")["items"]} == {"movies", "Movie Collection"}
    assert {i["name"] for i in search(client, "type:file >3GB")["items"]} == {"b.iso"}
    assert {i["name"] for i in search(client, "movie*.mkv")["items"]} == {"Movie.One.mkv", "movie2.MKV", "movie3.mkv"}
    assert {i["name"] for i in search(client, "movie*.mkv", case_sensitive=True)["items"]} == {"movie3.mkv"}
    assert {i["name"] for i in search(client, '"movie collection"')["items"]} == {"Movie Collection"}


def test_search_results_have_paths_and_sort(client):
    res = search(client, "mkv")
    assert res["items"][0]["name"] == "movie2.MKV"  # size desc
    item = next(i for i in res["items"] if i["name"] == "movie3.mkv")
    assert item["path"] == "/movies/old/movie3.mkv"
    assert item["dir_path"] == "/movies/old"
    assert item["root_name"] == "Main Storage"
    by_name = search(client, "mkv", sort="name")["items"]
    assert [i["name"].lower() for i in by_name] == sorted(i["name"].lower() for i in by_name)


def test_search_validation(client):
    assert client.get("/api/v1/search", params={"q": " "}).status_code == 422
    assert client.get("/api/v1/search", params={"q": "type:bogus"}).status_code == 422


# ------------------------------------------------------------------ scans & settings


def test_manual_scan_picks_up_changes(client, tree):
    make_file(tree / "new.bin", 5 * MB)
    r = client.post("/api/v1/scans", json={"root_id": client.root_id})
    assert r.status_code == 202
    wait_idle(client)
    assert "new.bin" in names(browse(client))
    hist = client.get("/api/v1/scans").json()["history"]
    assert hist[0]["status"] == "complete" and hist[0]["trigger"] == "manual"


def test_duplicate_scan_rejected(client):
    db = client.app.state.ds.db
    with db.session() as conn:  # a scan claimed by the scanner (the worker only picks up queued jobs)
        conn.execute(
            "INSERT INTO scan_jobs (root_id, state, trigger, queued_at, updated_at) VALUES (?, 'scanning', 'manual', 0, 0)",
            (client.root_id,),
        )
    try:
        r = client.post("/api/v1/scans", json={"root_id": client.root_id})
        assert r.status_code == 409
        assert r.json()["error"]["message"] == "Scan already in progress"
    finally:
        with db.session() as conn:
            conn.execute("DELETE FROM scan_jobs WHERE root_id = ?", (client.root_id,))


def test_settings_roundtrip_and_validation(client):
    s = client.get("/api/v1/settings").json()
    assert s["auto_scan_enabled"] is True and s["scan_interval_seconds"] == 3600
    assert s["ui_mode"] == "ncdu" and s["case_sensitive_search"] is False
    s = client.put("/api/v1/settings", json={"ui_mode": "modern", "scan_interval_seconds": 7200}).json()
    assert s["ui_mode"] == "modern" and s["scan_interval_seconds"] == 7200
    assert client.put("/api/v1/settings", json={"scan_interval_seconds": 5}).status_code == 422
    assert client.put("/api/v1/settings", json={"bogus": 1}).status_code == 422
    assert client.put("/api/v1/settings", json={"page_size": 333}).status_code == 422


def test_root_crud(client, tmp_path):
    other = tmp_path / "other"
    make_file(other / "x", 1)
    r = client.post("/api/v1/roots", json={"name": "Other", "path": str(other)})
    assert r.status_code == 201
    rid = r.json()["id"]
    assert r.json()["allow_writes"] is False
    assert client.post("/api/v1/roots", json={"name": "Dup", "path": str(other)}).status_code == 409
    assert client.post("/api/v1/roots", json={"name": "Bad", "path": "relative/path"}).status_code == 422
    assert client.post("/api/v1/roots", json={"name": "Missing", "path": str(tmp_path / "nope")}).status_code == 422
    wait_idle(client)
    r = client.patch(f"/api/v1/roots/{rid}", json={"name": "Renamed", "enabled": False})
    assert r.json()["name"] == "Renamed" and r.json()["enabled"] is False
    assert client.get("/api/v1/browse", params={"root_id": rid}).status_code == 403
    assert client.delete(f"/api/v1/roots/{rid}").status_code == 200
    assert client.get(f"/api/v1/roots/{rid}").status_code == 404


def test_root_prefix_restriction(tmp_path):
    allowed = tmp_path / "allowed"
    make_file(allowed / "x", 1)
    make_file(tmp_path / "elsewhere" / "y", 1)
    app = create_app(make_config(tmp_path, allowed_root_prefixes=[str(allowed)]))
    with TestClient(app, headers=H) as c:
        assert c.post("/api/v1/roots", json={"name": "ok", "path": str(allowed)}).status_code == 201
        assert c.post("/api/v1/roots", json={"name": "no", "path": str(tmp_path / "elsewhere")}).status_code == 422


def test_stats_and_errors(client):
    stats = client.get(f"/api/v1/roots/{client.root_id}/stats").json()
    assert stats["file_count"] == 7
    assert stats["largest_files"][0]["name"] == "b.iso"
    exts = {e["ext"]: e for e in stats["extensions"]}
    assert exts["mkv"]["files"] == 3 and exts["mkv"]["size"] == 6 * GB
    errs = client.get(f"/api/v1/roots/{client.root_id}/errors").json()
    assert errs["total"] == 0


def test_sse_stream_emits_events(client):
    # TestClient buffers streaming bodies, so exercise the SSE generator directly.
    import asyncio

    from app.services.events import EventBus

    async def run():
        bus = EventBus()
        bus.bind(asyncio.get_running_loop())
        stream = bus.stream(heartbeat=0.05)
        assert (await anext(stream)).startswith("event: hello")
        bus.publish("scan_progress", {"root_id": 1, "files": 5})
        assert (await anext(stream)).startswith("event: scan_progress")
        assert (await anext(stream)).startswith(": keepalive")
        await stream.aclose()
        assert bus.subscriber_count == 0

    asyncio.run(run())
    # The endpoint itself is protected and routed.
    assert "/api/v1/events" in client.get("/api/openapi.json").json()["paths"]


# ------------------------------------------------------------------ file operations


def item(client, name, **params):
    return next(i for i in browse(client, **params)["items"] if i["name"] == name)


def test_mkdir_rename_delete(client, tree):
    root = browse(client)
    r = client.post("/api/v1/directories", json={"parent_id": root["dir"]["id"], "name": "fresh"})
    assert r.status_code == 201, r.text
    assert (tree / "fresh").is_dir()
    assert client.post("/api/v1/directories", json={"parent_id": root["dir"]["id"], "name": "fresh"}).status_code == 409
    for bad in ("..", "a/b", ""):
        assert client.post("/api/v1/directories", json={"parent_id": root["dir"]["id"], "name": bad}).status_code == 422

    a = item(client, "a.txt")
    r = client.post("/api/v1/files/rename", json={"entry_id": a["id"], "new_name": "renamed.txt"})
    assert r.status_code == 200, r.text
    assert (tree / "renamed.txt").exists() and not (tree / "a.txt").exists()
    assert item(client, "renamed.txt")["id"] == a["id"]
    # Refuses to overwrite without confirmation.
    b = item(client, "renamed.txt")
    r = client.post("/api/v1/files/rename", json={"entry_id": b["id"], "new_name": "b.iso"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "exists"

    # Delete requires confirmation, and recursive flag for non-empty dirs.
    movies = item(client, "movies")
    assert client.post("/api/v1/files/delete", json={"entry_ids": [movies["id"]], "confirm": False}).status_code == 422
    r = client.post("/api/v1/files/delete", json={"entry_ids": [movies["id"]], "confirm": True}).json()
    assert r["errors"][0]["code"] == "not_empty" and (tree / "movies").exists()
    before = browse(client)["dir"]["total_size"]
    r = client.post("/api/v1/files/delete", json={"entry_ids": [movies["id"]], "confirm": True, "recursive": True}).json()
    assert r["deleted"] == [movies["id"]] and not r["errors"]
    assert not (tree / "movies").exists()
    after = browse(client)
    assert after["dir"]["total_size"] == before - 6 * GB
    assert "movies" not in names(after)
    assert (tree / "movies" / "old").exists() is False
    # Symlink pointing at the deleted dir is untouched (and was never followed).
    assert os.path.islink(tree / "link")


def test_delete_symlink_removes_link_only(client, tree):
    link = item(client, "link")
    r = client.post("/api/v1/files/delete", json={"entry_ids": [link["id"]], "confirm": True, "recursive": True}).json()
    assert r["deleted"] == [link["id"]]
    assert not os.path.lexists(tree / "link")
    assert (tree / "movies" / "movie2.MKV").exists()


def test_move_and_copy(client, tree):
    # Small real files: copies write actual data.
    make_file(tree / "small" / "inner" / "f.bin", 1000)
    make_file(tree / "small" / "g.bin", 500)
    (tree / "small" / "lnk").symlink_to("g.bin")
    client.post("/api/v1/scans", json={"root_id": client.root_id})
    wait_idle(client)
    top = browse(client)["dir"]["id"]
    files_before = browse(client)["dir"]["file_count"]
    dest = client.post("/api/v1/directories", json={"parent_id": top, "name": "dest"}).json()["id"]
    small = item(client, "small")

    job = client.post("/api/v1/files/copy", json={"entry_ids": [small["id"]], "dest_id": dest}).json()
    job = wait_job(client, job["id"])
    assert job["status"] == "done", job
    assert (tree / "dest" / "small" / "inner" / "f.bin").stat().st_size == 1000
    assert os.readlink(tree / "dest" / "small" / "lnk") == "g.bin"  # link copied as a link
    assert item(client, "dest")["total_size"] == 1500
    assert browse(client)["dir"]["file_count"] == files_before + 2

    # Copy again -> conflict unless overwrite; directories are never overwritten.
    r = client.post("/api/v1/files/copy", json={"entry_ids": [small["id"]], "dest_id": dest})
    assert r.status_code == 409
    r = client.post("/api/v1/files/copy", json={"entry_ids": [small["id"]], "dest_id": dest, "overwrite": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "exists_dir"
    # Copy with a new name.
    job = client.post("/api/v1/files/copy", json={"entry_ids": [small["id"]], "dest_id": dest, "new_name": "small2"}).json()
    assert wait_job(client, job["id"])["status"] == "done"
    # Overwriting a file needs explicit confirmation and replaces it atomically.
    g = item(client, "g.bin", dir_id=small["id"])
    dest_small = item(client, "small", dir_id=dest)
    r = client.post("/api/v1/files/copy", json={"entry_ids": [g["id"]], "dest_id": dest_small["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "exists"
    job = client.post("/api/v1/files/copy", json={"entry_ids": [g["id"]], "dest_id": dest_small["id"], "overwrite": True}).json()
    assert wait_job(client, job["id"])["status"] == "done"

    # Move a file into dest; aggregates move with it and the row keeps its id.
    a = item(client, "a.txt")
    job = client.post("/api/v1/files/move", json={"entry_ids": [a["id"]], "dest_id": dest}).json()
    assert wait_job(client, job["id"])["status"] == "done"
    assert (tree / "dest" / "a.txt").exists() and not (tree / "a.txt").exists()
    assert item(client, "dest")["total_size"] == 3000 + 10 * MB
    assert item(client, "a.txt", dir_id=dest)["id"] == a["id"]

    # Cannot move a directory into itself.
    inner = item(client, "inner", dir_id=small["id"])
    r = client.post("/api/v1/files/move", json={"entry_ids": [small["id"]], "dest_id": inner["id"]})
    assert r.status_code == 422

    # Full rescan agrees with the incrementally maintained cache.
    snapshot = browse(client)["dir"]
    client.post("/api/v1/scans", json={"root_id": client.root_id})
    wait_idle(client)
    rescanned = browse(client)["dir"]
    for key in ("total_size", "file_count", "dir_count", "child_count"):
        assert rescanned[key] == snapshot[key], key


def test_read_only_root_blocks_mutations(client, tmp_path):
    ro = tmp_path / "ro"
    make_file(ro / "keep.txt", 5)
    rid = client.post("/api/v1/roots", json={"name": "RO", "path": str(ro)}).json()["id"]
    wait_idle(client)
    f = item(client, "keep.txt", root_id=rid)
    r = client.post("/api/v1/files/delete", json={"entry_ids": [f["id"]], "confirm": True})
    assert r.status_code == 403
    assert (ro / "keep.txt").exists()
    top = browse(client, root_id=rid)["dir"]["id"]
    assert client.post("/api/v1/directories", json={"parent_id": top, "name": "x"}).status_code == 403
    # Downloads are still allowed from read-only roots.
    assert client.get("/api/v1/files/download", params={"entry_id": f["id"]}).content == b"\0" * 5


def test_stale_cache_detected(client, tree):
    a = item(client, "a.txt")
    os.remove(tree / "a.txt")
    make_file(tree / "a.txt", 1)  # different inode
    r = client.post("/api/v1/files/rename", json={"entry_id": a["id"], "new_name": "z.txt"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "stale"


def test_symlinked_parent_cannot_escape_root(client, tree, tmp_path):
    outside = tmp_path / "outside"
    make_file(outside / "victim.txt", 3)
    make_file(tree / "inner" / "victim.txt", 3)
    client.post("/api/v1/scans", json={"root_id": client.root_id})
    wait_idle(client)
    inner = item(client, "inner")
    victim = item(client, "victim.txt", dir_id=inner["id"])
    # Swap the cached directory for a symlink pointing outside the root.
    os.remove(tree / "inner" / "victim.txt")
    os.rmdir(tree / "inner")
    (tree / "inner").symlink_to(outside)
    r = client.post("/api/v1/files/delete", json={"entry_ids": [victim["id"]], "confirm": True})
    assert r.status_code == 403
    assert (outside / "victim.txt").exists()


def test_download_file_and_directory(client, tree):
    (tree / "movies" / "note.txt").write_text("<script>alert(1)</script>")
    make_file(tree / "movies" / "small" / "x.bin", 2000)
    client.post("/api/v1/scans", json={"root_id": client.root_id})
    wait_idle(client)
    movies = item(client, "movies")
    note = item(client, "note.txt", dir_id=movies["id"])
    r = client.get("/api/v1/files/download", params={"entry_id": note["id"]})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment;")
    assert "sandbox" in r.headers["content-security-policy"]
    assert r.text == "<script>alert(1)</script>"
    small = item(client, "small", dir_id=movies["id"])
    r = client.get("/api/v1/files/download", params={"entry_id": small["id"]})
    assert r.status_code == 200
    with tarfile.open(fileobj=io.BytesIO(r.content)) as tar:
        assert sorted(tar.getnames()) == ["small", "small/x.bin"]
        assert tar.extractfile("small/x.bin").read() == b"\0" * 2000
    client.put("/api/v1/settings", json={"downloads_enabled": False})
    assert client.get("/api/v1/files/download", params={"entry_id": note["id"]}).status_code == 403


def test_excluded_placeholder_links_to_covering_root(client, tree):
    r = client.post("/api/v1/roots", json={"name": "Movies", "path": str(tree / "movies")})
    assert r.status_code == 201, r.text
    movies_root = r.json()["id"]
    wait_idle(client)
    assert client.put("/api/v1/settings", json={"exclude_patterns": ["/movies", "Movie Collection"]}).status_code == 200
    client.post("/api/v1/scans", json={"root_id": client.root_id})
    wait_idle(client)
    movies = item(client, "movies")
    assert movies["excluded"] is True and movies["total_size"] == 0
    assert movies["linked_root"] == {"id": movies_root, "name": "Movies"}
    collection = item(client, "Movie Collection")
    assert collection["excluded"] is True and "linked_root" not in collection
    details = client.get(f"/api/v1/entries/{movies['id']}").json()
    assert details["linked_root"]["id"] == movies_root
    # Placeholders are never valid targets: downloading one would read the unscanned tree.
    assert client.get("/api/v1/files/download", params={"entry_id": movies["id"]}).status_code == 403


def test_opening_a_directory_refreshes_it(client, tree):
    movies = item(client, "movies")
    make_file(tree / "movies" / "fresh.mkv", 5 * MB)
    listing = browse(client, dir_id=movies["id"])
    assert "fresh.mkv" in names(listing)  # picked up without a scan
    assert listing["dir"]["total_size"] == 6 * GB + 5 * MB
    assert browse(client)["dir"]["total_size"] == 10 * MB + 4 * GB + 6 * GB + 5 * MB + 100 + 700 * MB

    # Re-opening within the throttle window serves the cache.
    make_file(tree / "movies" / "later.mkv", 1 * MB)
    assert "later.mkv" not in names(browse(client, dir_id=movies["id"]))
    client.app.state.ds.refresher._recent.clear()
    assert "later.mkv" in names(browse(client, dir_id=movies["id"]))


def test_external_scanner_mode_only_queues(tmp_path, tree):
    app = create_app(make_config(tmp_path, scanner_mode="external"))
    with TestClient(app, headers=H) as c:
        r = c.post("/api/v1/roots", json={"name": "Main Storage", "path": str(tree)})
        assert r.status_code == 201, r.text
        rid = r.json()["id"]
        time.sleep(0.3)
        roots = c.get("/api/v1/roots").json()
        assert roots["scanner"]["online"] is False
        assert roots["items"][0]["scan"]["state"] == "queued"  # waits for the scanner service
        assert roots["items"][0]["next_scan_at"] is None
        assert c.delete(f"/api/v1/scans/{rid}").json()["cancelled"] is True
        assert c.get("/api/v1/roots").json()["items"][0]["scan_status"] == "cancelled"


def test_next_scan_time(client):
    root = client.get("/api/v1/roots").json()["items"][0]
    assert root["next_scan_at"] is None  # scheduler not running in tests
    with client.app.state.ds.db.session() as conn:
        conn.execute("UPDATE scanner_lease SET scheduling = 1")
    client.put("/api/v1/settings", json={"auto_scan_enabled": True, "scan_interval_seconds": 7200})
    root = client.get("/api/v1/roots").json()["items"][0]
    assert root["next_scan_at"] == pytest.approx(root["last_scan_started"] + 7200)
    client.put("/api/v1/settings", json={"auto_scan_enabled": False})
    assert client.get("/api/v1/roots").json()["items"][0]["next_scan_at"] is None


# ------------------------------------------------------------------ authentication


@pytest.fixture
def auth_client(tmp_path: Path, tree: Path):
    cfg = make_config(tmp_path, auth_enabled=True, admin_username="admin", admin_password="correct horse")
    app = create_app(cfg)
    with TestClient(app, headers=H) as c:
        yield c


def test_auth_required(auth_client):
    assert auth_client.get("/api/v1/health").status_code == 200
    info = auth_client.get("/api/v1/info").json()
    assert info["auth"]["enabled"] is True and info["auth"]["user"] is None
    for url in ("/api/v1/roots", "/api/v1/browse?root_id=1", "/api/v1/search?q=x", "/api/v1/events", "/api/v1/settings"):
        assert auth_client.get(url).status_code == 401, url
    assert auth_client.post("/api/v1/files/delete", json={"entry_ids": [1], "confirm": True}).status_code == 401


def test_login_logout_and_session(auth_client):
    r = auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong password"})
    assert r.status_code == 401
    r = auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "correct horse"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert auth_client.get("/api/v1/roots").status_code == 200
    assert auth_client.get("/api/v1/auth/me").json()["username"] == "admin"
    auth_client.post("/api/v1/auth/logout")
    assert auth_client.get("/api/v1/roots").status_code == 401


def test_passwords_are_hashed_and_users_managed(auth_client):
    db = auth_client.app.state.ds.db
    with db.session() as conn:
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert stored.startswith("$argon2id$") and "correct horse" not in stored
    auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "correct horse"})
    assert auth_client.post("/api/v1/auth/users", json={"username": "bob", "password": "short"}).status_code == 422
    r = auth_client.post("/api/v1/auth/users", json={"username": "bob", "password": "long enough pw"})
    assert r.status_code == 201
    bob = r.json()["id"]
    assert {u["username"] for u in auth_client.get("/api/v1/auth/users").json()["items"]} == {"admin", "bob"}
    assert auth_client.delete(f"/api/v1/auth/users/{bob}").status_code == 200


def test_login_rate_limit(auth_client):
    for _ in range(5):
        auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "nope-nope"})
    r = auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "correct horse"})
    assert r.status_code == 429


# ------------------------------------------------------------------ dashboard widget


def test_widget_requires_key_and_reports_summary(auth_client, tmp_path):
    from app.services import widget_key

    assert auth_client.get("/api/v1/widget").status_code == 401
    db = auth_client.app.state.ds.db
    key = widget_key.generate(db)
    assert auth_client.get("/api/v1/widget", headers={"X-API-Key": "wrong"}).status_code == 401
    # The key unlocks only the widget endpoint.
    assert auth_client.get("/api/v1/roots", headers={"X-API-Key": key}).status_code == 401

    auth_client.post("/api/v1/auth/login", json={"username": "admin", "password": "correct horse"})
    r = auth_client.post("/api/v1/roots", json={"name": "Main Storage", "path": str(tmp_path / "storage")})
    assert r.status_code == 201, r.text
    wait_idle(auth_client)
    auth_client.post("/api/v1/auth/logout")

    data = auth_client.get("/api/v1/widget", headers={"X-API-Key": key}).json()
    total = 10 * MB + 4 * GB + 6 * GB + 100 + 700 * MB
    assert data["total_size"] == total and data["file_count"] == 7 and data["roots"] == 1
    assert data["scanning"] is False and data["last_scan"]
    main = data["by_name"]["main_storage"]
    assert main == data["items"][0]
    assert main["status"] == "complete" and main["label"] == "10.7 GiB · 7 files"
    assert "path" not in main
    bearer = auth_client.get("/api/v1/widget", headers={"Authorization": f"Bearer {key}"})
    assert bearer.status_code == 200

    # A new key replaces the old one; revoking disables the endpoint for keys.
    new_key = widget_key.generate(db)
    assert auth_client.get("/api/v1/widget", headers={"X-API-Key": key}).status_code == 401
    assert widget_key.revoke(db)
    assert auth_client.get("/api/v1/widget", headers={"X-API-Key": new_key}).status_code == 401


def test_rescan_folder(client, tree):
    before = client.get(f"/api/v1/roots/{client.root_id}").json()
    movies = item(client, "movies")
    make_file(tree / "movies" / "old" / "deep.mkv", 1 * GB)
    make_file(tree / "outside.bin", 5 * MB)
    r = client.post("/api/v1/scans", json={"root_id": client.root_id, "entry_id": movies["id"]})
    assert r.status_code == 202, r.text
    wait_idle(client)
    # Picked up two levels down (opening a folder only re-lists the folder itself).
    old = next(i for i in browse(client, dir_id=movies["id"])["items"] if i["name"] == "old")
    assert old["total_size"] == 2 * GB
    hist = client.get("/api/v1/scans").json()["history"]
    assert hist[0]["status"] == "complete" and hist[0]["trigger"] == "folder"
    after = client.get(f"/api/v1/roots/{client.root_id}").json()
    assert after["last_scan_completed"] == before["last_scan_completed"]
    assert after["scan_status"] == before["scan_status"]

    a_txt = item(client, "a.txt")
    assert client.post("/api/v1/scans", json={"root_id": client.root_id, "entry_id": a_txt["id"]}).status_code == 422
    assert client.post("/api/v1/scans", json={"root_id": client.root_id, "entry_id": 999_999}).status_code == 404
