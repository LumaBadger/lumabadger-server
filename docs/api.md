# API (v1 REST)

Contract 11.5.1 updates branding and source paths. The HTTP API and capability version 6 are unchanged. Discover servers via `_lumabadger._tcp` and pair again.

All path parameters refer to opaque IDs to prevent path leakage.

Media, browsing, thumbnail, streaming, subtitle, playback, download, and history
routes require `Authorization: Bearer <token>`. Pairing is mandatory, so
there is no configuration switch for anonymous access. Device-management
routes always require a bearer token. See
[Access & Security](access.md) for the pairing flow.

The canonical machine-readable contract is
[`contracts/openapi.yaml`](https://github.com/LumaBadger/lumabadger-server/blob/master/contracts/openapi.yaml);
contract history is in
[`contracts/CHANGELOG.md`](https://github.com/LumaBadger/lumabadger-server/blob/master/contracts/CHANGELOG.md).
This page is the human-readable companion. If they disagree, the OpenAPI
document wins.

## Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/v1/server/info` | Server name/version, pairing requirement and availability, supported capabilities (public identity probe) |
| `GET` | `/api/v1/server/endpoints` | Advertised external, Bonjour, and LAN base URLs (requires bearer token) |
| `POST` | `/api/v1/auth/pin` | Issue a short-lived pairing PIN and server identity (loopback requests only) |
| `POST` | `/api/v1/auth/pair` | Exchange a valid PIN for a device bearer token and server identity |
| `GET` | `/api/v1/auth/devices` | List paired devices (requires bearer token) |
| `DELETE` | `/api/v1/auth/devices/{device_id}` | Revoke a paired device (requires bearer token) |
| `GET` | `/api/v1/sources` | List enabled source directories (`id`, `name`, `read_only`, always `true`) |
| `GET` | `/api/v1/sources/{source_id}/browse` | Browse root of a source folder |
| `GET` | `/api/v1/browse?path={path}` | Browse a logical client path (`/` lists configured sources) |
| `GET` | `/api/v1/browse/{directory_id}` | Paginated directory contents (`folder`, `video`, `audio`, `image`, and `other` entries) |
| `GET` | `/api/v1/media/{media_id}` | Detailed metadata (aspect ratio, duration, audio/sub tracks) |
| `GET` | `/api/v1/thumbnails/{media_id}.jpg` | Stream cached video, image, or audio artwork preview |
| `GET` | `/api/v1/thumbnails/{media_id}?size={px}` | Legacy thumbnail alias for older clients |
| `GET` | `/api/v1/media/{media_id}/stream` | Direct-play media with HTTP byte ranges |
| `POST` | `/api/v1/playback/session` | Select Direct Play when client capabilities match the media; otherwise create an HLS session |
| `GET` | `/api/v1/playback/{session_id}/master.m3u8` | HLS master playlist for the selected transcode rendition |
| `GET` | `/api/v1/playback/{session_id}/stream.m3u8` | HLS media playlist, available after the first segment is written |
| `GET` | `/api/v1/playback/{session_id}/{segment_name}` | HLS transport-stream segment |
| `GET` | `/api/v1/playback/{session_id}` | Playback status and progress; polling refreshes the session idle timeout |
| `DELETE` | `/api/v1/playback/{session_id}` | Stop a playback session and remove its transcode files |
| `GET` | `/api/v1/subtitles/{media_id}/{track_id}.vtt` | Extract and return a cached WebVTT subtitle track (track ID is the ffprobe stream index) |
| `GET` | `/api/v1/subtitles/{media_id}/sidecar/{track_index}.vtt` | Extract and return a cached WebVTT sidecar subtitle track |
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

All three browse endpoints accept `limit` (default `200`, maximum `1000`) and
`offset` (default `0`). A request with a larger `limit` is clamped to the
maximum, and the response reports the effective `limit` and `offset` alongside
`total` and `has_more`.

`GET /api/v1/history` pages the calling device’s rows using zero-based
`offset` and `limit` (default 200, range 1–1000). Follow `has_more` and advance
by the number of returned items. The server counts all matching rows in
`total` and checks file availability only for the selected page. If a media file
is currently unavailable, its row is still returned with `available: false`,
`name: null`, and `kind: "other"`; `total` and `offset` include those rows.

`PUT /api/v1/history/{media_id}` rejects a request with `422` when
`position_seconds` is greater than `duration_seconds`, or when either value is
not finite. OpenAPI cannot express those cross-field and finiteness rules.

The interactive OpenAPI documentation is served by the running server at `/docs`
and `/redoc`.

## macOS privacy denials

A server started by launchd runs without a user session, so macOS never shows a
consent prompt for `~/Desktop`, `~/Documents`, `~/Downloads`, or the Photos
library. Reads there fail with `EPERM` until the server binary is granted Full
Disk Access. The browse, media, and playback routes answer those reads with
`403` and a message that names the server binary to authorize, instead of a
generic failure or a missing-file error. The media path itself is never
included in the message.

## Server endpoints and identity probing

`GET /api/v1/server/endpoints` returns the addresses a paired client may try. It
always requires `Authorization: Bearer <token>` and never verifies that an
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
`bonjour` (the advertised mDNS name), or `lan` (each physical interface's
non-loopback IPv4 address). Every physical interface is listed -- for example,
Ethernet and Wi-Fi on a Mac mini both appear as separate `lan` entries. Virtual
adapters (VMware Fusion `vmnet*`, VPN `utun*`, Docker/bridge devices, and
similar) are never advertised, because clients cannot route to them; add such
an address to `network.advertised_urls` instead if it is genuinely reachable.
Bonjour and LAN entries are omitted when the listener is bound to a loopback
address; LAN is also omitted when no physical IPv4 address exists, and Bonjour
is omitted when `local_discovery` is false. Clients should try the listed URLs
in order and fall back to Bonjour discovery.

Before sending a bearer token, a client confirms the candidate belongs to the
saved server with the public `GET /api/v1/server/info`, which returns
`server_id` without authentication. `server_id` is derived from the configured
server name and the Mac's hostname, so renaming the server or the host changes
it and invalidates saved pairings. Endpoint lists are deliberately not published
in Bonjour TXT records, which are length-limited and unauthenticated; discovery
is only a local hint.
The responses from `POST /api/v1/auth/pin` and `POST /api/v1/auth/pair` include
the same `server_id`, allowing clients to associate the PIN and issued token
with the intended server.

!!! note "Backward compatibility"
    `network.advertised_urls` defaults to an empty list, so older configuration
    files load unchanged, and clients that do not call the endpoints route keep
    using Bonjour or a saved URL. A server without the route answers `404`;
    clients should treat that as "no advertised endpoints" rather than an error.
    The route adds a `server_endpoints` capability to `/api/v1/server/info`
    without changing `capability_version`.

## Playback sessions

Playback session requests may include `client_capabilities` with `video_codecs`,
`audio_codecs`, and `containers` arrays. Capability values are normalized before
matching: surrounding whitespace is stripped, values are casefolded, leading
dots are removed, and duplicates are collapsed. Send lowercase values without a
leading dot. A value that is empty after trimming is rejected with `422`.

An optional `quality` of `480p`, `720p`, or `1080p` selects the bounded HLS
rendition. For HLS video, the server copies compatible streams only when
the source height is known to fit the explicit ceiling. Larger or unknown
heights use the scaling filter without upscaling. A 720p source remains
720p when 1080p is requested. This ceiling does not force Direct Play into
HLS. Omit client capabilities when requesting a bounded HLS stream.
Passing `null` keeps automatic rendition selection. The old `low`,
`medium`, and `high` values are rejected and are not aliases.

Direct Play is selected only when the container and every audio/video codec are
supported. An omitted or empty
`client_capabilities` object means the client declared no capabilities, so
Direct Play is not selected and video media falls back to HLS; incompatible
capabilities also fall back to HLS. Audio-only media that cannot be
played directly falls back to audio-only HLS with AAC, so clients always receive
a playable session for supported audio files. FLAC and Opus are server-transcoded
unless the client declares native support. Audio-only HLS sessions report
`video_encoder` as `none` because no video encoder is selected.

HLS sessions use an EVENT media playlist that is served as soon as FFmpeg writes
its first segment, so playback starts while the rest of the file is still being
transcoded. A playlist request waits at most 15 seconds for that first segment
and returns `503` with `Retry-After` if the encoder has not produced one yet.

When the encoder fails, `GET /api/v1/playback/{session_id}` reports
`state: "failed"` and an `error` string that contains the failure summary
followed by a bounded tail of the FFmpeg stderr output, with filesystem paths
redacted. The HLS playlist route answers `502` with the same detail. Clients
should surface the message as-is when it is present, because it names the
encoder problem that stopped playback.

`GET /api/v1/playback/{session_id}` reports `state` (`starting`, `transcoding`,
`completed`, or `failed`), `produced_seconds` relative to the requested
`start_seconds`, `target_duration`, `endlist`, and the idle timeout remaining in
`expires_in_seconds`. Requesting this status refreshes the idle timeout, so
status polling is itself a keepalive. Normal GET requests for the HLS master or
media playlist and for individual segments also count as session activity. A
client should poll while playback is active and stop polling once the response
reports `completed` or `failed`, and the client should call `DELETE` when it
stops early.

Binary media responses set `Content-Type` from the file extension. M4A is served
as `audio/mp4`; other files use the platform MIME guess and fall back to
`application/octet-stream`. The canonical OpenAPI documents
`application/octet-stream` for these routes as the conservative type. Media
stream and download-artifact routes advertise `Accept-Ranges: bytes` and return
`206` with `Content-Range` for range requests. HLS segments use `video/mp4` for
`.m4s` and `.mp4`, otherwise the guessed type or `video/mp2t`.

`/api/v1/server/info` reports `capability_version: 6`, an `audio_capabilities`
object with the server's native `containers` and `codecs`, and the
`audio_playback`, `audio_direct_play`, `audio_artwork`, and `download`
capabilities, plus `server_endpoints` for the authenticated URL list. The
`download_jobs` and `download_quality_renditions` capabilities are advertised
only while offline conversion is operational: ffmpeg and ffprobe are available
and the download cache has free disk space above the configured
`download.disk_buffer_percent` buffer. The server recomputes that readiness on
every `/info` request, so both entries disappear as soon as a conversion could
not start. The direct `download` capability (Original-file download) is always
advertised. Audio
thumbnails use embedded cover art when present and otherwise return a generated
neutral placeholder image. M4A audio is served with `Content-Type: audio/mp4`
for AVPlayer compatibility.

## Offline downloads

`POST /api/v1/downloads` accepts a `media_id`, an optional `quality` (`480p`,
`720p`, or `1080p`), and the client's `client_capabilities`. Capability values
use the same normalization as playback sessions. `null` means the Original file
and keeps the existing behavior, including remuxing only when needed for client
compatibility. For video, an explicit quality is a maximum output height and
never upscales: a source above it is downscaled and re-encoded, while a source at
or below it may be copied or remuxed when its streams and container are
compatible. An incompatible source below the ceiling is encoded at its source
resolution capped by the request. Audio-only media ignores `quality` and keeps
its existing M4A behavior. Compatible audio is copied; incompatible audio is
encoded to AAC. Converted video is H.264/AAC in MP4. Conversion runs in its own
pool so it never starves live playback. Jobs are per-device and deduplicated on
device, media, source fingerprint, and the resolved profile, including the
requested rendition and output height, while an active job exists.

`GET /api/v1/media/{media_id}/download` remains the unmodified Original-file
fast path and does not honor a resolution ceiling. Use the download job endpoint
for non-Original video and for any source that needs remux or encode.

Clients should gate the download-job UI on the `download_jobs` capability from
`/api/v1/server/info`. Readiness is recomputed on every `/info` request, so a
capability that was present can disappear before the next create request. Treat
`415` (not convertible), `422` (probe or profile error), `429` (queue or
per-device limit), and `503` with `FFMPEG_UNAVAILABLE` or `DISK_LOW` as
expected create and poll responses.

The `status` field is a closed enum of `queued`, `converting`, `ready`, `failed`,
`canceled`, and `expired`.

A job becomes `ready` and stays downloadable for `download.ttl_hours` from the
time it became ready. Acknowledging shortens that deadline to
`download.ack_grace_seconds` from the acknowledge, and the background sweeper
removes the artifact when either deadline arrives, skipping files that are still
streaming. Acknowledging and deleting return no content. Clients should poll
`GET /api/v1/downloads/{job_id}` and download the artifact with
`GET /api/v1/downloads/{job_id}/file` using byte ranges.

See [Configuration](configuration.md#download) for the download limits. The
canonical download contract is the download operations in the
[OpenAPI document](https://github.com/LumaBadger/lumabadger-server/blob/master/contracts/openapi.yaml):
`POST /api/v1/downloads` (202 for a new job, 200 for a reused active one),
`GET /api/v1/downloads/{job_id}` for polling, `GET /api/v1/downloads/{job_id}/file`
for the artifact, `POST /api/v1/downloads/{job_id}/acknowledge`, and
`DELETE /api/v1/downloads/{job_id}` for cancel. `DOWNLOAD_CLIENT.md` is a
non-normative companion guide for lifecycle and retry guidance.
