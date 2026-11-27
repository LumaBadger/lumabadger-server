# OpenVideo Server (`openvideo-server`)

An open-source, lightweight personal media streaming server designed as a modern alternative to Air Video HD. Tailored specifically for macOS (Apple Silicon first), OpenVideo Server indexes local media directories on demand, orchestrates FFmpeg/VideoToolbox transcoding, serves HLS and Direct Play streams, extracts thumbnails, and maintains playback state for client apps.

---

## 1. Product Philosophy & Goals

- **No Media Center Bloat:** Not an all-in-one catalog manager like Plex or Jellyfin. No forced web scrapers, TVDB/TMDB dependencies, or complex user-management tiers.
- **File-System First:** Acts as a specialized virtual file server. Directory contents are browsed live on demand; files are not constantly ingested into a massive catalog database.
- **Direct Play First:** Stream original files whenever compatible. Remux containers when codecs match (Direct Stream), and fall back to on-demand transcoding only when strictly necessary.
- **Hardware-Accelerated:** Leverage Apple Silicon’s `VideoToolbox` framework via FFmpeg to achieve low-latency, energy-efficient hardware encoding.
- **Local Sovereignty:** No mandatory cloud accounts or external relays. Operates locally via Bonjour/mDNS, and remotely via direct HTTPS/port forwarding or private VPN overlays (e.g., Tailscale).

---

## 2. System Architecture

The server is implemented in **Python 3 (AsyncIO) + FastAPI + Uvicorn**, interacting with the macOS filesystem, SQLite for persistent operational data, and child processes executing `ffmpeg` and `ffprobe`.

```
                    +----------------------------------------+
                    |             iOS Client App             |
                    +----------------------------------------+
                                        |
                         HTTP/JSON API  |  HLS / Byte-Range Stream
                                        v
+--------------------------------------------------------------------------+
| OpenVideo Server (FastAPI / Uvicorn Runtime)                             |
|                                                                          |
|  +--------------------+   +--------------------+   +------------------+  |
|  |   API Layer        |   | Virtual File       |   | Playback         |  |
|  |   (Auth, OpenAPI   |-->| Browser            |-->| Orchestrator     |  |
|  |    Docs)           |   | (Sources Sandboxed)|   | (Direct vs HLS)  |  |
|  +--------------------+   +--------------------+   +------------------+  |
|            |                                                |            |
|            v                                                v            |
|  +--------------------+   +--------------------+   +------------------+  |
|  | SQLite Storage     |   | Thumbnail Engine   |   | FFmpeg Engine    |  |
|  | (History, Devices, |   | (Async FFmpeg      |   | (VideoToolbox /  |  |
|  |  Sessions)         |   |  Frame Capture)    |   |  Subtitles / VTT)|  |
|  +--------------------+   +--------------------+   +------------------+  |
+--------------------------------------------------------------------------+
             |                                                |
             v                                                v
+-----------------------------+               +----------------------------+
| Configuration & Cache       |               | Local Media Storage        |
| ~/Library/Application Support|               | /Volumes/Media/...         |
|   ├── config/config.yaml    |               | /Users/.../Movies          |
|   ├── database/openvideo.db |               | (Configured Sources)       |
|   ├── cache/thumbnails/     |               +----------------------------+
|   └── transcode/<session_id>|
+-----------------------------+
```

