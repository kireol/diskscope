# DiskScope --- Claude Code / Cursor Build Specification

## Role

You are an autonomous senior full-stack engineer. Build the application
described in this document as a production-quality, self-hosted web
application.

The application is named **DiskScope**.

Do not merely create a prototype or skeleton. Implement the working
application end-to-end, including backend, frontend, database,
filesystem scanner, search, settings, authentication hooks, refresh
behavior, Docker deployment, tests, documentation, and error handling.

When a requirement is ambiguous, choose the simplest robust
implementation that preserves the requirements in this document. Do not
ask the user to make implementation decisions unless the decision
materially changes the architecture or creates a security/data-loss
risk.

------------------------------------------------------------------------

# 1. Product Goal

DiskScope is a self-hosted, read/write filesystem browser and disk-usage
analyzer inspired by `ncdu`.

It should allow a user to:

-   Configure multiple filesystem roots.
-   Browse files and directories through a web UI.
-   See the size of every file.
-   See the recursive total size of every directory.
-   See the recursive number of files contained in every directory.
-   Navigate into directories.
-   Navigate upward using `..`.
-   Search all indexed files and directories by name.
-   Click a search result and jump directly to its filesystem location.
-   Sort directory contents by name, size, percentage, modified time,
    and other useful metadata.
-   Filter/search by useful file properties such as extension and size.
-   Refresh the filesystem cache automatically.
-   Force an immediate refresh.
-   Continue browsing cached data while a scan is running.
-   Show scan progress.
-   Handle inaccessible directories without crashing.
-   Display symbolic links distinctly but never follow them.
-   Support pagination for extremely large directories.
-   Configure filesystem roots and scanning behavior from Settings.
-   Optionally enable authentication.
-   Eventually support file operations such as delete, rename, move,
    create directories, copy, and download.
-   Support both an ncdu-style interface and an optional modern
    interface.
-   Remain self-hosted with no cloud dependency.

The application is called **DiskScope** throughout the UI, source code,
documentation, Docker configuration, and project metadata.

------------------------------------------------------------------------

# 2. Important Design Principles

## 2.1 Cache-first architecture

The browser must NEVER repeatedly walk the live filesystem just to
display a directory.

The architecture should be:

``` text
Filesystem
    |
    v
Scanner / Change Detector
    |
    v
SQLite filesystem index
    |
    v
Fast API
    |
    v
Web UI
```

Browsing and searching should primarily operate against the SQLite
cache.

The live filesystem is used by the scanner and, when eventually
implemented, by explicit file operations.

## 2.2 Large filesystem support

The design must be capable of handling millions of filesystem entries.

Do not:

-   Load the entire filesystem into browser memory.
-   Return an entire directory containing hundreds of thousands of
    children in one API response.
-   Recalculate an entire filesystem on every page load.
-   Perform recursive filesystem walks for every search.
-   Store unnecessary duplicate metadata.

Use:

-   Database indexes.
-   Pagination.
-   Keyset pagination where appropriate.
-   Background scanning.
-   Incremental updates.
-   Efficient aggregate calculations.
-   Browser virtualization where appropriate.

## 2.3 Read/write separation

Filesystem inspection and filesystem mutation must be architecturally
separated.

Browsing, scanning, and searching should work independently from
destructive file operations.

Destructive operations must require explicit user actions and
confirmation.

------------------------------------------------------------------------

# 3. Target Deployment

Primary expected environment:

-   Ubuntu Linux.
-   Docker/Docker Compose preferred.

However, the application should not hard-code Ubuntu assumptions.

It should work anywhere Docker can expose the configured filesystem
paths.

Example:

``` yaml
services:
  diskscope:
    image: diskscope:latest
    volumes:
      - /mnt/storage:/roots/storage:ro
      - /mnt/backups:/roots/backups:ro
```

If write operations are enabled, appropriate mounts can be read/write.

The application should document the security implications of read/write
mounts.

------------------------------------------------------------------------

# 4. Filesystem Roots

DiskScope supports multiple configured roots from V1.

Example:

``` text
Main Storage    /roots/storage
Backups         /roots/backups
NAS             /roots/nas
Media           /roots/media
```

