# AGENTS.md — Guidelines for AI Coding Agents (`lumabadger-server`)

This repository houses the server component of **LumaBadger**, an open-source, lightweight personal media server tailored for macOS (Apple Silicon). It exposes a sandboxed virtual file browser, on-demand FFmpeg/VideoToolbox streaming, and SQLite-backed state tracking via a FastAPI asynchronous REST API.

---

## 1. Core Architectural Tenets (Do Not Deviate)

1. **No Heavyweight Media Catalog:** Do not crawl or index whole directory trees into a database on startup. Directory contents are inspected on demand when a client navigates into them.
2. **Zero ORM:** Do not introduce SQLAlchemy, SQLModel, Tortoise, or Peewee. Use raw, parameterized SQL queries executed via `aiosqlite`. Keep database code isolated in the storage layer.
3. **No Heavy Task Queues:** Do not introduce Celery, Redis, RQ, or RabbitMQ. All background work (thumbnail extraction, FFmpeg process spawning, session cleanup) must run via Python's built-in `asyncio` primitives (`asyncio.create_subprocess_exec`, `asyncio.TaskGroup`, or `asyncio.create_task`).
4. **Sandboxed Filesystem Security:** Clients must NEVER be allowed to traverse arbitrary Mac paths. All filesystem operations MUST enforce strict containment within the designated `path` of a configured source. Validate that `os.path.realpath(target)` begins with `os.path.realpath(source_root)`. Reject any path containing `..` or leading outside the source root.
5. **Opaque Identifiers:** The REST API must never expose raw Mac filesystem paths. Use stable, deterministic opaque hashes (e.g., URL-safe base64 or SHA-256 hex of `source_id:relative_path`) for IDs.
6. **Client Responsibility Boundary:** If an issue is explicitly a client concern (for example AVPlayer configuration, UI behavior, request construction, or client capability declarations), do not change server behavior to compensate. Report the issue and state the specific change required in the client instead.
7. **Single Owner of State:** Only the server process writes `config.yaml`, the SQLite database, and the caches. The native admin window is a presentation client that calls the server; it must never open the database or write configuration itself.
8. **Private Admin Transport:** Administration is exposed on a Unix domain socket under Application Support with `0600` permissions. Never add an admin HTTP listener on TCP, never serve admin HTML from the public API, and never weaken the socket permissions to make access easier.
9. **Runtime Paths Live in `runtime.py`:** Resolve Application Support paths, the admin socket, and the LaunchAgent plist through `lumabadger_server.runtime` (honoring `LUMABADGER_HOME`). Do not hardcode `~/Library/...` paths in new modules.
10. **Optional GUI Dependencies Stay Optional:** `pywebview` lives in the `ui` extra. Import it lazily with `importlib.import_module` inside entry points so the base install, `ruff`, `ty`, and `pytest` work without it.

---

## 2. Technology Stack & Tooling Commands

- **Python Version:** 3.12+
- **Package & Environment Manager:** `uv`
- **Web Framework:** `fastapi` with `uvicorn` (ASGI)
- **Data Validation:** `pydantic` v2
- **Database:** `aiosqlite` (SQLite 3 with WAL mode enabled)
- **Linter & Formatter:** `ruff`
- **Type Checker:** `ty` (or `mypy --strict`)
- **Test Runner:** `pytest` with `pytest-asyncio`
- **CLI Framework:** `click`

### Deterministic Commands for Agents

Run these commands to verify code changes before finalizing work:

```bash
# Install dependencies
uv sync

# Refresh the lockfile after dependency changes
uv lock

# Run formatters and linters
uv run ruff format .
uv run ruff check --fix .

# Run type checker
uv run ty check

# Run unit tests (with FFmpeg mocked)
uv run pytest tests/unit -v

# Run the local development server
uv run lumabadger-server --config config.yaml

# Background server lifecycle (PID file under Application Support)
uv run lumabadger-server --config config.yaml server --background
uv run lumabadger-server server stop
uv run lumabadger-server server restart

# Exercise the installed runtime
uv run lumabadger-server setup
uv run lumabadger-server ffmpeg status
uv run lumabadger-server agent install
uv run lumabadger-server admin
uv run lumabadger-server agent restart
uv run lumabadger-server status
uv run lumabadger-server pair
uv run lumabadger-server --version
uv run lumabadger-server upgrade
```

`--version` prints the installed package version, configuration path, and
managed FFmpeg version. `lumabadger_server.__version__` comes from the ignored,
hatch-vcs-generated `lumabadger_server/_version.py`; never hardcode it. The
package version is not `CAPABILITY_VERSION` in `api/routes_server.py`: clients
gate features on the capability version, while humans and `uv tool upgrade` use
the package version.

