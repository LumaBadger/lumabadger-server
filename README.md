# OpenVideo Server (`openvideo-server`)

An open-source, lightweight personal media streaming server designed as a modern alternative to Air Video HD. Tailored specifically for macOS (Apple Silicon first), OpenVideo Server indexes local media directories on demand, orchestrates FFmpeg/VideoToolbox transcoding, serves adaptive HLS and Direct Play streams, extracts thumbnails, and maintains playback state for client apps.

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
|  |   (Auth, CORS,     |-->| Browser            |-->| Orchestrator     |  |
|  |    OpenAPI Docs)   |   | (Sources Sandboxed)|   | (Direct vs HLS)  |  |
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
2. **Virtual File Browser:** Traverses configured source directories on demand, validating and sandboxing paths against path-traversal attacks (`..`).
3. **Media Inspector (`ffprobe`):** Probes duration, container, video/audio codecs, display dimensions, orientation/rotation tags, and subtitle tracks. Results are cached by file size + modification time.
4. **Transcoding Pipeline (`ffmpeg`):**
   - Direct Play: Serves native MP4/M4V/MOV video and M4A/MP3/WAV/ADTS AAC/CAF/AIFF audio directly via HTTP Byte-Range requests.
   - Remuxing: Repackages compatible video/audio streams into an MPEG-TS / fragmented MP4 container.
   - Transcoding: Converts incompatible streams to H.264 (`h264_videotoolbox`) + AAC stereo in an HLS (`.m3u8` + `.ts`) pipeline.
5. **Thumbnail Generator:** Grabs a keyframe frame (~10% into the media) asynchronously, scales it (max 480px), and persists it into the filesystem cache.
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
├── cache/
│   ├── thumbnails/          # Hash-partitioned JPEG frame previews (e.g., ab/c123.jpg)
│   ├── subtitles/            # Hash-partitioned extracted WebVTT subtitle tracks
│   └── metadata/            # Temporary JSON cache of ffprobe inspections
├── transcode/
│   └── <session-uuid>/      # Isolated temp folders for HLS playlists and segments
└── logs/
    └── openvideo.log        # Rolling server diagnostic logs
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