Each root has:

-   Stable ID.
-   Display name.
-   Filesystem path.
-   Enabled/disabled state.
-   Read-only/read-write capability.
-   Scan status.
-   Last successful scan time.
-   Current scan state.
-   Error state if applicable.

The UI should have a root selector.

Example:

``` text
DISKSCOPE

Filesystem:
[ Main Storage ▼ ]

/mnt/storage
```

Users must not be able to escape a configured root through `..`,
symlinks, URL manipulation, or path traversal.

All paths must be normalized and validated against the configured root.

------------------------------------------------------------------------

# 5. Settings

Provide a Settings interface.

Settings should include at least:

## Filesystem roots

Allow administrators to:

-   Add root.
-   Remove root.
-   Enable/disable root.
-   Change display name.
-   Configure path.
-   Configure whether file operations are allowed for that root.

Initially, paths can be entered as paths visible to the DiskScope
process/container.

## Automatic scanning

Default:

``` text
Automatic scan: ON
Interval: 1 hour
```

The interval must be configurable.

Provide:

-   Enable/disable automatic scanning.
-   Scan interval.
-   Scan all roots.
-   Scan selected root.

## Manual scanning

Provide:

``` text
Refresh Now
```

and per-root refresh controls.

## Search settings

Provide:

-   Case-sensitive checkbox.
-   Default: OFF.

Search should otherwise be case-insensitive by default.

## UI mode

Default:

``` text
UI mode: ncdu
```

Provide an option to switch to a more modern UI.

Both modes must use the same backend/API.

## Authentication

Support optional authentication.

The architecture must make it possible to turn authentication on without
redesigning the application.

At minimum, provide a simple local-user authentication mechanism or an
authentication abstraction suitable for adding additional providers
later.

Do not make external identity providers a requirement for V1.

------------------------------------------------------------------------

# 6. Filesystem Scanner

The scanner is one of the most important components.

It should run as a background service/task.

## 6.1 Initial scan

On first startup:

1.  Load configured roots.
2.  Begin scanning immediately.
3.  Populate the SQLite cache progressively.
4.  Make already-indexed directories available through the UI while
    scanning continues.
5.  Never block the entire UI until the scan completes.

The UI must show:

``` text
Initial scan in progress

██████████████░░░░░░ 68%

Files scanned: 4,823,102
Directories scanned: 182,341
Current path:
/roots/storage/Movies/...
```

Exact progress percentage may be approximate if total work cannot be
known cheaply.

## 6.2 Incremental scanning

Do not blindly rebuild the entire database on every refresh.

The scanner should compare filesystem metadata with cached metadata
where practical.

At minimum detect:

-   New files.
-   Deleted files.
-   Modified files.
-   Renamed/moved entries where reliably detectable.
-   New directories.
-   Deleted directories.
-   Changed directory metadata.

Use metadata such as:

-   Size.
-   Modification time.
-   Inode where available.
-   Device ID where useful.
-   File type.

The implementation may perform periodic directory scans rather than
attempting to implement a complicated OS-specific watcher system.

A filesystem watcher can be added later.

## 6.3 Directory aggregate recalculation

For every directory maintain:

-   Recursive byte size.
-   Recursive file count.
-   Recursive directory count if useful.
-   Direct child count.
-   Last scan time.

When a file changes:

``` text
file
  |
  v
parent directory
  |
  v
parent's parent
  |
  v
...
```

Update affected aggregate values upward.

Do not recursively recalculate unrelated parts of the filesystem.

## 6.4 File count requirement

For every directory displayed in DiskScope, show:

``` text
Files: 1,284
```

This number means the number of files **recursively contained within the
directory**, not merely immediate children.

Example:

``` text
Movies
Size: 428.7 GB
Files: 3,841
```

The count must include files inside all nested subdirectories.

If symbolic links are not followed, linked files must not be counted
through the link.

------------------------------------------------------------------------

# 7. Filesystem Entry Types

Support at minimum:

-   Regular file.
-   Directory.
-   Symbolic link.
-   Inaccessible entry.
-   Other filesystem types where discoverable.

## Symbolic links

Symbolic links must:

-   Be displayed.
-   Have a visually distinct color/icon.
-   Never be followed during scanning.
-   Never contribute the target's size to directory aggregates.
-   Not cause recursive traversal loops.

Display something similar to:

``` text
🔗 Some Link
```

with a distinct visual treatment.

## Inaccessible entries

If the scanner encounters permission errors:

-   Do not crash.
-   Record the entry/error.
-   Display it in the UI as inaccessible where possible.
-   Continue scanning the remainder of the filesystem.

Example:

``` text
🔒 private-data
Inaccessible
```

Do not fabricate a size for inaccessible data.

------------------------------------------------------------------------

# 8. Database

Use SQLite for V1.

Design the schema for millions of entries.

A reasonable starting schema is:

## roots

``` text
id
name
path
enabled
allow_writes
created_at
updated_at
last_scan_started
last_scan_completed
scan_status
scan_error
```

## filesystem_entries

``` text
id
root_id
parent_id
name
relative_path
entry_type
size_bytes
recursive_size_bytes
recursive_file_count
recursive_directory_count
mtime_ns
ctime_ns
inode
device
mode
is_accessible
error_code
error_message
scan_generation
created_at
updated_at
```

Do not assume this schema is final. Adjust it if a better
normalized/indexed design is appropriate.

Important indexes should include:

-   `(root_id, parent_id)`
-   `(root_id, relative_path)`
-   `(root_id, name)`
-   Search-oriented indexes.
-   Any indexes required for efficient sorting and pagination.

Avoid storing a second full absolute path for every entry unless there
is a clear performance reason.

The canonical filesystem path should be derivable from root + relative
path.

------------------------------------------------------------------------

# 9. Search

Search is global within the selected root or optionally across all
roots.

The search box is at the top of the main interface.

Example:

``` text
[ 🔍 Search files and folders... ]
```

Search both:

-   File names.
-   Directory names.

Default:

``` text
Case insensitive: ON
```

Provide a checkbox:

``` text
☐ Case sensitive
```

## Search examples

Simple:

``` text
movie
```

Should match:

``` text
Movie.mkv
movie collection
MyMovie.iso
```

depending on search semantics.

Support useful filters such as:

``` text
*.mkv
*.iso
*.zip
```

and size comparisons:

``` text
>10GB
<100MB
```

The exact syntax can be implemented cleanly and documented.

Do not make an overcomplicated query language mandatory for V1.

## Search results

Display:

``` text
Name
Type
Size
Full path
Modified
```

Example:

``` text
Movie.mkv
14.2 GB
/Movies/2026/Movie.mkv
```

Clicking a result must navigate to its containing directory and
highlight/select the result.

If the result is a directory, clicking it should open the directory.

Search must use the cache rather than walking the live filesystem.

For very large datasets, consider SQLite FTS5 for name search if it
provides a clear benefit.

------------------------------------------------------------------------

# 10. Directory Browser

The primary screen should resemble `ncdu`.

Default layout:

``` text
DiskScope
Main Storage

Path: /Movies

Name                         Size       Files       Modified
----------------------------------------------------------------
..                           --         --          --
Movies                       1.82 TB    12,421      Sep 20
TV                           912 GB     8,124       Sep 19
Downloads                    128 GB     1,842       Sep 20
movie.mkv                    14.2 GB    1           Sep 18
archive.zip                  8.1 GB     1           Sep 10
```

The actual UI should be dense and efficient.

## Navigation

Clicking a directory opens it.

`..` moves to the parent directory.

At a configured root, `..` must not escape the root.

Show the current path prominently.

Consider breadcrumbs in addition to `..`:

``` text
Main Storage / Movies / 2026 / September
```

## Directory rows

Every directory should display:

-   Recursive size.
-   Recursive file count.
-   Modification time where meaningful.
-   Optional percentage of parent.

Example:

``` text
Movies
1.82 TB
12,421 files
```

## File rows

Every file should display:

-   Exact/human-readable size.
-   Modified time.
-   File type/extension where useful.

------------------------------------------------------------------------

# 11. Sorting

Support sorting by:

-   Name.
-   Size.
-   Recursive size.
-   File count.
-   Percentage of parent.
-   Modified time.
-   Type.