### Core Components
1. **FastAPI Application:** Serves REST endpoints, OpenAPI documentation, and asynchronous byte-range video streaming.
2. **Virtual File Browser:** Traverses configured source directories on demand, validating and sandboxing paths against path-traversal attacks (`..`). Paginated listings sort lightweight directory names and build metadata plus opaque IDs only for the requested page.
3. **Media Inspector (`ffprobe`):** Probes duration, container, video/audio codecs, display dimensions, orientation/rotation tags, and subtitle tracks. Successful results are cached in a bounded in-memory LRU keyed by file size + modification time; probe concurrency and runtime are capped.
4. **Transcoding Pipeline (`ffmpeg`):**
   - Direct Play: Serves native MP4/M4V/MOV video and M4A/MP3/WAV/ADTS AAC/CAF/AIFF audio directly via HTTP Byte-Range requests.
   - Remuxing: Repackages compatible video/audio streams into an MPEG-TS / fragmented MP4 container.
   - Transcoding: Converts incompatible streams to H.264 (`h264_videotoolbox`, falling back to `libx264`) + AAC stereo in an HLS (`.m3u8` + `.ts`) pipeline. Legacy containers such as AVI (DivX/Xvid MPEG-4 Part 2), WMV (WMV3), and FLV (FLV1/Sorenson Spark) always take this path, and the video filter crops to even dimensions so odd-sized sources still encode.
5. **Thumbnail Generator:** Grabs a keyframe frame (~10% into the media) asynchronously, scales it (max 480px), and persists it into the filesystem cache. Extraction concurrency and runtime are capped. When the client has not already supplied a duration, the route asks `ffprobe` first, because seeking into legacy files without a duration can land on the black lead-in.
6. **Subtitle Processor:** Extracts embedded SRT/SSA/ASS tracks or locates external sidecar files, converting text tracks into WebVTT for native iOS rendering.
7. **Discovery Service:** Broadcasts local service advertisements via Bonjour (`_openvideo._tcp.local`) using `zeroconf`.

---

## 3. Directory Layout & File Storage Conventions

On macOS, OpenVideo isolates runtime, cache, and operational state inside `~/Library/Application Support/OpenVideo/`:

```
~/Library/Application Support/OpenVideo/
├── config/
│   └── config.yaml          # Static server definitions, configured sources, port
├── database/
│   └── openvideo.db         # SQLite: pairing keys, playback history, resume positions
├── bin/
│   ├── ffmpeg               # Pinned, checksum-verified helper binaries
│   └── ffprobe
├── cache/
│   ├── thumbnails/          # Hash-partitioned JPEG frame previews (e.g., ab/c123.jpg)
│   ├── subtitles/            # Hash-partitioned extracted WebVTT subtitle tracks
│   └── downloads/            # Offline conversion artifacts with expiry tracking
├── transcode/
│   └── <session-uuid>/      # Isolated temp folders for HLS playlists and segments
├── media_identifiers.json   # Persistent opaque IDs for browsing across restarts
├── logs/
│   ├── server.log           # Detached/LaunchAgent stdout
│   └── server.error.log     # Detached/LaunchAgent stderr
├── server.pid               # PID of the detached server, when running
└── admin.sock               # 0600 Unix socket for the local admin window
```

### Configuration (`config.yaml`) Specification
```yaml
server:
  name: "Jesse's Mac Studio"
  port: 8080
  bind_address: "0.0.0.0"

network:
  local_discovery: true
  remote_access_enabled: true
  require_pairing: true
  trusted_proxies: [] # e.g. ["127.0.0.1/32", "::1/128"]
  advertised_urls: [] # e.g. ["https://media.example.com:8443"]

playback:
  max_simultaneous_transcodes: 2
  hardware_acceleration: true # VideoToolbox (Apple Silicon)
  preferred_video_codec: "h264"
  preferred_audio_codec: "aac"
  session_idle_timeout_seconds: 300
  hls_segment_seconds: 4
  disk_buffer_percent: 10
  transcode_cache_quota_gb: 20

sources:
  - id: "src-movies"
    name: "Movies"
    path: "/Volumes/Media/Movies"
    enabled: true
    read_only: true
  - id: "src-home-videos"
    name: "Family & iPhone Clips"
    path: "/Users/jesse/Movies/Family"
    enabled: true
    read_only: true

cache:
  thumbnail_max_dimension: 480
  cache_retention_days: 30

binaries:
  ffmpeg: null               # Optional absolute override
  ffprobe: null
```

Binary resolution order is the `binaries.*` override, then the managed copies in
`bin/`, then `PATH`.

### Install on macOS