playback:
  max_simultaneous_transcodes: 2
  hardware_acceleration: true # VideoToolbox (Apple Silicon)
  preferred_video_codec: "h264"
  preferred_audio_codec: "aac"
  session_idle_timeout_seconds: 300
  hls_segment_seconds: 4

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
```

### Local setup and startup

Create the virtual environment and install the project:

```bash
uv venv
uv sync
```

Save the server settings shown above as `config.yaml`, then start the server:

```bash
uv run openvideo-server --config config.yaml
```

On startup, the server initializes its SQLite schema at
`~/Library/Application Support/OpenVideo/database/openvideo.db`. Configuration
fields may be omitted to use the documented defaults; configured source paths
must be absolute.

Source browsing, media metadata, thumbnails, streaming, HLS, subtitles, and
playback-history routes are protected when `network.require_pairing` is enabled.
Request a short-lived six-digit PIN from the server host itself via
`POST /api/v1/auth/pin` (the PIN is also written to the server log), then
exchange it once at the public `POST /api/v1/auth/pair` endpoint for a device
bearer token. Only the token's SHA-256 digest is persisted. Clients send the
token as `Authorization: Bearer <token>`; missing or invalid tokens receive
`401 Unauthorized`. Paired devices can be listed and
revoked via `GET /api/v1/auth/devices` and
`DELETE /api/v1/auth/devices/{device_id}`. Setting `require_pairing` to `false`
disables token checks on media and browsing routes for trusted networks.
`/api/v1/server/info` remains public and reports pairing availability.

When `network.local_discovery` is enabled and the `zeroconf` dependency is
available, the server advertises `_openvideo._tcp.local` via Bonjour with
`server_id`, `version`, and `requires_auth` TXT records.

### Remote access and TLS

OpenVideo Server serves plain HTTP and does not terminate TLS itself. For
remote access, terminate TLS at a reverse proxy (Caddy, nginx, or a similar
tool) or connect over a private VPN overlay such as Tailscale. When a reverse
proxy forwards requests, add its address or CIDR range to
`network.trusted_proxies` so the server reads the first `X-Forwarded-For` (or
`X-Real-IP`) entry for loopback detection; without this setting, `/api/v1/auth/pin`
trusts the direct TCP peer. Set `network.remote_access_enabled` to `false` to
reject every non-loopback request, and use `network.require_pairing` to keep
bearer-token checks enabled for remote clients.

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
| `GET` | `/api/v1/server/info` | Server name/version, pairing requirement and availability, supported capabilities |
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
| `GET` | `/api/v1/playback/{session_id}/master.m3u8` | HLS adaptive master playlist for transcoded streams |
| `GET` | `/api/v1/playback/{session_id}/{segment_name}` | HLS transport-stream segment |
| `DELETE` | `/api/v1/playback/{session_id}` | Stop a playback session and remove its transcode files |
| `GET` | `/api/v1/subtitles/{media_id}/{track_id}.vtt` | Extract and return a cached WebVTT subtitle track (track ID is the ffprobe stream index) |
| `PUT` | `/api/v1/history/{media_id}` | Update playback position and completed status |
| `GET` | `/api/v1/history` | List recently played media and resume timestamps |
| `DELETE` | `/api/v1/history/{media_id}` | Delete one media's playback history for the current device |
| `DELETE` | `/api/v1/history` | Clear playback history for the current device |
| `GET` | `/api/v1/media/{media_id}/download` | Download the original media file |
| `GET` | `/api/v1/download/{media_id}` | Legacy download alias |

Media, browsing, thumbnail, streaming, subtitle, playback, and history routes
require `Authorization: Bearer <token>` when `network.require_pairing` is
enabled. Device-management routes always require a bearer token.

Playback session requests may include `client_capabilities` with `video_codecs`,
`audio_codecs`, and `containers` arrays. Direct Play is selected only when the
container and every audio/video codec are supported. If capabilities are omitted
or incompatible, video media falls back to HLS. Audio-only media that cannot be
played directly falls back to audio-only HLS with AAC, so clients always receive
a playable session for supported audio files. FLAC and Opus are server-transcoded
unless the client declares native support.

`/api/v1/server/info` reports `capability_version: 3`, an `audio_capabilities`
object with the server's native `containers` and `codecs`, and the
`audio_playback`, `audio_direct_play`, and `audio_artwork` capabilities. Audio
thumbnails use embedded cover art when present and otherwise return a generated
neutral placeholder image. M4A audio is served with `Content-Type: audio/mp4`
for AVPlayer compatibility.

---

## 6. MVP Implementation Roadmap

- [x] **Phase 1: Foundation & Config**
  - Setup Python 3.12+ project with `pyproject.toml` and `uv`.
  - Implement YAML configuration loader and SQLite schema initialization.
  - Implement CLI entry point: `openvideo-server --config <path>`.
- [x] **Phase 2: Virtual File Browser & Media Probing**
  - Implement sandboxed directory navigation (returning directory entries with opaque IDs).
  - Integrate `ffprobe` to inspect media properties, aspect ratios, and orientations.
  - On-demand thumbnail extraction pipeline with filesystem caching.
- [x] **Phase 3: Streaming Engine**
  - HTTP Range Request streaming for native media (Direct Play).
  - FFmpeg VideoToolbox pipeline for on-demand HLS segmented streaming.
  - Subtitle conversion to WebVTT.
- [x] **Phase 4: Playback Session & State Tracking**
  - Progress tracking endpoints (`PUT /api/v1/history/{media_id}`).
  - Dynamic decision endpoint for `direct` vs `hls`.
- [x] **Phase 5: Networking, Discovery & Device Pairing**
  - Bonjour (`zeroconf`) local service advertisement (`_openvideo._tcp.local`) with metadata TXT records (`server_id`, `version`, `requires_auth`).
  - Ephemeral 6-digit PIN pairing flow:
    - CLI/log emission and loopback endpoint (`POST /api/v1/auth/pin`) for generating short-lived PINs.
    - Public pairing endpoint (`POST /api/v1/auth/pair`) returning a cryptographically secure client token.
    - Device persistence table (`paired_devices`) in SQLite.
  - FastAPI authentication dependency (`get_current_device`) enforcing `Authorization: Bearer <token>` on all protected media and browsing endpoints.
  - Session revocation and device management endpoints (`GET /api/v1/auth/devices`, `DELETE /api/v1/auth/devices/{id}`).
- [ ] **Phase 6: CI & Automated Quality Gate**
  - GitHub Actions workflow (`ci.yml`) running on pull requests and main branch:
    - Linting and format checking with `ruff`.
    - Static type checking with `ty`.
    - Unit tests with `pytest` (mocked subprocesses, in-memory SQLite).
  - Dependabot configuration (`.github/dependabot.yml`) for tracking GitHub Actions and Python dependencies.
  - Automated `uv.lock` validation and sync workflow for Dependabot PRs.
- [ ] **Phase 7: Packaging, Standalone Distribution & macOS Automation**
  - PyInstaller configuration (`openvideo.spec`) with explicit hidden imports for Uvicorn, FastAPI, and Pydantic.
  - Downloader script for bundling static Apple Silicon (`arm64`) `ffmpeg` and `ffprobe` binaries inside `Contents/MacOS/bin/`.
  - Process path resolver to prioritize bundled binaries over system `$PATH`.
  - Tag-triggered GitHub Actions release workflow (`release.yml`) on `macos-14` runner:
    - Builds standalone `.app` bundle.
    - Applies ad-hoc / Developer ID code signing.
    - Packages zipped artifact / DMG and publishes a GitHub Release.
  - macOS `launchd` LaunchAgent generator (`openvideo-server install-agent`) for background auto-start on login.
- [x] **Phase 8: Server Gap Remediation (Prioritized)**
  - **P0: Correctness**
    - [x] Return `resume_position_seconds`, `duration_seconds`, and subtitle track metadata from `/api/v1/playback/session`.
    - [x] Make opaque media IDs resolvable after restart so history entries and existing download, playback, and thumbnail links do not disappear.
    - [x] Harden `/api/v1/auth/pin` loopback detection for trusted reverse proxies instead of trusting the TCP peer address.
  - **P1: High-impact gaps**
    - [x] Replace raw-extension container matching in direct-play selection with an explicit AVPlayer-compatible container map.
    - [x] Honor the client `quality` request and expose HLS variants instead of a fixed 4 Mbps rendition.
    - [x] Add an audio-only transcoding fallback so incompatible audio does not return `415`.
    - [x] Support HLS start offsets and forward seeking.
    - [x] Add image classification and image thumbnail generation.
    - [x] Add idle-session cleanup and return `429` or `503` when transcode slots are exhausted.
    - [x] Add pairing rate limiting and lockout.
    - [x] Add a remux or transcode download option for offline playback of unsupported containers.
  - **P2: Completeness and hardening**
    - [x] Paginate large directory listings.
    - [x] Add remuxing for compatible codecs in unsupported containers.
    - [x] Discover and convert sidecar subtitle files.
    - [x] Cache `ffprobe` results by file size and modification time.
    - [x] Define per-device history behavior and filter history by device where appropriate.
    - [x] Add TLS termination or document the supported reverse-proxy/VPN deployment path.
    - [x] Wire `remote_access_enabled`, cache retention, preferred video/audio codecs, and `read_only`.
    - [x] Add a localhost-only PIN page or remove the web-dashboard reference from client documentation.
    - [x] Return the stable Bonjour `server_id` from `/api/v1/server/info` for server and token deduplication.
    - [x] Throttle `last_seen_at` writes to roughly once per minute per device.
    - [x] Expand `/api/v1/server/info` capabilities with history, download, images, resume, and capability versioning.
- [x] **Phase 9: Audio Playback & Artwork**
  - [x] Stream and play M4A, MP3, WAV, ADTS AAC, CAF, and AIFF via Direct Play, with audio-only HLS AAC as the fallback.
  - [x] Serve embedded cover art from audio thumbnails, with a generated placeholder when no artwork is available.
  - [x] Declare native audio containers/codecs and the `audio_playback`, `audio_direct_play`, and `audio_artwork` capabilities.
  - [x] Verify direct and HLS selection across native audio formats with unit tests.
  - [x] Keep FLAC and Opus server-transcoded when the client cannot play them natively.