When sorting by size:

**Directories and files must be mixed together.**

Example:

``` text
Movies/          1.8 TB
Backups/         900 GB
giant.iso        500 GB
Downloads/       200 GB
movie.mkv        100 GB
```

Do not force directories to the top when the selected sort is size.

Name sorting may place directories first if that is the most usable
behavior, but preserve a clear and predictable sorting model.

------------------------------------------------------------------------

# 12. Pagination

Directories can contain hundreds of thousands of entries.

Do not return all entries at once.

Implement pagination.

Default page size might be:

``` text
250
```

Allow a configurable page size such as:

``` text
100 / 250 / 500 / 1000
```

The backend must perform pagination at the database layer.

For extremely large directories, prefer keyset/cursor pagination over
expensive large SQL OFFSET queries where appropriate.

------------------------------------------------------------------------

# 13. Refresh System

There are two refresh concepts.

## Automatic refresh

Default:

``` text
Every 1 hour
```

Configurable in Settings.

## Manual refresh

Provide:

``` text
🔄 Refresh Now
```

Manual refresh should start a background scan.

It must not freeze the UI.

If a scan is already running, clicking Refresh Now should not start
unlimited duplicate scans.

Show:

``` text
Scan already in progress
```

or provide a safe restart/queue behavior.

## Scan status

Always expose:

-   Idle.
-   Scanning.
-   Complete.
-   Error/partial.
-   Last successful scan.
-   Current scan duration.
-   Files processed.
-   Directories processed.
-   Errors.

------------------------------------------------------------------------

# 14. UI Modes

## Default: ncdu mode

The default UI should be dense, fast, keyboard-friendly, and
information-rich.

It should feel inspired by ncdu rather than like a generic file manager.

Useful keyboard navigation is encouraged:

-   Arrow keys.
-   Enter.
-   Backspace / left arrow for parent.
-   `/` for search.
-   `r` for refresh.
-   `s` for sort.

Do not sacrifice normal mouse interaction.

## Optional modern mode

Provide a settings option to switch to a more modern visual
presentation.

It can include:

-   Cards.
-   Larger icons.
-   More whitespace.
-   Graphical usage bars.
-   Charts.
-   Cleaner search controls.

The two modes should share the same API and data model.

------------------------------------------------------------------------

# 15. Disk Usage Visualization

Include useful visual disk-usage information.

At minimum:

-   Percentage of parent.
-   Total root usage.
-   Free space if available from the filesystem.
-   Used space.
-   Total capacity.

Example:

``` text
Main Storage

Used: 8.7 TB / 9.6 TB

███████████████████████████████████████████░░░
```

Also provide a useful graphical breakdown in the UI.

A treemap or similar visualization is encouraged if it can be
implemented without compromising the core ncdu interface.

Do not make visualization a prerequisite for browsing.

------------------------------------------------------------------------

# 16. File Operations

V1 must support the architecture for file operations.

Implement:

-   Delete.
-   Rename.
-   Move.
-   Create directory.
-   Copy.
-   Download.

These operations must be explicitly user initiated.

## Safety requirements

For destructive actions:

-   Require confirmation.
-   Clearly display the affected path.
-   Do not silently delete recursively.
-   Respect configured root boundaries.
-   Prevent path traversal.
-   Never follow symlinks as a shortcut around root boundaries.

For copy/move operations:

-   Validate destination.
-   Prevent accidental overwriting unless explicitly confirmed.
-   Show progress for large operations.

After a mutation:

1.  Update/invalidate the affected cache records.
2.  Recalculate affected directory aggregates.
3.  Update the UI.

If the configured root is read-only, file mutation controls must be
disabled.

------------------------------------------------------------------------

# 17. Authentication

Authentication is optional.

The application should support:

``` text
Authentication: Disabled
```

by default for a LAN-only installation.

When enabled:

-   Require login.
-   Protect API endpoints.
-   Protect file operations especially strongly.
-   Use secure password storage.
-   Use secure sessions/tokens.
-   Do not store plaintext passwords.
-   Provide logout.

Keep authentication behind a clean abstraction so future integration
with reverse proxies/OIDC/LDAP/etc. is possible.

