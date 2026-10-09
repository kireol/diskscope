# DiskScope

DiskScope is a self-hosted, ncdu-inspired disk-usage analyzer and filesystem browser with a web UI.

It indexes one or more filesystem roots into a local SQLite cache, then lets you:

- browse directories with each file's size and each directory's **recursive size and recursive file count**
- sort by size (files and directories mixed, like ncdu), name, file count, item count, modified time or type
- page through directories with hundreds of thousands of entries
- search every indexed name instantly (`*.mkv`, `>10GB`, `type:dir`, …) and jump straight to the result
- see capacity, free space, a treemap, a per-extension breakdown and the largest files
- rescan automatically (hourly by default) or on demand, and keep browsing while a scan runs
- optionally delete, rename, move, copy, create folders and download, on roots you mark writable

The browser only reads the SQLite cache. The live filesystem is read by the background scanner, and written only by file operations you start yourself. Everything runs locally: no cloud services, no telemetry, and no Internet access at runtime.

- **ncdu mode** (default): a dense, keyboard-driven table
- **Modern mode**: cards, usage bars and a treemap, using the same API

---

## Quick start (Docker Compose)

```bash
git clone <this repo> diskscope && cd diskscope
# Edit docker-compose.yml: mount the directories you want to analyze under /roots
docker compose up -d --build
# open http://<server>:8080
```

```yaml
services:
  diskscope:
    build: .
    image: diskscope:latest
    restart: unless-stopped
    ports: ["8080:8080"]
    volumes:
      - diskscope_data:/data                 # SQLite cache + settings
      - /mnt/storage:/roots/storage:ro       # each /roots/* dir becomes a root
      - /mnt/backups:/roots/backups:ro
volumes:
  diskscope_data:
```

On first start, every subdirectory of `/roots` becomes a filesystem root (named from the directory: `storage` → "Storage"), and the initial scan starts right away. You can browse directories as soon as they are indexed. The header shows scan progress: files and directories scanned, current path, and an approximate percentage.

### Without Docker

Requirements: Python 3.11+ with SQLite 3.34+ (FTS5), and Node 20+ to build the UI.

```bash
make setup      # backend venv + npm deps   (or ./scripts/setup.sh)
make build      # builds the UI into backend/app/static
cd backend
DISKSCOPE_DATA_DIR=/var/lib/diskscope DISKSCOPE_ROOTS="Storage=/mnt/storage" .venv/bin/python -m app.cli serve
```

---

## Configuring roots

You can manage roots in **Settings → Filesystem roots**: add or remove a root, rename it, change its path, enable or disable it, allow file operations, and scan it. Paths are the paths the DiskScope process sees. In Docker these are the container paths, such as `/roots/storage`.

Environment variables seed roots **only on first start**, when no roots exist yet:

| Variable | Meaning |
|---|---|
| `DISKSCOPE_ROOTS_DIR` (default `/roots`) | every subdirectory becomes a read-only root |
| `DISKSCOPE_ROOTS` | explicit list, e.g. `Main Storage=/roots/storage;Media=/roots/media:rw` (`:rw` enables file operations) |
| `DISKSCOPE_ALLOWED_ROOT_PREFIXES` (Docker default `/roots`) | roots added later in Settings must be under one of these prefixes |

Paths are resolved (symlinks included) when a root is saved. You can't reach anything outside a root through `..`, symlinks, URL tampering or crafted API requests:

- the client never sends filesystem paths
- every path is rebuilt on the server from cached entry IDs
- every path is checked against the root's real path

## Read-only vs read/write mounts

Two independent switches must **both** allow writes before DiskScope can change a file:

1. **The mount**: mount a root with `:ro` and the kernel refuses every write, whatever DiskScope does. This is the recommended default.
2. **The per-root "File ops" setting**: file-operation controls appear only for roots with this setting on. The API also rejects mutations on other roots.

To grant write access safely:

- Mount only the directories that need it read/write, e.g. `- /srv/media:/roots/media`.
- Tick **File ops** for that root in Settings, or seed it with `DISKSCOPE_ROOTS=…/roots/media:rw`.
- Run the container as the account that owns the files, e.g. `user: "1000:1000"` in compose. Don't use root.
- Turn on authentication (see below) unless every device on the network is trusted.

Safety measures for file operations:

- **Delete** always needs a confirmation that lists the affected paths, sizes and file counts. A non-empty directory also needs an explicit "delete everything inside" confirmation, which the API enforces as well (`recursive: true`).
- **Rename, move and copy** never overwrite anything without explicit confirmation, and never replace directories.
- **Symlinks** are never followed. Deleting a symlink removes the link, not its target.
- **Stale entries are refused.** Before acting, each target is checked on disk against its cached type and inode. If it changed, the operation is refused and the view refreshes.
- **Large jobs run in the background.** Copies and cross-filesystem moves run as jobs with a progress panel and can be cancelled. A cancelled or failed copy removes only what it created.
- **Downloads** are always sent as attachments (directories as a streamed `.tar`), so an HTML file on disk can never run inside DiskScope's page. You can disable downloads in Settings.

