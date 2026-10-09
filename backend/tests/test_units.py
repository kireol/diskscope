from __future__ import annotations

import os
import sqlite3

import pytest

from app.db import migrations
from app.filesystem.names import InvalidName, extension, join_name, split_name, validate_new_name
from app.filesystem.paths import check_contained, within
from app.services.errors import Forbidden
from app.services.search import parse_query


def test_within():
    assert within("/roots/a", "/roots/a")
    assert within("/roots/a/b", "/roots/a")
    assert not within("/roots/ab", "/roots/a")
    assert not within("/roots", "/roots/a")
    assert within("/anything", "/")


def test_check_contained_lexical_and_symlinks(tmp_path):
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    check_contained(str(root), str(root / "sub" / "file"))
    check_contained(str(root), str(root))
    with pytest.raises(Forbidden):
        check_contained(str(root), str(root / ".." / "outside" / "x"))
    with pytest.raises(Forbidden):
        check_contained(str(root), str(tmp_path / "rootsibling"))
    (root / "escape").symlink_to(outside)
    with pytest.raises(Forbidden):
        check_contained(str(root), str(root / "escape" / "victim"))
    # The final component may itself be a symlink (operations act on the link).
    check_contained(str(root), str(root / "escape"))


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "nul\x00byte", "   ", "x" * 256])
def test_validate_new_name_rejects(bad):
    with pytest.raises(InvalidName):
        validate_new_name(bad)


def test_validate_new_name_accepts():
    for ok in ["file.txt", ".hidden", "with space", "ünïcödé", "a" * 255]:
        assert validate_new_name(ok) == ok


def test_names_roundtrip_invalid_utf8():
    raw = os.fsdecode(b"bad\xffname")
    display, stored = split_name(raw)
    assert stored == b"bad\xffname" and "�" in display
    assert join_name(display, stored) == raw
    assert split_name("plain") == ("plain", None)


def test_extension():
    assert extension("Movie.MKV") == "mkv"
    assert extension("archive.tar.gz") == "gz"
    assert extension(".bashrc") == ""
    assert extension("trailing.") == ""
    assert extension("noext") == ""


def test_parse_query():
    pq = parse_query('movie "two words" *.mkv ext:iso,ZIP >1.5GB <=10k type:dir foo*bar')
    assert pq.terms == ["movie", "two words"]
    assert pq.exts == {"mkv", "iso", "zip"}
    assert pq.sizes == [(">", int(1.5 * 2**30)), ("<=", 10 * 1024)]
    assert pq.types == {"d"}
    assert pq.globs == ["foo*bar"]
    assert parse_query('unbalanced "quote').terms == ["unbalanced", "quote"]


def test_migration_adapts_to_old_sqlite(monkeypatch):
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 1))
    assert "remove_diacritics" not in migrations._adapt(migrations.MIGRATIONS[0])
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 30, 0))
    with pytest.raises(RuntimeError):
        migrations._adapt(migrations.MIGRATIONS[0])


def test_migrations_idempotent(db):
    with db.session() as conn:
        assert migrations.migrate(conn) == len(migrations.MIGRATIONS)
        assert migrations.current_version(conn) == len(migrations.MIGRATIONS)
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