OpenVideo Server supports macOS on Apple Silicon (`arm64`) only. The managed
FFmpeg builds are pinned for that architecture. Intel Macs, Linux, and Windows
are not supported.

OpenVideo is distributed as a `uv` tool rather than a bundled `.app`. `uv` pins
the interpreter, installs the dependencies into an isolated tool environment,
and exposes the `openvideo-server` shim on `PATH`. Nothing is quarantined, so no
notarization step is required.

```bash
uv tool install --from /path/to/openvideo-server openvideo-server
openvideo-server setup
openvideo-server agent install
```

`setup` creates the Application Support directories, downloads the pinned
`ffmpeg` and `ffprobe` builds for the current architecture into
`~/Library/Application Support/OpenVideo/bin/` (verified against recorded
SHA-256 digests), and writes a default `config.yaml`. `agent install` registers
`com.openvideo.server` as a LaunchAgent, so the server starts at login and is
restarted if it exits. Launchd does not inherit a login shell `PATH`, so the
plist invokes the absolute shim path and passes `--config` explicitly. The
former top-level `install-agent`, `uninstall-agent`, and `restart` commands
remain as hidden deprecated aliases.

Check the server's state without opening the admin window:

```bash
openvideo-server status
```

It reports the configuration path and validity, whether the configured address
answers `/api/v1/server/info` (name, version, pairing state), the source count,
paired-device and playback-history totals in the database, whether the
LaunchAgent is installed, and the background server PID file state. It exits
zero even when the server is stopped; only an unreadable configuration file
fails. Pass `--config PATH` to inspect a non-default configuration.

To run the server from the terminal without launchd, use
`openvideo-server server`. Add `--background` to detach it when the command
exits: stdout is appended to
`~/Library/Application Support/OpenVideo/logs/server.log` and stderr to
`server.error.log` in the same directory, matching the LaunchAgent. The command
prints the new PID and both log paths, and refuses to start if the configured
address already answers.

Background starts record their PID in
`~/Library/Application Support/OpenVideo/server.pid`. Use
`openvideo-server server stop` to send SIGTERM (escalating to SIGKILL after ten
seconds) and remove the file, or `openvideo-server server restart` to stop and
start a fresh background process. A stale PID file is removed automatically; a
PID that belongs to another program is never signaled. Foreground servers and
the LaunchAgent are not tracked by this file: use Ctrl-C or
`openvideo-server agent restart` for those.

Check or refresh the media binaries at any time:

```bash
openvideo-server ffmpeg status
openvideo-server ffmpeg install --force
openvideo-server ffmpeg update
```

To update the server, reinstall the tool and restart the agent:

```bash
uv tool install --reinstall --from /path/to/openvideo-server openvideo-server
openvideo-server agent restart
```

Uninstall with `openvideo-server agent uninstall` and
`uv tool uninstall openvideo-server`. The Application Support directory is left
in place so configuration and history survive a reinstall.

### Versioning

The package version is derived from Git tags by `hatch-vcs`; do not edit a
version literal. A `v0.2.0` tag produces `0.2.0`, commits after the tag produce
the guessed next patch version such as `0.2.1.dev3+gabc1234`, and a release
candidate tag `v0.2.0-rc.1` produces `0.2.0rc1`. A source archive without `.git`
falls back to `0.0.0`. The generated `openvideo_server/_version.py` is ignored
and is not committed.

`openvideo-server --version` prints the package version, the resolved
configuration path and whether it exists, and the managed FFmpeg version and
path. That is the minimum information to include in a bug report. The package
version is separate from the API `capability_version` that clients use for
feature negotiation.

### Development

```bash
uv venv
uv sync
uv run openvideo-server --config config.yaml
```

`server` is the default command, so `uv run openvideo-server --config
config.yaml server` is equivalent. `serve` remains as a hidden alias so
LaunchAgents installed earlier keep working. Run `uv lock` after changing
dependencies.