Do not require an external identity provider for V1.

------------------------------------------------------------------------

# 18. API

Create a clean versioned REST API.

Suggested endpoints:

``` text
GET    /api/v1/roots
GET    /api/v1/roots/{root_id}
GET    /api/v1/browse
GET    /api/v1/entry/{id}
GET    /api/v1/search
GET    /api/v1/stats
GET    /api/v1/scans
POST   /api/v1/scans
GET    /api/v1/settings
PUT    /api/v1/settings
```

File operations:

``` text
POST   /api/v1/files/delete
POST   /api/v1/files/rename
POST   /api/v1/files/move
POST   /api/v1/files/copy
POST   /api/v1/directories
GET    /api/v1/files/download
```

Do not blindly copy this endpoint list if a cleaner REST design is
better.

API responses should be compact and predictable.

Use proper HTTP status codes.

Validate all input.

Never trust a client-provided filesystem path.

------------------------------------------------------------------------

# 19. Real-Time Updates

A lightweight real-time mechanism is desirable.

Use WebSocket or Server-Sent Events for:

-   Scan progress.
-   Scan completion.
-   Cache changes.
-   UI refresh notifications.

The browser should be able to display:

``` text
Scanning...
```

and automatically refresh the current directory when a relevant scan
completes.

If real-time updates add unnecessary complexity, Server-Sent Events are
preferred over a more complicated WebSocket architecture.

------------------------------------------------------------------------

# 20. Frontend Technology

Use:

-   React.
-   TypeScript.
-   Vite.

Use a lightweight UI/component system only if it improves consistency.

Do not build an unnecessarily huge frontend framework stack.

Use strict TypeScript.

Keep components modular.

Suggested areas:

``` text
frontend/
  src/
    components/
    pages/
    hooks/
    api/
    types/
    stores/
    utils/
```

------------------------------------------------------------------------

# 21. Backend Technology

Use:

-   Python.
-   FastAPI.
-   SQLite.
-   SQLAlchemy or another well-supported database layer.
-   Pydantic models.
-   Background scanning service.

Keep the scanner modular and testable independently from FastAPI.

Suggested:

``` text
backend/
  app/
    api/
    auth/
    db/
    scanner/
    filesystem/
    services/
    models/
    schemas/
    main.py
```

------------------------------------------------------------------------

# 22. Scanner Concurrency

The scanner must not create an unbounded number of threads/tasks.

Use controlled concurrency.

Filesystem scans should be efficient on:

-   Local SSD.
-   HDD.
-   NFS.
-   SMB/CIFS.
-   Docker-mounted paths.

Avoid assuming all filesystem operations have local-disk latency.

Where practical, batch database writes during scanning.

Do not commit every individual file as a separate SQLite transaction.

Use transactions/batches to improve performance.

------------------------------------------------------------------------

# 23. SQLite Performance

Configure SQLite appropriately for a server application.

Consider:

-   WAL mode.
-   Appropriate synchronous setting.
-   Busy timeout.
-   Batched writes.
-   Transactions.
-   Useful indexes.
-   Foreign keys.

Do not sacrifice database integrity simply for speed.

The scanner and API must safely coexist.

------------------------------------------------------------------------

# 24. Error Handling

The application must gracefully handle:

-   Permission denied.
-   File disappears during scan.
-   Directory disappears during scan.
-   Broken symlink.
-   Network filesystem unavailable.
-   NFS timeout.
-   SMB disconnect.
-   Invalid UTF-8 filenames.
-   Extremely long paths.
-   Files changing during scan.
-   SQLite locking/contention.
-   Out-of-disk-space errors.
-   Container mount missing.
-   Root becoming unavailable.

Errors should be logged with useful context.

User-facing errors should be understandable without exposing sensitive
internals.

------------------------------------------------------------------------

# 25. Logging

Provide structured application logging.

Log:

-   Startup.
-   Shutdown.
-   Scanner start/end.
-   Scan errors.
-   Filesystem errors.
-   API errors.
-   Authentication events.
-   File operations.

Do not log passwords, authentication secrets, or unnecessary sensitive
file contents.