When the container runs as root: it doesn't need root for anything. It needs root only if you choose to index files that only root can read. Unreadable directories are shown as 🔒 *Inaccessible* with no size, rather than making up a number.

## Authentication

Authentication is **disabled by default**, which suits a trusted LAN. To enable it:

```env
DISKSCOPE_AUTH_ENABLED=true
DISKSCOPE_ADMIN_USERNAME=admin
DISKSCOPE_ADMIN_PASSWORD=a-long-password      # used only to create the first user
DISKSCOPE_SECURE_COOKIES=true                 # when served over HTTPS
```

With authentication enabled:

- **Protected endpoints:** every API endpoint requires a session, including browse, search, the event stream, downloads and file operations. Only `/api/v1/health` and `/api/v1/info` are public.
- **Passwords:** stored as Argon2id hashes.
- **Sessions:** 256-bit random tokens, stored only as SHA-256 hashes and sent in an `HttpOnly`, `SameSite=Strict` cookie. Changing a password ends that user's sessions.
- **Rate limiting:** after 5 failed logins, logins are blocked for 5 minutes per client and per username.
- **User management:** add users, change passwords and delete users in Settings, or from the CLI:
  `docker exec -it diskscope python -m app.cli create-user alice`.

All users currently have the same (full) permissions. The authentication layer is a small provider interface (`backend/app/auth/base.py`). You can add a trusted reverse-proxy header, OIDC or LDAP provider there without changing any endpoint.

**Security notes**

- **Never expose DiskScope to the Internet without authentication and HTTPS.** Put it behind a reverse proxy that terminates TLS, or keep it on your LAN or VPN. With authentication disabled, anyone who can reach the port can browse everything that is indexed, and can modify writable roots.
- **Cross-site requests are blocked.** Every state-changing request must carry the `X-DiskScope-Request: 1` header, so other websites can't forge requests even when authentication is off.
- **Restrict the Host header.** Set `DISKSCOPE_ALLOWED_HOSTS=diskscope.lan,192.168.1.10` to block DNS-rebinding attacks.
- **Security headers:**
  - a strict Content-Security-Policy (no inline or third-party scripts)
  - `X-Frame-Options: DENY`
  - `nosniff`
  - `no-referrer`
  - no caching of API responses
- **Filenames can't inject code.** They are always rendered as text.

## Scanning

- **Initial scan:** starts at startup for roots that have never been scanned, and when you add a root. The scan is written progressively, so directories can be browsed while the rest is still being indexed.
- **Automatic scan:** on by default, every hour. Change it in Settings, or set the default with `DISKSCOPE_SCAN_INTERVAL` in seconds.
- **Refresh Now:** the button in the header (or the `r` key) rescans the current root. Settings has per-root and all-root scan buttons. A root is never scanned twice at once; a duplicate request shows "Scan already in progress".
- **Incremental:** a rescan compares every entry with the cache and writes only differences:
  - new, deleted and modified files
  - type changes
  - directories renamed or moved within a root, detected by device and inode (their cached subtree is kept)

  A rescan of an unchanged tree writes nothing. Aggregates are recomputed bottom-up only for directories whose contents changed. File operations update only the affected entries and their ancestors.
- **Symlinks** are listed (🔗, with their target) but never followed, and never add to sizes or file counts.
- **Errors never stop a scan.** Permission errors, files vanishing mid-scan, broken links, invalid UTF-8 names and over-long paths are all handled. Failures are recorded per entry; see Settings → Usage breakdown → Inaccessible entries.
- **Missing roots are protected.** If a root is missing or unmounted, the scan aborts and **the cache is kept**. If a root that used to hold data is suddenly empty, the scan is refused as a likely unmounted filesystem. Use *Force scan* if it is really empty.
- **Controlled concurrency:** one scan runs at a time. Each scan uses a bounded pool (default 4) of parallel directory reads, which helps a lot on NFS/SMB. Database writes are batched into short transactions, and the write lock is released whenever the scanner waits on slow I/O.
- **Exclude patterns** are set in Settings: `.snapshot` matches names; `/backups/tmp` matches paths relative to the root. Excluded items still appear, marked *excluded* and without a size, so a folder like `/mnt` never looks mysteriously empty. When another root indexes that path (for example the System root excludes `/mnt/storage` and a Storage root covers it), the badge names that root and opening the item jumps there. Excluded items cannot be downloaded or used in file operations.
- **Hard links** are counted once per link, and sizes are apparent sizes (like `du --apparent-size`).
- **Opening a folder refreshes it.** Before a folder is shown, DiskScope re-lists that one folder (never its subfolders), so new, deleted and resized files appear immediately. New subfolders show "…" until the next scan measures them. This is skipped while the root is being scanned, and for 10 seconds after the same folder was refreshed.

### Running the scanner as a separate service

