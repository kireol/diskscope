# Building and developing DiskScope

(The product specification this project implements is in `DiskScope_BUILD.md`.)

## Layout

```text
backend/                 Python 3.11+ · FastAPI · SQLite (stdlib sqlite3)
  app/
    main.py              app factory: middleware (security headers, CSRF guard), routers, SPA serving
    config.py            environment configuration
    cli.py               serve | create-user | set-password | scan
    api/                 REST routers (/api/v1/...)
    auth/                provider interface, local users (Argon2id), sessions, rate limiting
    db/                  connection pragmas, migrations (PRAGMA user_version), tree helpers
    scanner/             filesystem scanner (no FastAPI dependency) + bounded read-ahead lister
    filesystem/          write side: path resolution/validation, file operations, downloads, statvfs
    services/            browse (keyset pagination), search, scan manager/scheduler, settings, jobs, SSE bus
    schemas/             Pydantic request models
  tests/                 pytest: scanner integration + API/security tests
frontend/                React 19 · strict TypeScript · Vite
  src/
    api/                 typed fetch client
    components/          ncdu table, modern grid, treemap, dialogs, header, scan banner
    pages/               Browse, Search, Settings, Login
    hooks/ stores/       SSE subscription, hash router, hotkeys, tiny external store
    test/                Vitest + Testing Library (fetch/EventSource mocked)
Dockerfile, docker-compose.yml, Makefile, scripts/
```

## Workflow

| Command | Script | What it does |
|---|---|---|
| `make setup` | `scripts/setup.sh` | Creates `backend/.venv` (with `python -m venv`, or `uv` if ensurepip is missing) and installs deps. Runs `npm ci`. |
| `make dev` | `scripts/dev.sh` | Backend with auto-reload on :8080 plus Vite on :5173, which proxies `/api`. Open http://127.0.0.1:5173 |
| `make test` | `scripts/test.sh` | pytest, then vitest |
| `make lint` | `scripts/lint.sh` | `ruff check` and `ruff format --check`, then `tsc` and `eslint` |
| `make format` | `scripts/format.sh` | ruff format/fix, prettier |
| `make build` | `scripts/build.sh` | Production UI build copied to `backend/app/static`, which the backend serves |
| `make run` | | build, then `python -m app.cli serve` |
| `make docker-build` / `make docker-up` | | image build / `docker compose up -d --build` |

The dev backend seeds a root for your home directory on first start (`DISKSCOPE_ROOTS=Home=$HOME`) and keeps its database in `./data`. Delete `./data` to start over.

## Design decisions

- **Cache first.** The API only reads SQLite: browse, search and stats never touch the live filesystem. The scanner and the explicit file operations are the only code that touches disk.
- **No stored paths.** `entries` holds one row per filesystem object with `parent_id` and `name`. Paths are rebuilt from the parent chain (a recursive CTE), so a rename or move is a single-row update, and no path strings are duplicated. Names that are not valid UTF-8 keep their exact bytes in `name_raw`.
- **Aggregates are stored per directory** (`total_size`, `file_count`, `dir_count`, `error_count`). The scanner computes them post-order during a depth-first walk and rewrites a directory row only when a value changed. File operations apply deltas to the ancestor chain only.
- **Indexes:**
  - `(parent_id, name COLLATE NOCASE)` and `(parent_id, total_size)` serve the main sorts, with keyset pagination (`WHERE (sort cols, id) > cursor`), so the cost of a page doesn't depend on its position in the listing.
  - Other sorts (mtime, file count, type) use the parent index plus an in-memory sort. That measured ≈65–290 ms for a 100k-entry directory.
  - `(root_id, ext, total_size)` and `(root_id, total_size)` serve search filters.
  - A partial inode index on directories supports move detection.
- **Search:**
  - Substring terms of three or more characters use an FTS5 **trigram** index, kept in sync by triggers (including FK cascade deletes). It is case- and diacritics-insensitive.
  - Case-sensitive mode adds an exact `instr()` check.
  - Shorter terms and globs fall back to `LIKE` / `GLOB`.
  - A progress handler aborts searches after 10 s.
- **Scanner concurrency:**
  - One scan runs at a time. Directory listings (`scandir` plus `lstat`) run on a bounded pool, with read-ahead capped at `threads × 8` directories.
  - Only the scanner thread writes. It uses short batched transactions (5 000 changes or 1 s), and commits before waiting on any listing that takes longer than 250 ms, so a hung NFS mount never holds the SQLite write lock.
- **SQLite settings:** WAL, `synchronous=NORMAL`, `busy_timeout=30s`, foreign keys on. After each scan, DiskScope runs `PRAGMA optimize` and a passive checkpoint.
- **Real-time updates** use Server-Sent Events (scan queued/started/progress/finished, cache changed, jobs, settings). The UI refetches the current directory when its root changes, keeping the cursor on the same entry.
- **Migrations** are append-only SQL scripts in `db/migrations.py`, tracked by `PRAGMA user_version`. Never edit a shipped migration; add a new one.
- **UI:** dark theme only. Icons are inline SVG, so no emoji font is needed. Pages are capped at 1 000 rows (the page size setting), so the DOM stays small without a virtualization library.

## Measured performance

These numbers come from a 4-core VM that was heavily loaded by other services, so treat them as upper bounds. The tree held 200 043 entries: one directory of 100 000 files, plus 100 000 files spread over 1 000 directories.

| Operation | Result |
|---|---|
| Initial scan | 22 s |
| Rescan with no changes | 9.8 s, 0 database writes |
| First page of the 100k-entry directory (size or name sort) | ≈29 ms |
| Page 61 via cursor | 46 ms |
| Search | 4–310 ms |
| Database size | 37 MB (≈185 B/entry, so ~1 GB per 5 M entries) |

## Testing notes

- **Backend tests** build real temporary trees. Large sizes use sparse files, and the tests never write dense multi-GB data. The tests cover:
  - aggregates and incremental add/modify/delete
  - rename/move detection, symlinks, permission errors and invalid UTF-8
  - excludes and missing or empty roots
  - pagination, sorting, search syntax and case sensitivity
  - file operations with their safety checks, CSRF protection, path escapes through symlinks, downloads
  - authentication, sessions and rate limiting
  - releasing the write lock during slow listings
- **Frontend tests** mock `fetch` and `EventSource` with an in-memory API. They cover navigation and `..`, keyboard control, sorting, cursor pagination, search and jumping to a result, case sensitivity, refresh and duplicate-scan handling, live scan progress with auto-refresh, inaccessible entries, root switching, and delete confirmation.
- The permission test is skipped when run as root.

## Known limitations

- **Moves from outside DiskScope.** A file moved outside DiskScope is seen as a delete plus an add; directories are re-linked by inode. A directory moved *between* roots is rescanned.
- **Scans during file operations.** A file operation that runs while its root is being scanned is applied immediately. The in-flight scan may briefly reinstate stale values until the next scan.
- **Path-swap races.** Path checks run just before each operation. A local user who can swap directories for symlinks at exactly that moment could still race them; the scanner opens directories with `O_NOFOLLOW`, and `rmtree` is fd-based. Keep writable roots on filesystems that untrusted users can't write to.
- **Docker image not verified here.** It could not be built in the development environment (no Docker available). The Dockerfile follows standard patterns and checks at build time that SQLite supports FTS5.