------------------------------------------------------------------------

# 26. Docker

Provide:

``` text
Dockerfile
docker-compose.yml
.dockerignore
```

The container should run as a non-root user where practical.

Document when root privileges are actually required.

The application should persist:

``` text
/data
```

for SQLite/database/application configuration.

Example:

``` yaml
volumes:
  diskscope_data:

services:
  diskscope:
    volumes:
      - diskscope_data:/data
      - /mnt/storage:/roots/storage:ro
```

Document how to grant write access safely.

------------------------------------------------------------------------

# 27. Configuration

Support environment variables for deployment configuration.

Examples:

``` text
DISKSCOPE_DATA_DIR=/data
DISKSCOPE_LOG_LEVEL=INFO
DISKSCOPE_AUTH_ENABLED=false
DISKSCOPE_SCAN_INTERVAL=3600
```

Do not hard-code host filesystem paths.

Provide a sample `.env.example`.

------------------------------------------------------------------------

# 28. Security

Treat DiskScope as a potentially dangerous application because it can
inspect and eventually modify a server filesystem.

Requirements:

-   Prevent path traversal.
-   Constrain all paths to configured roots.
-   Do not follow symlinks.
-   Validate every file-operation target.
-   Never trust browser-provided paths.
-   Escape filenames in HTML.
-   Prevent XSS through malicious filenames.
-   Protect API endpoints when authentication is enabled.
-   Require confirmation for destructive operations.
-   Use secure password hashing.
-   Avoid secrets in source code.
-   Use secure HTTP headers where appropriate.
-   Document that exposing DiskScope to the Internet without
    authentication/reverse-proxy protection is unsafe.

------------------------------------------------------------------------

# 29. Accessibility and Usability

Even though the default style is ncdu-like, support:

-   Keyboard navigation.
-   Visible focus.
-   Semantic controls.
-   Reasonable contrast.
-   Tooltips where icons are ambiguous.
-   Responsive layout.

Dark mode only.

Do not implement a light theme in V1.

------------------------------------------------------------------------

# 30. Testing

Build real tests.

## Backend unit tests

Test:

-   Path normalization.
-   Root boundary protection.
-   Symlink handling.
-   Permission errors.
-   File counting.
-   Recursive directory size.
-   Incremental updates.
-   Deleted files.
-   Changed files.
-   Search.
-   Case sensitivity.
-   Pagination.
-   Sorting.
-   File operations.
-   Authentication.

## Scanner integration tests

Create temporary filesystem trees such as:

``` text
root/
  a.txt                 10 MB
  b.iso                 4 GB
  movies/
    movie1.mkv          2 GB
    movie2.mkv          3 GB
    old/
      movie3.mkv        1 GB
```

Verify:

``` text
root recursive size = 10 GB-ish
movies recursive size = 6 GB
movies recursive file count = 3
```

Use generated temporary files rather than huge real files where
possible.

Test:

-   Add file.
-   Delete file.
-   Modify file size.
-   Add directory.
-   Delete directory.
-   Symlink.
-   Broken symlink.
-   Permission denied.
-   Nested directory aggregation.

## Frontend tests

Test:

-   Directory navigation.
-   `..`.
-   Search.
-   Search result navigation.
-   Sorting.
-   Pagination.
-   Refresh.
-   Scan progress.
-   Inaccessible entries.
-   Root selection.

------------------------------------------------------------------------

# 31. Development Experience

Include:

``` text
README.md
BUILD.md
.env.example
docker-compose.yml
Dockerfile
```

README should explain:

-   What DiskScope is.
-   Installation.
-   Docker deployment.
-   Root configuration.
-   Read-only vs read/write mounts.
-   Authentication.
-   Initial scan.
-   Automatic scanning.
-   Troubleshooting.

Include a development workflow such as:

``` text
make dev
make test
make lint
make build
```

or equivalent.

Provide useful scripts for:

-   Backend development.
-   Frontend development.
-   Tests.
-   Formatting.
-   Linting.
-   Docker build.

------------------------------------------------------------------------

# 32. Implementation Sequence

Implement in this order.

## Phase 1 --- Project foundation

Create:

