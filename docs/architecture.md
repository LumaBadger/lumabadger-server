# Architecture

The server is implemented in **Python 3 (AsyncIO) + FastAPI + Uvicorn**,
interacting with the macOS filesystem, SQLite for persistent operational data,
and child processes executing `ffmpeg` and `ffprobe`.

## System overview

```text
                    +----------------------------------------+
                    |             iOS Client App             |
                    +----------------------------------------+
                                        |
                         HTTP/JSON API  |  HLS / Byte-Range Stream
                                        v
+--------------------------------------------------------------------------+
| LumaBadger Server (FastAPI / Uvicorn Runtime)                             |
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
|   ├── database/lumabadger.db |               | (Configured Sources)       |
|   ├── cache/thumbnails/     |               +----------------------------+
|   └── transcode/<session_id>|
+-----------------------------+
```

## Core components

1. **FastAPI application.** Serves REST endpoints, OpenAPI documentation, and
   asynchronous byte-range video streaming.
2. **Virtual file browser.** Traverses configured source directories on demand,
   validating and sandboxing paths against path-traversal attacks (`..`).
   Paginated listings sort lightweight directory names and build metadata plus
   opaque IDs only for the requested page.
3. **Media inspector (`ffprobe`).** Probes duration, container, video/audio
   codecs, display dimensions, orientation/rotation tags, and subtitle tracks.
   Successful results are cached in a bounded in-memory LRU keyed by file size +
   modification time; probe concurrency and runtime are capped.
4. **Transcoding pipeline (`ffmpeg`).**
    - **Direct Play:** Serves native MP4/M4V/MOV video and M4A/MP3/WAV/ADTS
      AAC/CAF/AIFF audio directly via HTTP byte-range requests.
    - **Remuxing:** Repackages compatible video/audio streams into an MPEG-TS /
      fragmented MP4 container.
    - **Transcoding:** Converts incompatible streams to H.264
      (`h264_videotoolbox`, falling back to `libx264`) + AAC stereo in an HLS
      (`.m3u8` + `.ts`) pipeline. Legacy containers such as AVI (DivX/Xvid
      MPEG-4 Part 2), WMV (WMV3), and FLV (FLV1/Sorenson Spark) always take this
      path, and the video filter crops to even dimensions so odd-sized sources
      still encode.
5. **Thumbnail generator.** Grabs a keyframe frame (~10% into the media)
   asynchronously, scales it (max 480px), and persists it into the filesystem
   cache. Extraction concurrency and runtime are capped. When the client has not
   already supplied a duration, the route asks `ffprobe` first, because seeking
   into legacy files without a duration can land on the black lead-in.
6. **Subtitle processor.** Extracts embedded SRT/SSA/ASS tracks or locates
   external sidecar files, converting text tracks into WebVTT for native iOS
   rendering.
7. **Discovery service.** Broadcasts local service advertisements via Bonjour
   (`_lumabadger._tcp.local`) using `zeroconf`.

## Runtime layout

On macOS, LumaBadger isolates runtime, cache, and operational state inside
`~/Library/Application Support/LumaBadger/`:

```text
~/Library/Application Support/LumaBadger/
├── config/
│   └── config.yaml          # Static server definitions, configured sources, port
├── database/
│   ├── media_identifiers.json # Persistent opaque IDs for browsing across restarts
│   └── lumabadger.db         # SQLite: pairing keys, playback history, resume positions
├── bin/
│   ├── ffmpeg               # Pinned, checksum-verified helper binaries
│   └── ffprobe
├── cache/
│   ├── thumbnails/          # Hash-partitioned JPEG frame previews (e.g., ab/c123.jpg)
│   ├── subtitles/           # Hash-partitioned extracted WebVTT subtitle tracks
│   └── downloads/           # Offline conversion artifacts with expiry tracking
├── transcode/
│   └── <session-uuid>/      # Isolated temp folders for HLS playlists and segments
├── logs/
│   ├── server.log           # Rotating application log (5 MiB, five backups)
│   └── server.error.log     # LaunchAgent/bootstrap stderr: startup crashes only
├── server.pid               # PID of the detached server, when running
└── admin.sock               # 0600 Unix socket for the local admin window
```

## Database schema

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

## Source code layout

```text
lumabadger-server/
├── pyproject.toml               # Dependencies, Ruff, and pytest configs
├── lumabadger_server/
│   ├── main.py                  # FastAPI app factory, lifespan, and routing
│   ├── config.py                # Pydantic Settings & YAML configuration loader
│   ├── cli.py                   # click command surface
│   ├── setup_wizard.py          # Interactive basic settings wizard used by `setup`
│   ├── diagnostics.py           # `status --doctor` report builders and source probes
│   ├── runtime.py               # Application Support paths, admin socket, LaunchAgent plist
│   ├── admin/                   # Local-only administration (service, socket server, bridge, UI)
│   ├── macos/                   # LaunchAgent plist generation and launchctl calls
│   ├── api/                     # REST routers and shared range/capability helpers
│   ├── core/                    # Browser sandbox, security, downloads, sessions
│   ├── media/                   # FFmpeg binaries, probe, scaling, thumbnails, subtitles
│   ├── storage/                 # aiosqlite connection, migrations, repository
│   └── discovery/               # Zeroconf advertisement
└── tests/
    ├── unit/                    # Mocked subprocesses, pure functions
    └── packaging/               # Opt-in wheel packaging test
```