Set `LUMABADGER_PACKAGING_TEST=1` to run the opt-in wheel test, which builds the
wheel, installs it into a temporary `uv tool` directory, and exercises the
console script:

```bash
LUMABADGER_PACKAGING_TEST=1 uv run pytest tests/packaging -v
```

3. Directory Layout & Module Responsibilities

Agents must place new files in the appropriate layer according to this structure:

lumabadger-server/
├── pyproject.toml               # Dependencies, Ruff, and pytest configs
├── AGENTS.md                    # This instruction file
├── README.md                    # Product summary and documentation link
├── DOWNLOAD_CLIENT.md           # Companion guide for offline conversion jobs (canonical contract: contracts/openapi.yaml)
├── zensical.toml                # Zensical site configuration
├── contracts/                   # Canonical OpenAPI, TypeScript mirror, changelog
├── docs/                        # User-facing documentation site
├── lumabadger_server/
│   ├── __init__.py
│   ├── main.py                  # FastAPI app factory, lifespan, and routing
│   ├── config.py                # Pydantic Settings & YAML configuration loader
│   ├── cli.py                   # click commands: server (--background, stop, restart), pair, status, setup, ffmpeg, agent, admin, upgrade
│   ├── runtime.py               # Application Support paths, admin socket, LaunchAgent plist
│   ├── upgrade.py               # uv-tool upgrade flow: upgrade the package, refresh the binaries, restart the agent
│   ├── redaction.py             # Path redaction helpers for logs and error messages
│   ├── admin/                   # Local-only administration
│   │   ├── service.py           # Admin FastAPI app (settings, devices, maintenance, restart)
│   │   ├── server.py            # Uvicorn server bound to the 0600 Unix socket
│   │   ├── client.py            # Stdlib JSON client over the Unix socket
│   │   ├── bridge.py            # JavaScript bridge used by the native window
│   │   └── ui.py                # Optional pywebview window and embedded HTML
│   ├── macos/                   # macOS integration
│   │   └── launch_agent.py      # LaunchAgent plist generation and launchctl calls
│   ├── api/                     # REST API routers (FastAPI endpoints)
│   │   ├── __init__.py
│   │   ├── capabilities.py      # Shared client codec/container capability model
│   │   ├── dependencies.py      # Dependency injection (db connection, auth context)
│   │   ├── ranges.py            # Shared byte-range parsing and file chunking
│   │   ├── routes_server.py     # /server/info, /server/endpoints
│   │   ├── routes_sources.py    # /sources, /sources/{id}/browse
│   │   ├── routes_media.py      # /media/{id}, /thumbnails/{id}.jpg
│   │   ├── routes_downloads.py  # /downloads conversion jobs and artifacts
│   │   ├── routes_playback.py   # /playback/session, HLS manifests, stream endpoints
│   │   └── routes_history.py    # /history, /progress
│   ├── core/                    # Core business logic
│   │   ├── browser.py           # Sandboxed directory reader & opaque ID encoder
│   │   ├── security.py          # Device pairing token validation and path containment
│   │   ├── conversion_readiness.py # ffmpeg/ffprobe/disk probe gating conversion capabilities
│   │   ├── download_manager.py  # Background conversion jobs, dedup, expiry sweeps
│   │   └── session_manager.py   # Active HLS transcoding processes & cleanup
│   ├── media/                   # Media inspection & manipulation
│   │   ├── binaries.py          # Pinned ffmpeg/ffprobe manifest, resolver, installer
│   │   ├── cache.py             # Expiry pruning for on-disk caches
│   │   ├── downloads.py         # Download profile resolution and conversion arguments
│   │   ├── probe.py             # ffprobe wrapper (JSON output, aspect ratio, duration)
│   │   ├── scaling.py           # Shared video scaling and dimension helpers
│   │   ├── thumbnails.py        # Async frame extraction & JPEG caching
│   │   └── subtitles.py         # Subtitle extraction & WebVTT conversion
│   ├── storage/                 # Database & filesystem storage
│   │   ├── db.py                # aiosqlite connection pool and migration runner
│   │   ├── migrations.py        # Raw SQL DDL scripts and table initialization
│   │   └── repository.py        # Raw SQL query methods (devices, playback history)
│   └── discovery/
│       └── bonjour.py           # Zeroconf advertisement (_lumabadger._tcp.local)
└── tests/
    ├── conftest.py              # Shared fixtures (temp dirs, in-memory DB, mock FFmpeg)
    ├── unit/                    # Unit tests (Mocked subprocesses, pure functions)
    └── packaging/               # Opt-in wheel packaging test