-   Repository structure.
-   Backend.
-   Frontend.
-   Docker.
-   Configuration.
-   SQLite initialization.
-   Health endpoint.

Verify the project starts successfully.

## Phase 2 --- Filesystem scanner

Implement:

-   Root configuration.
-   Recursive scanner.
-   Database persistence.
-   File metadata.
-   Directory aggregate sizes.
-   Recursive file counts.
-   Symlink handling.
-   Inaccessible entries.
-   Scan progress.

Create scanner tests.

## Phase 3 --- Browser API

Implement:

-   Root list.
-   Directory browsing.
-   Pagination.
-   Sorting.
-   Entry details.
-   Statistics.

## Phase 4 --- ncdu UI

Implement:

-   Root selector.
-   Path/breadcrumb.
-   Directory listing.
-   `..`.
-   Sizes.
-   Recursive file counts.
-   Sorting.
-   Pagination.
-   Dark theme.
-   Keyboard navigation.

## Phase 5 --- Search

Implement:

-   Global search.
-   Case sensitivity.
-   Filename/directory matching.
-   Extension filters.
-   Size filters.
-   Search result navigation.

## Phase 6 --- Refresh system

Implement:

-   Automatic hourly scans.
-   Manual refresh.
-   Background scanning.
-   Scan status.
-   SSE/WebSocket updates.
-   Cache refresh.

## Phase 7 --- Modern UI

Implement optional modern UI mode.

## Phase 8 --- File operations

Implement:

-   Delete.
-   Rename.
-   Move.
-   Copy.
-   Create directory.
-   Download.

Include all safety checks.

## Phase 9 --- Authentication

Implement optional authentication and session handling.

## Phase 10 --- Hardening

Perform:

-   Security review.
-   Performance testing.
-   Large-directory testing.
-   Large-filesystem testing.
-   Docker testing.
-   Documentation cleanup.

------------------------------------------------------------------------

# 33. Definition of Done

DiskScope is not complete until all of the following work:

1.  Start with Docker Compose.
2.  Configure multiple filesystem roots.
3.  Perform an initial background scan.
4.  Browse directories without rescanning the live filesystem.
5.  Display individual file sizes.
6.  Display recursive directory sizes.
7.  Display recursive file counts.
8.  Navigate with folder clicks.
9.  Navigate with `..`.
10. Search the entire cached filesystem.
11. Toggle case-sensitive search.
12. Click search results to jump to their location.
13. Sort by size with files and directories mixed.
14. Paginate huge directories.
15. Display symbolic links distinctly without following them.
16. Display inaccessible entries without crashing.
17. Automatically scan every hour by default.
18. Manually trigger scans.
19. Continue browsing while scans run.
20. Show scan progress.
21. Update cached data after changes.
22. Show root disk usage/free space.
23. Provide ncdu UI by default.
24. Provide optional modern UI.
25. Provide settings.
26. Support optional authentication.
27. Support file operations with appropriate safeguards.
28. Pass automated tests.
29. Build successfully in Docker.
30. Include complete setup documentation.

------------------------------------------------------------------------

# 34. Agent Instructions

When implementing this project:

-   Do not stop after creating the architecture.
-   Actually implement each phase.
-   Run tests frequently.
-   Run the application locally during development.
-   Fix errors rather than documenting them as known issues.
-   Do not leave TODO placeholders for core requirements.
-   Do not replace required functionality with mocked data.
-   Do not use fake filesystem entries.
-   Do not make the frontend dependent on hard-coded sample data.
-   Keep the scanner and API independently testable.
-   Prefer simple, maintainable code over unnecessary abstraction.
-   Optimize for a real self-hosted server with potentially millions of
    files.
-   Preserve backward-compatible database migrations as the schema
    evolves.
-   Do not require Internet access for the application to function after
    dependencies are installed.
-   Do not send filesystem data to external services.

When a reasonable implementation choice is required, choose it and
document it.

At the end of implementation, provide a concise summary of:

-   What was built.
-   Files/components created.
-   How to run it.
-   Tests run and results.
-   Any remaining limitations that are genuinely outside the defined
    requirements.

The final result should be a working DiskScope application, not merely a
design document.
