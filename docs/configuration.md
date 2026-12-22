# Configuration

`config.yaml` is parsed by `pydantic` and validated strictly: unknown keys and
out-of-range values are rejected at startup, so a typo fails loudly instead of
being silently ignored. `lumabadger-server setup` writes a default file to
`~/Library/Application Support/LumaBadger/config/config.yaml`; `LUMABADGER_HOME`
relocates the Application Support root, and `--config <path>` on any command
points at a different file.

`lumabadger-server setup` can write the common settings for you: at the end of
the command it offers a short wizard for the server name, bind address and
port, local network discovery, and one or more readable media folders. Press Return to finish adding folders. Use `setup --non-interactive` to skip prompts. It edits the
same `config.yaml`, so the admin window can still change everything later.

The managed `config_version` field identifies the configuration schema. The
current version is `2`; unversioned files are treated as legacy version `0`,
and version `1` files are migrated in memory. Loading does not rewrite the
file. A config with a version newer than the server supports is rejected.

Settings are read once at startup. After editing the file by hand or saving from
the admin window, restart the server (`lumabadger-server agent restart` for the
LaunchAgent) to apply them. The admin window writes a `.bak` copy of the previous
file and shows a banner while the file on disk differs from the running
configuration. When the server can restart itself (the LaunchAgent, or a
detached background server with a PID file) the window also shows a "Restart
server" button that applies the change without leaving the terminal; a server
started in the foreground has no way to come back, so the window hides the
button instead. Pressing "Refresh" reloads the window and clears the banner
once the running configuration matches the file on disk.

The admin window splits the settings in two. The main section holds the everyday
settings: server name, port, bind address, local discovery, remote access, and
sources. The "Advanced" section holds the tuning knobs behind a "Do not edit
these values unless you know what you are doing." warning: the pairing PIN
lifetime and PIN uses, the ffmpeg and ffprobe path overrides, the log level,
the network proxy and advertised URL lists, the playback limits (transcodes,
hardware acceleration, codecs, session idle timeout, HLS segment length, disk
buffer, transcode cache quota), the cache limits (thumbnail size, retention),
and the download limits (retention, ack grace, conversion sessions, disk
buffer, jobs per device, queue depth). Both sections save the whole file.

## Sample file

```yaml
config_version: 2

server:
  name: "Jesse's Mac Studio"
  port: 8080
  bind_address: "0.0.0.0"

network:
  local_discovery: true
  remote_access_enabled: true
  trusted_proxies: [] # e.g. ["127.0.0.1/32", "::1/128"]
  advertised_urls: [] # e.g. ["https://media.example.com:8443"]

pairing:
  pin_ttl_seconds: 300
  pin_max_uses: 1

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
  - id: "src-home-videos"
    name: "Family & iPhone Clips"
    path: "/Users/jesse/Movies/Family"
    enabled: true

cache:
  thumbnail_max_dimension: 480
  cache_retention_days: 30

binaries:
  ffmpeg: null               # Optional absolute override
  ffprobe: null

logging:
  level: "INFO"              # DEBUG, INFO, WARNING, ERROR, or CRITICAL
```

## `server`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `name` | string | `LumaBadger Server` | Name shown to clients. Anything after the first dot is ignored, and whitespace becomes hyphens in the Bonjour instance name. It is also an input to the stable `server_id`. |
| `port` | integer, 1-65535 | `8080` | TCP port for the REST API, HLS playlists, and segments. |
| `bind_address` | string | `0.0.0.0` | Interface passed to uvicorn. `0.0.0.0` listens on every interface; `127.0.0.1` restricts the listener to this Mac. Reachability is still governed by `network.*`. |

## `network`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `local_discovery` | boolean | `true` | Advertise `_lumabadger._tcp.local` over Bonjour with `server_id`, `version`, and `requires_auth` TXT records so clients can find the server. |
| `remote_access_enabled` | boolean | `true` | When `false`, direct requests from other devices receive `403`. This does not change which network interfaces the server listens on; `bind_address` controls that. |
| `trusted_proxies` | list of IPs/CIDRs | `[]` | Reverse proxies allowed to supply the client address through `X-Forwarded-For`/`X-Real-IP`. Only these peers have their headers trusted, and loopback-only actions (PIN issuance) use the forwarded address. Catch-all ranges such as `0.0.0.0/0` and `::/0` are rejected. |
| `advertised_urls` | list of absolute URLs | `[]` | Client-facing base URLs for a reverse proxy, Tailscale, or DDNS, returned to paired clients by `GET /api/v1/server/endpoints`. Each must be `http`/`https` with a host and no credentials, query, or fragment; a path prefix is allowed and a trailing slash is stripped. Exact duplicates after normalization are rejected. The server never checks reachability. Use it to advertise a virtual or VPN interface address that automatic LAN discovery intentionally skips. |

## `pairing`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `pin_ttl_seconds` | integer, 30-2592000 | `300` | Seconds an issued pairing PIN stays valid. After this the PIN is rejected as expired. Raise it only for a short, intentional pairing window such as an App Store review demo. |
| `pin_max_uses` | integer, 1-100 | `1` | How many devices one issued PIN can pair. The PIN is consumed after its last use; issuing a new PIN always replaces the current one. |