4. Coding Standards & Conventions

4.1. Typing & Signatures

- Every function, method, and route handler must include explicit Python type annotations for all parameters and return values.
- Never use untyped dict or bare Any unless wrapping arbitrary dynamic JSON. Use Pydantic models for request/response payloads.

4.2. Database & SQL Rules

- All SQL queries must be parameterized (? placeholders). Never concatenate strings into SQL queries.
- Open SQLite connections with PRAGMA journal_mode = WAL; and PRAGMA foreign_keys = ON;.
- Keep table schema migrations idempotent (CREATE TABLE IF NOT EXISTS).

Example database pattern:

async with db.execute(
    """
    INSERT INTO playback_history (id, media_id, device_id, position_seconds, duration_seconds, completed, updated_at)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(id) DO UPDATE SET
        position_seconds = excluded.position_seconds,
        completed = excluded.completed,
        updated_at = excluded.updated_at
    """,
    (history_id, media_id, device_id, position, duration, 1 if completed else 0, now_ts)
) as cursor:
    await db.commit()

4.3. FFmpeg & Subprocess Rules

- Never use blocking subprocess.run or os.system.
- Always use await asyncio.create_subprocess_exec(*args, stdout=..., stderr=...).
- Capture stderr on failure and log the tail of the FFmpeg output for debugging.
- Use h264_videotoolbox when hardware acceleration is enabled; fall back to software libx264 if unavailable.
- Always isolate HLS segments into unique per-session directories (~/Library/Application Support/LumaBadger/transcode//). Clean up these directories when sessions terminate.
- Write the HLS media playlist as an EVENT playlist (`-hls_playlist_type event`) and publish it as soon as the first segment exists. On-demand sessions must never wait for `#EXT-X-ENDLIST` before answering a playlist request; that reintroduces the "Preparing stream" hang on long files. `HlsSessionManager.wait_for_playlist_start` handles this with `PLAYLIST_START_TIMEOUT_SECONDS`, and the API answers `503` plus `Retry-After` when the encoder is slower than the timeout.
- Keep the transcode filter chain ending in `crop=trunc(iw/2)*2:trunc(ih/2)*2`. Legacy AVI and WMV sources routinely have odd dimensions, and H.264 encoders reject them without the crop.
- `h264_videotoolbox` can exist but fail to start (for example `Cannot create compression session`). Keep the `HARDWARE_STARTUP_WAIT_SECONDS` retry that restarts the session with the software encoder.
- Thumbnail extraction seeks to ~10% of the duration on a cache miss, so pass a `duration_provider` (backed by `probe_media`) when the caller has no duration; without it the seek is skipped and legacy files can yield a black lead-in frame. Never add per-container thumbnail special cases.
- Direct Play eligibility is decided from the probed container plus every audio and video codec. When adding codec support, extend the codec sets and the `/server/info` capability payload together, and cover both the direct-play and forced-transcode paths in tests.
- Offline conversions are separate from live playback: `DownloadManager` owns its own concurrency semaphore (`download.conversion_sessions`), queue, and artifact directory, and must never consume an HLS playback slot. Start FFmpeg conversions with `nice -n 10` where available and prefer VideoToolbox encoders, falling back to software exactly as the playback path does. Read only the first audio track.
- Prefer a remux when the client declares it can play the source container and codecs; re-encode only the tracks that are incompatible. Video artifacts are H.264/AAC MP4 and audio-only artifacts are M4A. Never claim a target codec the client did not ask for.
- Download artifacts are per-device, never shared. Deduplicate only against a non-terminal job with the same device, media, source fingerprint, and resolved profile. Acknowledged or expired jobs are gone: a later request starts a fresh conversion. Do not add a "delete your local copy first" rule on the server.
- Every interested client is a polling client. Return the job JSON and let it poll; do not hold a request open for the conversion. `POST /downloads` returns `202` for a new job and `200` when it reuses an active one.
- Conversions write to a `.part` file and atomically replace the final artifact only after the process exits successfully. Check the configured disk-buffer percentage before launching, and return `DISK_LOW`/`FFMPEG_UNAVAILABLE` as `503` instead of starting a doomed encode.
- `/api/v1/server/info` advertises `download_jobs` and `download_quality_renditions` only when conversion can start: ffmpeg and ffprobe are available and the download cache has free disk space above the configured disk buffer. Recompute that readiness per request, omit both capabilities when it fails, and keep the direct `download` capability unconditional. Runtime failures still return `503` `FFMPEG_UNAVAILABLE`/`DISK_LOW`, so clients must handle those create responses too.
- The sweeper is the only component that deletes expired artifacts, and it must skip artifacts with an open byte-range stream (`stream_opened`/`stream_closed`). Acknowledging shortens the expiry to `download.ack_grace_seconds`; TTL and ack grace are "whichever comes first", not additive. Admin cache clearing must expire ready jobs whose artifact vanished.
- The canonical download contract is the download operations in `contracts/openapi.yaml`: job creation (202 for a new job, 200 for a reused active one), polling, artifact download, acknowledge, and cancel. Changing the download HTTP or job-state contract requires updating `contracts/openapi.yaml`, `contracts/types.ts`, `docs/api.md`, `DOWNLOAD_CLIENT.md` (companion guide only), and `contracts/CHANGELOG.md` together, plus `capability_version` when clients must gate the change.

4.4. Error Handling & HTTP Responses

- Use FastAPI's HTTPException with explicit status codes:
  - 400 Bad Request for malformed path requests.
  - 403 Forbidden for path traversal attempts or unauthorized pairing.
  - 404 Not Found for missing files, directories, or sessions.
  - 422 Unprocessable Entity for invalid query parameters or unparseable media.
- Never leak absolute Mac filesystem paths in HTTP error bodies.

4.5. Administration and UI Rules

- Keep the admin API narrow: settings, paired devices, PIN issuance, cache clearing, database optimize/reset, and restart. Do not add arbitrary SQL, filesystem browsing, or shell execution endpoints.
- The admin app receives the running `AppConfig`, the config path, the database path, the pairing manager, cache roots, and resolved binaries. It must not import the public API routers.
- Configuration writes go through `_write_config`: validate with `AppConfig.model_validate`, copy the current file to `<name>.bak`, write a temporary file, `fsync`, then `os.replace`. Never truncate `config.yaml` in place.
- Destructive operations require explicit confirmation (`RESET` for the database) and serialize through the admin maintenance lock.
- Revoking a device removes its playback history. `delete_paired_device` deletes the rows explicitly (so databases created before the `playback_history.device_id` foreign key still lose them) and `ON DELETE CASCADE` covers current schemas.
- "Optimize database" purges history rows whose `device_id` no longer exists (`repository.purge_orphaned_playback_history`) before `PRAGMA optimize`, `wal_checkpoint(TRUNCATE)`, and `VACUUM`, and reports the count through `MaintenanceResult.removed_records`. Keep that order: orphans must be gone before `VACUUM` reclaims the pages.
- The UI is static HTML with no build step and no external assets. Call server operations through the `AdminBridge` envelope (`{"ok": true, "data": ...}` or `{"ok": false, "error": ...}`) so failures render as messages instead of unhandled promise rejections.
- Source folders are chosen with the native webview dialog (`window.create_file_dialog(webview.FileDialog.FOLDER)`, wired through `AdminBridge.choose_source_folder`). The page only receives the id, name, and path, and returns them through `save_settings`, so the server stays the only writer.
- Every entry in the settings `FIELDS` array carries a one-sentence `hint`. The page renders it as a `title` tooltip on the label, the `?` marker, and the input, so every configuration option explains itself without a separate help page. Keep hints in sync with the configuration reference in `docs/configuration.md`.
- Source rows keep the fields the table does not edit (`read_only`, and any future keys) and merge the visible columns over them, so saving from the window never drops configuration it did not show.
- Do not add an HTTP admin listener, and do not fetch the socket from the page; the page talks to Python through the webview bridge.

4.6. macOS Integration Rules

- LaunchAgent plists use `RunAtLoad` and `KeepAlive` with `SuccessfulExit: false`, an absolute `ProgramArguments[0]` (launchd has no login-shell `PATH`), an explicit `--config`, and `WorkingDirectory` set to Application Support.
- Restart through `launchctl kickstart -k gui/<uid>/<label>`; install with `bootout` (tolerating "not loaded"), `bootstrap`, then `enable`.
- Keep `runner` injectable in launch-agent helpers so tests never touch the real `launchctl`.
- Managed binaries are pinned by URL and SHA-256 per architecture. Never download an unpinned "latest" build, and never skip checksum verification.
- The server refreshes the managed binaries on startup when the installed build predates the pinned one. Only the managed copies are ever replaced: a `binaries.ffmpeg` or `binaries.ffprobe` override is never touched, and a server that is not using the managed copy is left alone.
- `lumabadger-server upgrade` only works for a `uv` tool installation. It refuses with an install hint otherwise, refreshes the binaries through the *new* shim so the new pinned version applies, and restarts the LaunchAgent only when the plist exists.

4.7. Server Identity and Advertised Endpoints

- `GET /api/v1/server/info` is the public identity probe. Keep it unauthenticated and keep returning `server_id`.
- `GET /api/v1/server/endpoints` requires the normal device bearer dependency. Never expose the endpoint list from Bonjour TXT or any unauthenticated route.
- `lan` entries come from `local_ipv4_addresses()` in `discovery/bonjour.py`, which enumerates physical interfaces (`en*` on macOS, `eth*`/`wl*` on Linux) and skips virtual adapters (loopback `lo*`, VMware Fusion `vmnet*`, VPN `utun*`/`wg*`/`tailscale*`, Docker/bridge devices). Do not derive LAN addresses from `getaddrinfo`/hostname resolution: a VPN or DNS override can surface an unreachable address. Operators add virtual or proxy addresses through `network.advertised_urls`.
- `network.advertised_urls` entries are validated by `_normalize_advertised_url` in `config.py`: absolute `http`/`https`, host required, no credentials, query, or fragment, trailing slash stripped, and exact duplicates after normalization rejected. Do not verify reachability from the server; hairpin NAT makes self-checks misleading.
- `server_id` is derived from the server name and hostname. Renaming either invalidates saved pairings; document that behavior, and if it must change, persist an ID instead and describe the migration.

4.8. Public API Contract and Documentation

- `contracts/openapi.yaml` is the canonical public API contract. `contracts/types.ts` mirrors its schemas, `contracts/CHANGELOG.md` records contract versions and decisions, and `contracts/open-questions.md` tracks unresolved gaps. `docs/api.md` is the human-readable reference; `DOWNLOAD_CLIENT.md` is a non-normative companion guide for the download job lifecycle, and the download operations in `contracts/openapi.yaml` are canonical.
- Every public API change ships in the same commit as its contract update. Do not merge a route, schema, status code, header, auth rule, error code, or advertised capability change while the canonical spec or `docs/api.md` still describes the old behavior.
- Update `contracts/types.ts` whenever a request, response, or shared schema changes. Change the download operations in `contracts/openapi.yaml` whenever the download job lifecycle, status codes, retry behavior, or artifact behavior changes, and update `DOWNLOAD_CLIENT.md` to match.
- Add a `contracts/CHANGELOG.md` section for every contract revision, and keep `info.version` in `openapi.yaml` equal to the top changelog heading. Use PATCH for documentation-only clarifications.
- Bump `capability_version` in `api/routes_server.py` only when clients must gate a feature on the new behavior. A contract change that is backward-compatible and requires no client gate does not bump it.
- Remove resolved items from `contracts/open-questions.md`; add new unresolved questions there instead of leaving them only in chat or commit messages.
- Run `uv run pytest tests/unit/test_openapi.py -q` after changing the contract. `contracts/README.md` has the full artifact roles, checklist, and versioning rules.

5. Testing Requirements for Agents

1. Unit Tests (tests/unit/):
  - Must run completely offline without depending on external binaries (ffmpeg, ffprobe).
  - Mock subprocess calls using unittest.mock.patch("asyncio.create_subprocess_exec").
  - Test directory containment rigorously: supply paths like ../../etc/passwd or /System and assert that the browser raises a security exception.
  - Test database queries using an in-memory SQLite database (:memory:).

2. Coverage Expectations:
  - Any new endpoint or service method added by an agent must be accompanied by corresponding unit tests.
  - Both successful operations and failure edge cases (invalid tokens, file not found, unreadable media) must be verified.

3. Administration and UI Tests:
  - Use `fastapi.testclient.TestClient` against `create_admin_app` for admin routes; assert on-disk YAML, the `.bak` copy, and `restart_required`.
  - Exercise `AdminClient` with an injected `connection_factory` instead of a real socket; restricted sandboxes may deny `AF_UNIX` bind.
  - Do not require `pywebview` in tests; monkeypatch `importlib.import_module` to assert the friendly missing-dependency error.

4. CLI Tests:
   - Drive commands with `click.testing.CliRunner` and pass `--config` explicitly.
   - Stub the HTTP probe (`urllib.request.urlopen`) instead of starting a server, and seed SQLite fixtures through `connect_database` rather than hand-written inserts.
   - `status` must exit zero when the server is stopped or the configuration is missing; only an unreadable configuration file exits non-zero.
   - `status` also reports the background PID file state; a missing, stale, or unrelated PID must not make it fail.