CI checks the lockfile, Ruff format and lint, `ty`, and unit tests. Linux runs
Python 3.12 through 3.15; `macos-15` runs the floor and newest Python. CI never
installs the `ui` extra, because pywebview needs macOS GUI libraries. The wheel
packaging test is opt-in with `OPENVIDEO_PACKAGING_TEST=1`, and the integration
suite runs only through its manual `workflow_dispatch` workflow.

On startup, the server initializes its SQLite schema at
`~/Library/Application Support/OpenVideo/database/openvideo.db`. Configuration
fields may be omitted to use the documented defaults; configured source paths
must be absolute.

Source browsing, media metadata, thumbnails, streaming, HLS, subtitles, and
playback-history routes require a bearer token. Pairing is mandatory: request a
short-lived six-digit PIN from the server host itself via
`POST /api/v1/auth/pin`, then exchange it once at the public
`POST /api/v1/auth/pair` endpoint for a device bearer token. Rejected guesses
count toward a lockout for the requesting client address only, so one client
cannot lock out the rest of the network. From the server host, `openvideo-server pair` requests the same
PIN and prints it, so the admin window is not required. Only the token's
SHA-256 digest is persisted. Clients send the token as
`Authorization: Bearer <token>`; missing or invalid tokens receive
`401 Unauthorized`. Paired devices can be listed and
revoked via `GET /api/v1/auth/devices` and
`DELETE /api/v1/auth/devices/{device_id}`. Successful device lookups are cached
briefly in memory, and revocation clears the affected entries immediately.
Pairing cannot be disabled: `network.require_pairing` must remain `true`, and
`false` is rejected at startup. `/api/v1/server/info` remains public and reports
pairing availability.

When `network.local_discovery` is enabled and the `zeroconf` dependency is
available, the server advertises `_openvideo._tcp.local` via Bonjour with
`server_id`, `version`, and `requires_auth` TXT records.

### Administration

The server process is the only writer of configuration, the database, and the
caches. Administration is a presentation client: `openvideo-server admin` opens
a small native window (pywebview) whose JavaScript bridge calls the server over
a private Unix socket at `~/Library/Application Support/OpenVideo/admin.sock`.
The socket is created with `0600` permissions and is never exposed on TCP, so
there is no admin web surface reachable from the LAN and no CSRF or DNS-rebinding
exposure. Closing the window exits the admin process; the server keeps running.

The admin window can:

- Edit and save `config.yaml` (a `.bak` copy is kept). Changes take effect after
  a restart, and the window shows a banner while disk and running settings differ.
- Add source folders with a native folder picker, then edit the generated id,
  name, path, or enabled flag before saving.
- List paired devices and revoke them, which also deletes that device's playback
  history.
- Generate a pairing PIN for a new client.
- Clear derived caches, optimize the SQLite database (vacuuming away playback
  history left by devices that are no longer paired), reset it after typing
  `RESET`, and restart the LaunchAgent.

Install the optional window dependencies with the `ui` extra. The extra is
macOS-only; do not install it in Linux CI or on a headless server. It belongs to
the `--from` requirement; the install request stays a bare package name,
because `uv` rejects `--from . "openvideo-server[ui]"` as a conflict.

```bash
cd /path/to/openvideo-server
uv tool install --from ".[ui]" openvideo-server
```

Reinstalling later drops the window dependencies unless the extra is repeated:

```bash
uv tool install --reinstall --from "/path/to/openvideo-server[ui]" openvideo-server
```

Without the extra, `admin` explains how to install it. The window needs a
logged-in macOS GUI session; use the HTTP API for headless setups.

### Remote access and TLS

OpenVideo Server serves plain HTTP and does not terminate TLS itself. For
remote access, terminate TLS at a reverse proxy (Caddy, nginx, or a similar
tool) or connect over a private VPN overlay such as Tailscale. When a reverse
proxy forwards requests, add its address or CIDR range to
`network.trusted_proxies` so the server reads the first `X-Forwarded-For` (or
`X-Real-IP`) entry for loopback detection; without this setting, `/api/v1/auth/pin`
trusts the direct TCP peer. Set `network.remote_access_enabled` to `false` to
reject every non-loopback request. Pairing remains mandatory, so bearer-token
checks cannot be disabled for remote clients.

