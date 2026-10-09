"""Schema migrations.

Migrations are append-only: never edit a released migration, add a new one.
The applied version is tracked in ``PRAGMA user_version``.

Schema notes
------------
* ``entries`` is one row per filesystem object. Paths are *not* stored; the
  canonical path is derived from the root path plus the chain of parent
  names. This keeps rows small and makes rename/move a single-row update.
* ``name`` is always valid UTF-8 text for display/search. When the on-disk
  name is not valid UTF-8, the exact bytes are kept in ``name_raw`` so file
  operations address the real file.
* ``total_size``/``file_count``/``dir_count``/``error_count`` are recursive
  aggregates maintained by the scanner (post-order) and by file operations
  (delta propagation to ancestors). For files ``total_size = size_bytes``.
* ``pending = 1`` marks a directory whose aggregates have not been computed
  yet (it was discovered by a scan that has not finished that subtree).
* ``excluded = 1`` marks a placeholder for an entry matched by an exclude
  pattern: it is listed so the user can see it exists, but it is never
  descended into, has no size and contributes nothing to aggregates.
* ``scan_jobs`` is the scan queue (one row per queued/running root; a
  non-null ``entry_id`` limits the scan to that directory's subtree) and
  ``scanner_lease`` the single-row lease + heartbeat of the process running
  scans. They are the only channel between the web server and the scanner,
  which may run in the same process or as a separate service.
"""

from __future__ import annotations

import logging
import sqlite3

log = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE roots (
        id                  INTEGER PRIMARY KEY,
        name                TEXT NOT NULL,
        path                TEXT NOT NULL UNIQUE,
        enabled             INTEGER NOT NULL DEFAULT 1,
        allow_writes        INTEGER NOT NULL DEFAULT 0,
        sort_order          INTEGER NOT NULL DEFAULT 0,
        created_at          REAL NOT NULL,
        updated_at          REAL NOT NULL,
        last_scan_started   REAL,
        last_scan_completed REAL,
        scan_status         TEXT NOT NULL DEFAULT 'never',
        scan_error          TEXT,
        stats_json          TEXT
    );

    CREATE TABLE entries (
        id          INTEGER PRIMARY KEY,
        root_id     INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
        parent_id   INTEGER REFERENCES entries(id) ON DELETE CASCADE,
        name        TEXT NOT NULL,
        name_raw    BLOB,
        entry_type  TEXT NOT NULL CHECK (entry_type IN ('f', 'd', 'l', 'o')),
        ext         TEXT NOT NULL DEFAULT '',
        size_bytes  INTEGER NOT NULL DEFAULT 0,
        total_size  INTEGER NOT NULL DEFAULT 0,
        file_count  INTEGER NOT NULL DEFAULT 0,
        dir_count   INTEGER NOT NULL DEFAULT 0,
        error_count INTEGER NOT NULL DEFAULT 0,
        child_count INTEGER NOT NULL DEFAULT 0,
        mtime_ns    INTEGER NOT NULL DEFAULT 0,
        inode       INTEGER,
        device      INTEGER,
        mode        INTEGER,
        link_target TEXT,
        error       TEXT,
        pending     INTEGER NOT NULL DEFAULT 0
    );

    -- Directory listing sorted by name / size (keyset pagination).
    CREATE INDEX ix_entries_parent_name ON entries(parent_id, name COLLATE NOCASE);
    CREATE INDEX ix_entries_parent_size ON entries(parent_id, total_size);
    -- Search: size filters, extension filters, largest files.
    CREATE INDEX ix_entries_root_size ON entries(root_id, total_size);
    CREATE INDEX ix_entries_root_ext ON entries(root_id, ext, total_size);
    -- Exactly one top-level entry per root.
    CREATE UNIQUE INDEX ux_entries_root_top ON entries(root_id) WHERE parent_id IS NULL;
    -- Move/rename detection of directories by inode.
    CREATE INDEX ix_entries_dir_inode ON entries(root_id, device, inode) WHERE entry_type = 'd';
    -- Listing of inaccessible entries.
    CREATE INDEX ix_entries_errors ON entries(root_id) WHERE error IS NOT NULL;

    -- Substring name search (case-insensitive, diacritics-insensitive).
    CREATE VIRTUAL TABLE entries_fts USING fts5(
        name, content='entries', content_rowid='id',
        tokenize='trigram case_sensitive 0 remove_diacritics 1'
    );
    CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
        INSERT INTO entries_fts(rowid, name) VALUES (new.id, new.name);
    END;
    CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN
        INSERT INTO entries_fts(entries_fts, rowid, name) VALUES ('delete', old.id, old.name);
    END;
    CREATE TRIGGER entries_au AFTER UPDATE OF name ON entries BEGIN
        INSERT INTO entries_fts(entries_fts, rowid, name) VALUES ('delete', old.id, old.name);
        INSERT INTO entries_fts(rowid, name) VALUES (new.id, new.name);
    END;

    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE users (
        id            INTEGER PRIMARY KEY,
        username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL,
        created_at    REAL NOT NULL,
        last_login    REAL
    );

    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL
    );
    CREATE INDEX ix_sessions_user ON sessions(user_id);

    CREATE TABLE scan_history (
        id          INTEGER PRIMARY KEY,
        root_id     INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
        trigger     TEXT NOT NULL,
        started_at  REAL NOT NULL,
        finished_at REAL,
        status      TEXT NOT NULL,
        files       INTEGER NOT NULL DEFAULT 0,
        dirs        INTEGER NOT NULL DEFAULT 0,
        errors      INTEGER NOT NULL DEFAULT 0,
        bytes       INTEGER NOT NULL DEFAULT 0,
        changes     INTEGER NOT NULL DEFAULT 0,
        message     TEXT
    );
    CREATE INDEX ix_scan_history_root ON scan_history(root_id, started_at);
    """,
    # 2: placeholders for excluded entries
    """
    ALTER TABLE entries ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0;
    """,
    # 3: scan queue shared between the web server and the scanner service
    """
    CREATE TABLE scan_jobs (
        root_id       INTEGER PRIMARY KEY REFERENCES roots(id) ON DELETE CASCADE,
        state         TEXT NOT NULL CHECK (state IN ('queued', 'scanning')),
        trigger       TEXT NOT NULL,
        force         INTEGER NOT NULL DEFAULT 0,
        queued_at     REAL NOT NULL,
        started_at    REAL,
        cancel        INTEGER NOT NULL DEFAULT 0,
        progress_json TEXT,
        updated_at    REAL NOT NULL
    );

    CREATE TABLE scanner_lease (
        id           INTEGER PRIMARY KEY CHECK (id = 1),
        owner        TEXT,
        pid          INTEGER,
        host         TEXT,
        started_at   REAL,
        heartbeat_at REAL NOT NULL DEFAULT 0,
        scheduling   INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO scanner_lease (id) VALUES (1);
    """,
    # 4: a queued scan may cover a single directory subtree instead of the whole root
    """
    ALTER TABLE scan_jobs ADD COLUMN entry_id INTEGER;
    """,
]


def current_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _adapt(script: str) -> str:
    """Adjust DDL to the SQLite library in use.

    The trigram tokenizer needs SQLite 3.34+; its ``remove_diacritics``
    option needs 3.45+ and is dropped on older libraries.
    """
    if sqlite3.sqlite_version_info < (3, 34, 0):
        raise RuntimeError(f"DiskScope needs SQLite 3.34 or newer with FTS5 (found {sqlite3.sqlite_version})")
    if sqlite3.sqlite_version_info < (3, 45, 0):
        script = script.replace(" remove_diacritics 1", "")
    return script


def migrate(conn: sqlite3.Connection) -> int:
    version = current_version(conn)
    if version > len(MIGRATIONS):
        raise RuntimeError(f"Database schema version {version} is newer than this DiskScope build supports ({len(MIGRATIONS)})")
    for index in range(version, len(MIGRATIONS)):
        target = index + 1
        log.info("applying database migration", extra={"version": target})
        # executescript() commits implicitly; wrap in an explicit transaction
        # so a failing migration leaves the schema untouched.
        try:
            conn.executescript(f"BEGIN;\n{_adapt(MIGRATIONS[index])}\nPRAGMA user_version = {target};\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    return len(MIGRATIONS)