## `playback`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `max_simultaneous_transcodes` | integer, >= 1 | `2` | Number of concurrent HLS sessions. Further session requests return `429` with `Retry-After: 5`. |
| `hardware_acceleration` | boolean | `true` | Use VideoToolbox encoders when the Mac and ffmpeg build support them; otherwise fall back to `libx264`/`libx265`. |
| `preferred_video_codec` | string | `h264` | Transcode target. `hevc`/`h265` select HEVC; any other value falls back to H.264. |
| `preferred_audio_codec` | string | `aac` | Transcode target. `aac` and `mp3` are honored; any other value falls back to AAC. |
| `session_idle_timeout_seconds` | integer, >= 30 | `300` | Idle HLS sessions are stopped and their scratch directory removed after this many seconds. |
| `hls_segment_seconds` | integer, 1-30 | `4` | HLS segment duration. Shorter segments seek sooner but produce more requests. |
| `disk_buffer_percent` | integer, 0-50 | `10` | Minimum free space, as a percentage of the transcode volume's total size, required before an HLS session starts. |
| `transcode_cache_quota_gb` | integer, >= 0 | `20` | Total scratch-space quota for HLS sessions. When exceeded, the least recently accessed sessions are stopped. `0` disables the quota. |

## `download`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `ttl_hours` | integer, >= 1 | `24` | Hours a ready conversion artifact is retained from the time it became ready. |
| `ack_grace_seconds` | integer, >= 0 | `900` | Seconds a downloaded artifact is kept after the client acknowledges it, so retries and interrupted downloads still succeed. |
| `conversion_sessions` | integer, >= 1 | `2` | Concurrent background conversion processes, independent of `playback.max_simultaneous_transcodes`. |
| `disk_buffer_percent` | integer, 0-50 | `10` | Minimum free space, as a percentage of the cache volume's total size, required before a conversion starts. |
| `max_active_jobs_per_device` | integer, >= 1 | `2` | Active queued plus converting jobs a single device may own; further requests return `429`. |
| `queue_depth` | integer, >= 0 | `4` | Waiting conversions allowed beyond the running sessions; when full, new requests return `429` with `Retry-After`. |

## `sources`

When saving settings, the admin window checks whether the server can read
each source and lists any missing folders, inaccessible folders or paths
that point to files. These warnings do not prevent saving. Reconnect an
external drive or grant the required access, then save again to recheck.

A list of folders the server may stream from. The list is empty by default, and
each entry requires `id`, `name`, and `path`:

| Key | Type | Default | Purpose |
|---|---|---|---|
| `id` | string | required | Unique opaque prefix used in client paths and media IDs. Changing it invalidates saved client links and history. |
| `name` | string | required | Display name returned by `/api/v1/sources`. |
| `path` | absolute path | required | Root of the source. `~` is expanded; relative paths are rejected. Every browse and stream request is contained under this root. |
| `enabled` | boolean | `true` | Disabled sources are not listed or browsable. |

Duplicate `id` values are rejected.
Sources are always read-only: the server does not expose operations that write
inside a configured source. The `/api/v1/sources` response reports
`read_only: true`.

## `cache`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `thumbnail_max_dimension` | integer, >= 1 | `480` | Longest edge of generated thumbnails, in pixels. |
| `cache_retention_days` | integer, >= 0 | `30` | Cache files older than this are removed when the server starts. `0` disables automatic purging. |

## `binaries`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `ffmpeg` | string or null | `null` | Absolute path to an `ffmpeg` binary. |
| `ffprobe` | string or null | `null` | Absolute path to an `ffprobe` binary. |

Each binary is resolved in this order: the `binaries.*` override, the managed
copy in `~/Library/Application Support/LumaBadger/bin/`, then `PATH`. Use
`lumabadger-server ffmpeg status`, `lumabadger-server ffmpeg install --force`, or
`lumabadger-server ffmpeg update` to inspect or refresh the managed copies.
The server also refreshes the managed copies on startup when the installed
build predates the pinned one. An override is never replaced by that refresh.

Managed builds are published for macOS on Apple Silicon only. On any other
platform (Intel macOS, Linux, or Windows) there is no managed build to
download: install `ffmpeg` and `ffprobe` on `PATH`, or set `binaries.ffmpeg`
and `binaries.ffprobe` to your own copies. `lumabadger-server ffmpeg status`
reports the platform note when no managed build applies.

The managed downloads are pinned to one build per architecture. When that
archive is no longer hosted, `ffmpeg install` fails and prints the URL it
tried, whether an `ffmpeg` was found on `PATH`, and a reminder to set
`binaries.ffmpeg` to your own copy. That override is the escape hatch: point
it at any `ffmpeg`/`ffprobe` build and the server uses it instead of the
managed download.

## `logging`

| Key | Type | Default | Purpose |
|---|---|---|---|
| `level` | string | `INFO` | Log level for the application and Uvicorn loggers. Accepts `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` (case-insensitive). Use `DEBUG` for probe results, ffmpeg command lines, cache hits, and per-request routing detail. |

Server logs are written to `~/Library/Application Support/LumaBadger/logs/server.log`.
The file rotates at 5 MiB and keeps five backups. A foreground run on a terminal
also prints the same records. The `--log-level` command-line option overrides
this value for the current invocation, and the `LUMABADGER_LOG_LEVEL` environment
variable is used when neither is set. The level applies to the
`lumabadger_server` logger and Uvicorn's error and access loggers, so startup,
shutdown, and request logs share one destination.