If you expose the server through a proxy or VPN, list the client-facing base
URLs in `network.advertised_urls`. Paired clients fetch them from
`GET /api/v1/server/endpoints` and try each in order. The server does not verify
reachability: hairpin NAT often makes a self-check fail even when the address
works for clients. `https` is recommended but not required; the scheme is
whatever the URL actually uses.

On the server host, the localhost-only `/pair` page requests a PIN and displays
it for entry on the client. The same exchange is available directly through
`POST /api/v1/auth/pin`.

---

## 4. Database Schema (SQLite)

```sql
-- Devices paired to access this server
CREATE TABLE paired_devices (
    id TEXT PRIMARY KEY,            -- UUID
    device_name TEXT NOT NULL,
    client_token TEXT NOT NULL UNIQUE, -- SHA-256 digest of the bearer token
    paired_at INTEGER NOT NULL,     -- Unix timestamp
    last_seen_at INTEGER NOT NULL
);

-- Authoritative playback progress and watched status
CREATE TABLE playback_history (
    id TEXT PRIMARY KEY,            -- UUID
    media_id TEXT NOT NULL,         -- SHA-256 hash of (source_id + relative_path)
    device_id TEXT,
    position_seconds REAL DEFAULT 0.0,
    duration_seconds REAL NOT NULL,
    completed INTEGER DEFAULT 0,    -- 1 if watched >= 90%
    updated_at INTEGER NOT NULL,
    FOREIGN KEY(device_id) REFERENCES paired_devices(id)
);

CREATE INDEX idx_playback_media ON playback_history(media_id);
CREATE INDEX idx_playback_device ON playback_history(device_id);
```

---

## 5. API Specification (v1 REST)