By default the web server also runs scans, on a background thread (`DISKSCOPE_SCANNER_MODE=embedded`). For a long-running install you can move scanning into its own process:

- Restarting or upgrading the web server no longer cancels a scan.
- A large scan no longer slows the UI, and the scanner can run at low CPU and I/O priority.
- Stopping the scanner puts its running scan back in the queue, and that scan resumes when the scanner starts again.

Set `DISKSCOPE_SCANNER_MODE=external` on the web server and run `python -m app.cli scanner` with the same `DISKSCOPE_DATA_DIR`. The two processes share nothing but the database: the web server queues scans and shows their live progress, and the scanner claims them, runs the automatic schedule and writes progress back. Only one scanner runs at a time; a second one waits. If no scanner is running, scans stay queued and the UI shows a warning.

Example systemd user units are in [`deploy/systemd/`](deploy/systemd/):

```bash
cp deploy/systemd/*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now diskscope-scanner diskscope
```

`python -m app.cli scan` (a one-off foreground scan) hands its work to the scanner service when one is running, instead of scanning alongside it.

## Using the UI

| Key | Action |
|---|---|
| `↑ ↓` / `j k`, `PgUp PgDn`, `Home End` | move |
| `Enter` / `→` | open directory (or details for a file) |
| `Backspace` / `←` | parent (`..`) |
| `[` `]` | previous / next page |
| `/` | search |
| `r` | refresh (rescan) |
| `s` / `o` / `t` | cycle sort column / reverse order / directories first |
| `Space` | select |
| `i` | details |
| `d` | delete |
| `F2` | rename |
| `m` / `c` | move / copy |
| `N` | new folder |
| `?` | help |

**Search syntax.** Searches are case-insensitive unless you tick *Case sensitive*. Terms combine with AND:

| Query | Matches |
|---|---|
| `movie` | names containing "movie" |
| `"movie collection"` | the exact phrase |
| `*.mkv` or `ext:mkv,iso` | files with that extension |
| `movie*2026?.mkv` | glob pattern on the whole name |
| `>10GB`, `<100MB`, `>=1.5G` | by size (binary units: `1K` = 1024). Directories use their recursive total |
| `type:file`, `type:dir`, `type:link` | by entry type |

Clicking a result opens the directory that contains it and highlights the result. For a directory result, it opens that directory.

## Dashboard widget (Homepage)

`GET /api/v1/widget` returns summary numbers (total size, file count, last scan, per-root status) for dashboards. It needs an API key, which unlocks this one read-only endpoint and nothing else. It returns no paths or file names:

```bash
cd backend && .venv/bin/python -m app.cli widget-key            # prints a new key (replaces the old one)
cd backend && .venv/bin/python -m app.cli widget-key --revoke   # disables it
```

Only a hash of the key is stored. With Docker, run the same command with `docker compose exec diskscope python -m app.cli widget-key`. Example [Homepage](https://gethomepage.dev) service:

```yaml
- DiskScope:
    href: http://diskscope.lan:8090
    icon: mdi-chart-donut
    widget:
      type: customapi
      url: http://diskscope.lan:8090/api/v1/widget
      headers:
        X-API-Key: dsw_...
      display: dynamic-list        # one line per root: "92.1 TiB · 3.07M files"
      mappings: { items: items, name: name, label: label }
```

For block fields use dotted paths such as `by_name.media.total_size` (`format: bytes`), `file_count` (`format: number`) or `last_scan` (`format: relativeDate`).

## Configuration reference

See [`.env.example`](.env.example) for all environment variables. Runtime options (scan interval, threads, excludes, UI mode, page size, search default, downloads) live in the database and are edited in Settings.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Root shows "Root path is not available … Is the filesystem mounted?" | The mount is missing inside the container. Check the `volumes:` entry and the host path. The cached data stays visible. |
| "Root directory is empty but the cache holds data" | The NFS/SMB share is probably not mounted. Mount it, or use *Force scan* if it really is empty now. |
| Many entries shown as 🔒 Inaccessible | The container user can't read them. Set `user:` to the owner, or grant read permission. |
| File-operation buttons missing | The root is not marked **File ops** in Settings, or the mount is `:ro` (then the OS refuses writes). |
| Scans are slow on NFS/SMB | Raise *Parallel directory reads* in Settings (for example 8–16), and exclude snapshot directories. |
| UI doesn't update live | A proxy is buffering Server-Sent Events. Disable buffering for `/api/v1/events` (DiskScope sends `X-Accel-Buffering: no` for nginx). The UI also polls every minute. |
| Locked out after enabling auth | `docker exec -it diskscope python -m app.cli set-password admin` |
| Logs | `docker logs diskscope` (JSON lines; set `DISKSCOPE_LOG_FORMAT=text` for plain text) |

Health check: `GET /api/v1/health`. API schema: `GET /api/openapi.json`.

## Development

See [BUILD.md](BUILD.md). In short: `make setup`, `make dev`, `make test`, `make lint`, `make build`.