All path parameters refer to opaque IDs to prevent path leakage.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/server/info` | Server name/version, pairing requirement and availability, supported capabilities (public identity probe) |
| `GET` | `/api/v1/server/endpoints` | Advertised external, Bonjour, and LAN base URLs (requires bearer token) |
| `POST` | `/api/v1/auth/pin` | Issue a short-lived pairing PIN (loopback requests only) |
| `POST` | `/api/v1/auth/pair` | Exchange a valid PIN for a device bearer token |
| `GET` | `/api/v1/auth/devices` | List paired devices (requires bearer token) |
| `DELETE` | `/api/v1/auth/devices/{device_id}` | Revoke a paired device (requires bearer token) |
| `GET` | `/api/v1/sources` | List all enabled source directories (`id`, `name`) |
| `GET` | `/api/v1/sources/{source_id}/browse` | Browse root of a source folder |
| `GET` | `/api/v1/browse?path={path}` | Browse a logical client path (`/` lists configured sources) |
| `GET` | `/api/v1/browse/{directory_id}` | Paginated directory contents (subfolders, video, audio) |
| `GET` | `/api/v1/media/{media_id}` | Detailed metadata (aspect ratio, duration, audio/sub tracks) |
| `GET` | `/api/v1/thumbnails/{media_id}.jpg` | Stream cached video, image, or audio artwork preview |
| `GET` | `/api/v1/thumbnails/{media_id}?size={px}` | Legacy thumbnail alias for older clients |
| `GET` | `/api/v1/media/{media_id}/stream` | Direct-play media with HTTP byte ranges |
| `POST` | `/api/v1/playback/session` | Select Direct Play when client capabilities match the media; otherwise create an HLS session |
| `GET` | `/api/v1/playback/{session_id}/master.m3u8` | HLS master playlist for the selected transcode rendition |
| `GET` | `/api/v1/playback/{session_id}/{segment_name}` | HLS transport-stream segment |
| `DELETE` | `/api/v1/playback/{session_id}` | Stop a playback session and remove its transcode files |
| `GET` | `/api/v1/subtitles/{media_id}/{track_id}.vtt` | Extract and return a cached WebVTT subtitle track (track ID is the ffprobe stream index) |
| `PUT` | `/api/v1/history/{media_id}` | Update playback position and completed status |
| `GET` | `/api/v1/history` | List recently played media and resume timestamps |
| `DELETE` | `/api/v1/history/{media_id}` | Delete one media's playback history for the current device |
| `DELETE` | `/api/v1/history` | Clear playback history for the current device |
| `GET` | `/api/v1/media/{media_id}/download` | Download the original media file |
| `GET` | `/api/v1/download/{media_id}` | Legacy download alias |
| `POST` | `/api/v1/downloads` | Queue a background conversion for offline playback; returns `202` for a new job, `200` for a reused active job, or `429` when limits are reached |
| `GET` | `/api/v1/downloads` | List the current device's conversion jobs |
| `GET` | `/api/v1/downloads/{job_id}` | Poll one conversion job (`410` once expired) |
| `GET` | `/api/v1/downloads/{job_id}/file` | Download a ready artifact with HTTP byte ranges (`409` while not ready) |
| `POST` | `/api/v1/downloads/{job_id}/acknowledge` | Record a completed download so the artifact can be removed after the grace period |
| `DELETE` | `/api/v1/downloads/{job_id}` | Cancel a job and remove its artifact |

Media, browsing, thumbnail, streaming, subtitle, playback, download, and history
routes require `Authorization: Bearer <token>`. Pairing is mandatory, so
`require_pairing: false` is rejected at startup rather than allowing anonymous
access. Device-management routes always
require a bearer token.

### Server endpoints and identity probing

`GET /api/v1/server/endpoints` returns the addresses a paired client may try.
It always requires `Authorization: Bearer <token>` and never verifies that an
address is reachable:

```json
{
  "server_id": "8f1c0e6a-...",
  "endpoints": [
    {"url": "https://media.example.com:8443", "kind": "external", "label": "media.example.com"},
    {"url": "http://mac-mini.local:8888", "kind": "bonjour", "label": "Bonjour"},
    {"url": "http://192.168.1.20:8888", "kind": "lan", "label": "Home LAN"}
  ]
}
```

`kind` is `external` (from `network.advertised_urls`, in configuration order),
`bonjour` (the advertised mDNS name), or `lan` (the first non-loopback IPv4
address). Bonjour and LAN entries are omitted when the listener is bound to a
loopback address; LAN is also omitted when no non-loopback IPv4 address exists,
and Bonjour is omitted when `local_discovery` is false. Clients should try the
listed URLs in order and fall back to Bonjour discovery.

Before sending a bearer token, a client confirms the candidate belongs to the
saved server with the public `GET /api/v1/server/info`, which returns
`server_id` without authentication. `server_id` is derived from the configured
server name and the Mac's hostname, so renaming the server or the host changes
it and invalidates saved pairings. Endpoint lists are deliberately not published
in Bonjour TXT records, which are length-limited and unauthenticated; discovery
is only a local hint.

Backward compatibility: `network.advertised_urls` defaults to an empty list, so
older configuration files load unchanged, and clients that do not call the
endpoints route keep using Bonjour or a saved URL. A server without the route
answers `404`; clients should treat that as "no advertised endpoints" rather
than an error. The route adds a `server_endpoints` capability to
`/api/v1/server/info` without changing `capability_version`.

Playback session requests may include `client_capabilities` with `video_codecs`,
`audio_codecs`, and `containers` arrays. Direct Play is selected only when the
container and every audio/video codec are supported. If capabilities are omitted
or incompatible, video media falls back to HLS. Audio-only media that cannot be
played directly falls back to audio-only HLS with AAC, so clients always receive
a playable session for supported audio files. FLAC and Opus are server-transcoded
unless the client declares native support. Audio-only HLS sessions report
`video_encoder` as `none` because no video encoder is selected.

HLS sessions use an EVENT media playlist that is served as soon as FFmpeg writes
its first segment, so playback starts while the rest of the file is still being
transcoded. A playlist request waits at most 15 seconds for that first segment
and returns `503` with `Retry-After` if the encoder has not produced one yet.

`/api/v1/server/info` reports `capability_version: 4`, an `audio_capabilities`
object with the server's native `containers` and `codecs`, and the
`audio_playback`, `audio_direct_play`, `audio_artwork`, and `download_jobs`
capabilities, plus `server_endpoints` for the authenticated URL list. Audio thumbnails use embedded cover art when present and otherwise
return a generated neutral placeholder image. M4A audio is served with
`Content-Type: audio/mp4` for AVPlayer compatibility.

`POST /api/v1/downloads` accepts a `media_id`, an optional `quality`
(`low`, `medium`, or `high`), and the client's `client_capabilities`. The server
probes the source and prefers a remux into the requested container; a re-encode
is used only when the client cannot play the source tracks. Converted video is
always H.264/AAC in MP4, and audio-only sources produce M4A. Conversion runs in
its own pool so it never starves live playback. Jobs are per-device and are
deduplicated on device, media, source fingerprint, and resolved profile while an
active job exists. A job becomes `ready` and stays downloadable for
`download.ttl_hours` from the time it became ready. Acknowledging shortens that
deadline to `download.ack_grace_seconds` from the acknowledge, and the background
sweeper removes the artifact when either deadline arrives, skipping files that
are still streaming. Acknowledging and deleting return no content. Clients
should poll `GET /api/v1/downloads/{job_id}` and download the artifact with
`GET /api/v1/downloads/{job_id}/file` using byte ranges.

---

## 6. Configuration Reference

`config.yaml` is parsed by `pydantic` and validated strictly: unknown keys and
out-of-range values are rejected at startup, so a typo fails loudly instead of
being silently ignored. `openvideo-server setup` writes a default file to
`~/Library/Application Support/OpenVideo/config/config.yaml`; `OPENVIDEO_HOME`
relocates the Application Support root, and `--config <path>` on any command
points at a different file.

Settings are read once at startup. After editing the file by hand or saving from
the admin window, restart the server (`openvideo-server agent restart` for the
LaunchAgent) to apply them. The admin window writes a `.bak` copy of the previous
file and shows a banner while the file on disk differs from the running
configuration.

### `server`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `name` | string | `OpenVideo Server` | Name shown to clients. It is also the Bonjour service name (whitespace becomes hyphens) and an input to the stable `server_id`. |
| `port` | integer, 1–65535 | `8080` | TCP port for the REST API, HLS playlists, and segments. |
| `bind_address` | string | `0.0.0.0` | Interface passed to uvicorn. `0.0.0.0` listens on every interface; `127.0.0.1` restricts the listener to this Mac. Reachability is still governed by `network.*`. |

### `network`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `local_discovery` | boolean | `true` | Advertise `_openvideo._tcp.local` over Bonjour with `server_id`, `version`, and `requires_auth` TXT records so clients can find the server. |
| `remote_access_enabled` | boolean | `true` | When `false`, every request whose peer is not loopback is answered with `403`, including the browser pairing page. Use it for a single-Mac setup. |
| `require_pairing` | boolean | `true` | Require `Authorization: Bearer <token>` on browsing, media, thumbnails, streaming, subtitles, playback, download, and history routes. Pairing is mandatory; `false` is rejected at startup. Device-management routes always require a token. |
| `trusted_proxies` | list of IPs/CIDRs | `[]` | Reverse proxies allowed to supply the client address through `X-Forwarded-For`/`X-Real-IP`. Only these peers have their headers trusted, and loopback-only actions (PIN issuance) use the forwarded address. Catch-all ranges such as `0.0.0.0/0` and `::/0` are rejected. |
| `advertised_urls` | list of absolute URLs | `[]` | Client-facing base URLs for a reverse proxy, Tailscale, or DDNS, returned to paired clients by `GET /api/v1/server/endpoints`. Each must be `http`/`https` with a host and no credentials, query, or fragment; a path prefix is allowed and a trailing slash is stripped. Exact duplicates after normalization are rejected. The server never checks reachability. |

### `playback`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `max_simultaneous_transcodes` | integer, ≥ 1 | `2` | Number of concurrent HLS sessions. Further session requests return `429` with `Retry-After: 5`. |
| `hardware_acceleration` | boolean | `true` | Use VideoToolbox encoders when the Mac and ffmpeg build support them; otherwise fall back to `libx264`/`libx265`. |
| `preferred_video_codec` | string | `h264` | Transcode target. `hevc`/`h265` select HEVC; any other value falls back to H.264. |
| `preferred_audio_codec` | string | `aac` | Transcode target. `aac` and `mp3` are honored; any other value falls back to AAC. |
| `session_idle_timeout_seconds` | integer, ≥ 30 | `300` | Idle HLS sessions are stopped and their scratch directory removed after this many seconds. |
| `hls_segment_seconds` | integer, 1–30 | `4` | HLS segment duration. Shorter segments seek sooner but produce more requests. |
| `disk_buffer_percent` | integer, 0–50 | `10` | Minimum free space, as a percentage of the transcode volume's total size, required before an HLS session starts. |
| `transcode_cache_quota_gb` | integer, ≥ 0 | `20` | Total scratch-space quota for HLS sessions. When exceeded, the least recently accessed sessions are stopped. `0` disables the quota. |

### `download`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `ttl_hours` | integer, ≥ 1 | `24` | Hours a ready conversion artifact is retained from the time it became ready. |
| `ack_grace_seconds` | integer, ≥ 0 | `900` | Seconds a downloaded artifact is kept after the client acknowledges it, so retries and interrupted downloads still succeed. |
| `conversion_sessions` | integer, ≥ 1 | `2` | Concurrent background conversion processes, independent of `playback.max_simultaneous_transcodes`. |
| `disk_buffer_percent` | integer, 0–50 | `10` | Minimum free space, as a percentage of the cache volume's total size, required before a conversion starts. |
| `max_active_jobs_per_device` | integer, ≥ 1 | `2` | Active queued plus converting jobs a single device may own; further requests return `429`. |
| `queue_depth` | integer, ≥ 0 | `4` | Waiting conversions allowed beyond the running sessions; when full, new requests return `429` with `Retry-After`. |

### `sources`

A list of folders the server may stream from. The list is empty by default, and
each entry requires `id`, `name`, and `path`:

| Key | Type | Default | Purpose |
|---|---|---|---|
| `id` | string | required | Unique opaque prefix used in client paths and media IDs. Changing it invalidates saved client links and history. |
| `name` | string | required | Display name returned by `/api/v1/sources`. |
| `path` | absolute path | required | Root of the source. `~` is expanded; relative paths are rejected. Every browse and stream request is contained under this root. |
| `enabled` | boolean | `true` | Disabled sources are not listed or browsable. |
| `read_only` | boolean | `true` | Reported to clients as read-only. The server never writes inside a source. |

Duplicate `id` values are rejected.

### `cache`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `thumbnail_max_dimension` | integer, ≥ 1 | `480` | Longest edge of generated thumbnails, in pixels. |
| `cache_retention_days` | integer, ≥ 0 | `30` | Cache files older than this are removed when the server starts. `0` disables automatic purging. |

### `binaries`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `ffmpeg` | string or null | `null` | Absolute path to an `ffmpeg` binary. |
| `ffprobe` | string or null | `null` | Absolute path to an `ffprobe` binary. |

Each binary is resolved in this order: the `binaries.*` override, the managed
copy in `~/Library/Application Support/OpenVideo/bin/`, then `PATH`. Use
`openvideo-server ffmpeg status`, `openvideo-server ffmpeg install --force`, or
`openvideo-server ffmpeg update` to inspect or refresh the managed copies.

---

## 7. License

OpenVideo Server is licensed under the Apache License, Version 2.0. The full
terms are in [LICENSE](LICENSE), and copyright and attribution information is in
[NOTICE](NOTICE). Modified versions must be marked as modified. FFmpeg is not
distributed with this project; setup downloads a separate build that remains
under its own license.
