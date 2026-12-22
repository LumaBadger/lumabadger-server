# Changelog

Contract versioning: MAJOR.MINOR.PATCH following SemVer pre-1.0 conventions.
While the major is 0, MINOR bumps may contain breaking changes to request
and response shapes. PATCH is always backward-compatible. Version 1.0.0 was
the initial contract; 2.0.0 is the first breaking revision.

## 11.5.1 - 2026-12-22

PATCH (documentation). Update the API title and source references for LumaBadger.
All 34 operations and 30 schemas are unchanged. Capability version stays at 6.
Discovery now uses `_lumabadger._tcp` and the fresh installation requires new pairing.

## 11.5.0 - 2026-12-17

MINOR (behavior): report macOS privacy denials and encoder stderr in errors.

- Source, media, and playback routes now answer `403` with an actionable
  message when macOS denies a read (`EPERM`) instead of a generic failure. A
  launchd-started server cannot raise a consent prompt for `~/Desktop`,
  `~/Documents`, `~/Downloads`, or the Photos library, so the message names the
  server binary that must be granted Full Disk Access. The shared `Forbidden`
  response description covers the new case.
- `PlaybackSessionStatus.error` now carries the encoder failure summary plus a
  bounded tail of the ffmpeg stderr output (paths redacted) when a transcode
  fails, and the HLS playlist route returns the same detail with its `502`.
- No schema, status code, header, error code, or capability changed, so
  `capability_version` stays at 6.

## 11.4.0 - 2026-12-15

MINOR (behavior): gate the `download_jobs` and `download_quality_renditions`
capabilities on conversion readiness.

- `GET /api/v1/server/info` now recomputes conversion readiness on every
  request. The server advertises `download_jobs` and
  `download_quality_renditions` only while ffmpeg and ffprobe are available and
  the download cache has free disk space above the configured disk buffer
  (`download.disk_buffer_percent`). When readiness fails, both entries are
  omitted; the direct `download` capability (Original-file download) is always
  advertised.
- Readiness can change between a capability probe and a job request, so clients
  must still treat `415`, `422`, `429`, and `503` with `FFMPEG_UNAVAILABLE` or
  `DISK_LOW` as expected create and poll responses.
- No schema, status code, header, or error code changed, and
  `capability_version` stays at 6: clients gate the download-job UI on the
  capability list they already read, not on a new version number.

## 11.3.1 - 2026-12-15

PATCH (documentation): point every remaining download reference at the canonical
download operations in this contract.

- The download operations in `openapi.yaml` — job creation (`202` for a new job,
  `200` for a reused active one), polling, artifact download, acknowledge, and
  cancel — are the canonical download contract. `DOWNLOAD_CLIENT.md` is now
  documented as a non-normative companion guide, and `README.md`, `docs/api.md`,
  `contracts/README.md`, `AGENTS.md`, and `ROADMAP.md` (including the iOS client
  handoff) point at `openapi.yaml` instead.
- No schema, status code, header, error code, capability, or behavior changed.
  `capability_version` stays at 6.

## 11.3.0 - 2026-12-14

MINOR (backward-compatible response fields): add `server_id` to both pairing
responses so clients can correlate the PIN and issued token with the same
server identity used by `/api/v1/server/info`, `/api/v1/server/endpoints`, and
Bonjour. No `capability_version` bump is needed.

## 11.2.1 - 2026-12-14

PATCH (documentation): clarify that pairing is mandatory without a configuration
switch and that sources are always reported as read-only.

## 11.2.0 - 2026-12-10

MINOR (breaking enum): replaced the shared `low|medium|high` quality values
with explicit `480p|720p|1080p`, added rendition-aware offline downloads, and
bumped `capability_version` from 5 to 6.

- `Quality` is now `480p`, `720p`, or `1080p` for both
  `POST /api/v1/playback/session` and `POST /api/v1/downloads`. The old
  `low`, `medium`, and `high` values are rejected with `422`; no aliases are
  accepted. `null` still selects automatic/default rendition selection for
  playback and the Original file for downloads.
- For downloads, an explicit quality is a maximum output height, not an exact
  height. The server never upscales. A source at or below the requested height
  may be copied or remuxed when its streams and container are client-compatible;
  a source above it is scaled down and re-encoded. If an incompatible source is
  below the ceiling, it is encoded at its source resolution capped by the
  request.
- Audio-only media ignores download quality and keeps the existing M4A behavior.
  Compatible audio is copied; incompatible audio is encoded to AAC. Container
  selection, faststart, tagging, encoder selection, and the existing bitrate
  presets are retained, with the former low/medium/high presets now mapped to
  480p/720p/1080p.
- Added `download_quality_renditions` to the advertised capability list to let
  clients gate explicit download renditions. `GET /api/v1/server/info` now
  reports `capability_version: 6`.
- The direct `GET /api/v1/media/{id}/download` route remains an Original-only
  fast path. Non-Original video and any source needing remux or encode must use
  `POST /api/v1/downloads`.
- Download job identity now includes the requested rendition and resolved output
  height, so Original, 480p, 720p, and 1080p artifacts cannot collide even when a
  below-target source produces the same output dimensions.
- Added route tests for accepted renditions and old-value rejection, resolver
  tests for copy/remux/downscale/equal-height/no-upscale/audio-only/Original
  behavior, profile-identity collision tests, and FFmpeg argument tests for the
  aspect-preserving height cap and even-dimension crop.

### Decisions

- Kept the shared `Quality` type instead of separate playback and download
  enums because both domains now use the same explicit rendition names.
- Used a maximum-height ceiling rather than forced scaling, so below-target
  compatible sources avoid needless encoding while explicit requests remain
  deterministic per rendition.
- Left the direct media-download route unchanged as an Original-only path rather
  than making it silently ignore a resolution ceiling.

## 11.1.0 - 2026-12-09

MINOR: added `GET /api/v1/playback/{session_id}` for HLS session status.

- Added `PlaybackSessionStatus` with `session_id`, `state` (`starting`,
  `transcoding`, `completed`, or `failed`), `start_seconds`,
  `produced_seconds`, `target_duration`, `endlist`, `expires_in_seconds`, and
  `error`.
- Status polling refreshes the session idle timeout, just like HLS master,
  media-playlist, and segment requests. Clients must stop polling once
  playback ends (`completed` or `failed`).
- `produced_seconds` is the sum of produced segment durations relative to
  `start_seconds`; it is not the full media duration. `expires_in_seconds`
  reflects the idle timeout remaining before this request refreshed it.
- Added route tests for completed and transcoding states, keepalive refresh,
  progress fields, and unknown-session `404`.
- No `capability_version` change.

### Decisions

- Made status polling itself the keepalive rather than adding a separate
  `?keepalive` flag, so existing GET activity and status polling share one
  idle-timeout path.
- Kept the response basic and relative to the requested `start_seconds`
  instead of probing the source again or reporting full media duration.

## 11.0.2 - 2026-12-04

PATCH: tightened `BrowseListing.limit` to match the HTTP wire behavior.

- Changed `BrowseListing.limit` from nullable to a non-null integer with `default: 200`, matching `HistoryListing` and `DownloadListing`.
- Tightened the server `BrowseListing` model to `int = 200` and made each browse handler pass its validated `limit` explicitly.
- Mirrored the non-null type in `contracts/types.ts`.
- No breaking wire change: every browse HTTP handler already required `limit` as an integer query parameter and returned it.

### Decisions

- D2 (`BrowseListing.limit` nullable only in the spec): SPEC BUG. The internal browser can hold `None`, but no HTTP path exposes that state.

## 11.0.1 - 2026-12-04

PATCH: documentation clarifications and the download client contract.

- Added `DOWNLOAD_CLIENT.md` with the job lifecycle, polling, byte-range, acknowledgement, cancellation, expiry, and error-handling rules.
- Added `contracts/README.md` with artifact roles, the per-change checklist, versioning rules, and verification commands.
- Linked the canonical spec and changelog from `docs/api.md`, and linked the download client contract from `README.md` and `docs/api.md`.
- Documented source `read_only` and every browse `kind` in `docs/api.md`.
- Documented client capability normalization in the `ClientCapabilities` description and `docs/api.md`.
- Removed unreachable global-history branches; no public API or wire change.
- No wire schema, public behavior, or `capability_version` change.

### Decisions

- Kept the contract version separate from `capability_version`; this is documentation only, so clients need no new gate.
- Documented the existing download behavior rather than changing the API to fit the missing guide.

## 11.0.0 - 2026-12-03

BREAKING: removed the undocumented `GET /pair` browser page.

- `GET /pair` and `_PAIRING_PAGE_HTML` are gone; clients must use `POST /api/v1/auth/pin` and `POST /api/v1/auth/pair`. A regression test asserts the route returns `404`.
- Marked the legacy thumbnail and download aliases deprecated in FastAPI and the canonical spec; they remain hidden and callable.
- Renamed the internal `download_jobs.bytes` column to `size_bytes` with an idempotent migration; API field names are unchanged.
- Documented `GET /api/v1/playback/{session_id}/stream.m3u8`, the sidecar subtitle route, the empty-capability HLS fallback, and playback-progress validation in `docs/api.md`.
- No wire schema or `capability_version` change beyond the `/pair` removal.

### Decisions

- Removed `/pair` instead of adding tests because the page only duplicated the PIN flow and had no client contract.
- Kept the legacy media aliases for one more deprecation window rather than removing them in the same release.

## 10.0.2 - 2026-12-03

PATCH: generated OpenAPI now documents explicit binary media types and range headers.

- The canonical contract already declared binary media types and range headers, but FastAPI's generated document emitted `application/json` with an empty schema for `FileResponse`/`StreamingResponse` routes and no content for HLS playlist and segment routes.
- Added response metadata to thumbnail, media download/stream, download artifact, HLS playlist/segment, and subtitle routes. Generated OpenAPI now matches the canonical 200/206 responses.
- Documented that media, download-artifact, and HLS segment responses infer a concrete `Content-Type` from the file extension; the contract keeps `application/octet-stream` as the conservative type.
- No wire behavior, request/response schema, or `capability_version` change.

### Decisions

- Kept `application/octet-stream` as the documented contract type because the served type varies by extension, and listed the common concrete types in endpoint descriptions.

## 10.0.1 - 2026-12-03

PATCH: generated OpenAPI now documents both `POST /api/v1/downloads` success statuses.

- The canonical contract already listed 200 (reused active job) and 202 (new job), but FastAPI's generated document listed only 202.
- Added response metadata so generated OpenAPI includes both statuses with `DownloadJobResponse` and the `Location` header.
- No wire behavior, request/response schema, or `capability_version` change.

### Decisions

- Kept the shipped 200/202 distinction instead of collapsing to 202, because clients already rely on it and it exposes reuse without an extra field.

## 10.0.0 - 2026-12-03

BREAKING: `GET /api/v1/history` now includes rows whose media is unavailable.

- Old: `HistoryItem` always had `name: string`; unavailable rows were silently omitted and `total` counted only the returned rows.
- New: every stored row is returned. `HistoryItem` adds required `available: boolean`; `name` is `string | null`; unavailable rows use `name: null`, `kind: "other"`, and stay in `total`/offset pagination.
- `kind` remains `"video" | "audio" | "other"`; `"other"` is the fallback when the file cannot be resolved.

### Decisions

- Kept identity and pagination stable across temporary source outages instead of adding a `skipped` count that cannot identify omitted rows.
- No database migration: the stored row already has the media id, progress, and timestamp; only display metadata is missing.
- `capability_version` remains `5`; this corrects the history response shape without adding an advertised capability.

## 9.0.0 - 2026-12-03

BREAKING: `DownloadJobResponse.status` is now a closed six-value string enum instead of an open string.

- Old: `status: string`, with `queued`, `converting`, `ready`, `failed`, `canceled`, and `expired` listed only in the description.
- New: `status: "queued" | "converting" | "ready" | "failed" | "canceled" | "expired"`.
- A persisted row with any other value now fails response validation (`500`) instead of leaking an unknown state to the client.
- `GET /api/v1/server/info` reports `capability_version: 5` (was `4`) because the download job-state contract changed.

### Decisions

- Closed the download state machine because every status write uses one of the six literals; Swift clients can now switch exhaustively.
- Kept the wire values unchanged for valid jobs; the break is schema narrowing, not a value rename.

## 8.0.0 - 2026-12-03

BREAKING: `GET /api/v1/downloads` now returns a `DownloadListing` envelope instead of a bare array. Both list endpoints accept `limit` and `offset`.

- Old: `GET /api/v1/downloads` returned `DownloadJobResponse[]`; `GET /api/v1/history` returned `{items}`.
- New: `GET /api/v1/downloads` returns `{items, total, offset, limit, has_more}`. `GET /api/v1/history` returns the same fields with `items`.
- Both endpoints accept `limit` (default `200`, `1..1000`) and `offset` (default `0`, minimum `0`). Values outside those bounds return `422`.
- `GET /api/v1/history` filters entries whose media no longer resolves before computing `total`, so `total` and `has_more` describe the returned list.

### Decisions

- Reused the browse pagination shape so clients have one envelope convention. Downloads keeps its newest-first order; history keeps newest-first order and applies the page after filtering unavailable media.

## 7.0.0 - 2026-12-03

BREAKING: `POST /api/v1/playback/session` now accepts only the shared `low|medium|high` quality enum or `null`; all other strings return `422`.

- Old: `PlaybackSessionRequest.quality` was any string up to 32 characters. Unknown values silently selected `auto`, and aliases such as `720p`, `4k`, `hd`, and `source` were accepted.
- New: `PlaybackSessionRequest.quality` uses the shared `Quality` schema (`low`, `medium`, `high`) or `null`. `low` selects 480p, `medium` selects 720p, `high` selects 1080p, and `null` selects automatic rendition selection.
- `DownloadCreateRequest.quality` keeps the same `low|medium|high|null` values and now references the same `Quality` schema.

### Decisions

- Unified playback and download quality on one closed enum. Playback aliases and silent fallback to `auto` were removed so a typo fails with `422` instead of changing the stream.

## 6.0.0 - 2026-12-03

BREAKING: `PUT /api/v1/history/{media_id}` now returns `updated_at` as an RFC 3339 UTC string instead of integer Unix epoch seconds.

- Old: `PlaybackProgressResponse.updated_at: integer` (`2023-11-14T22:13:20Z` was represented as `1700000000`).
- New: `PlaybackProgressResponse.updated_at: string` with `format: date-time` (`2023-11-14T22:13:20Z`).
- `GET /api/v1/history` already returned RFC 3339 and is unchanged.

### Decisions

- Unified history timestamps on RFC 3339 UTC because the list endpoint and its test already use that encoding, while the update response was the outlier. The database column remains `INTEGER`.

## 5.0.0 - 2026-12-03

BREAKING: all three browse endpoints now return `BrowseListing` with `items`/`total`, `path`, `parent_path`, nullable `source_id`/`directory_id`, and `BrowseItem` entries.

- `/api/v1/sources/{source_id}/browse` old: `{source_id, directory_id, entries, total_entries, ...}` with `DirectoryEntry` (`kind: directory|video|audio|image|file`, `modified_at` Unix seconds).
- `/api/v1/sources/{source_id}/browse` new: `{path, parent_path, source_id, directory_id, items, total, ...}` with `BrowseItem` (`kind: folder|video|audio|image|other`, `modified_at` RFC 3339 or null).
- `/api/v1/browse/{directory_id}` changes the same way.
- `/api/v1/browse?path=/` gains `source_id: null` and `directory_id: null` at the virtual root.

### Decisions

- Unified the public listing envelope on `BrowseListing`; `Browser` keeps its internal `DirectoryListing` and the routes convert at the boundary.
- Settled the item kind enum on `folder|video|audio|image|other`; `EntryKind.FILE` maps to `other`.
- Settled browse timestamps on RFC 3339 UTC, nullable for virtual root items.
- Removed `DirectoryEntry`, `DirectoryListing`, and `EntryKind` from the public contract because no endpoint returns them after this change.

## 4.0.0 - 2026-12-03

BREAKING: `GET /api/v1/browse?path=/` now returns the source root's opaque directory identifier in `BrowseItem.id` instead of the configured source ID.

- Old: `{"id": "films", "name": "Films", "path": "/films", ...}`
- New: `{"id": "<source-root directory id>", "name": "Films", "path": "/films", ...}`

### Decisions

- Made root `BrowseItem.id` usable as the `directory_id` for `GET /api/v1/browse/{directory_id}` so clients can navigate a listing without switching to `path`.
- Kept `BrowseItem.path` as `/source_id` because it remains the stable logical client path.
- Reused the root identifier already registered by `Browser` at startup; no identifier-store format change.

## 3.0.0 - 2026-12-03

BREAKING: `POST /api/v1/auth/pair` now returns the device identifier as `id`.

- Old: `{"device_id": "...", "device_name": "...", "client_token": "...", "paired_at": 0}`
- New: `{"id": "...", "device_name": "...", "client_token": "...", "paired_at": 0}`

### Decisions

- Renamed `PairedDeviceResponse.device_id` to `id` so pairing and `GET /api/v1/auth/devices` share one device identity field.
- Kept `DELETE /api/v1/auth/devices/{device_id}` unchanged because the path parameter already names the target unambiguously.
- Chose `id` over `device_id` because `SourceSummary` and `DeviceInfo` already use `id`, and `paired_devices.id` is the persisted primary key.

## 2.0.1 - 2026-12-03

Generated `/openapi.json` now matches the canonical contract's auth and error metadata.

### Decisions

- Added a custom OpenAPI transform that publishes `bearerAuth`, per-operation `security`, and the canonical non-2xx responses while removing the optional `authorization` header parameter produced by `Header()`.
- Kept this as a PATCH because the wire contract is unchanged; only the generated schema now reflects the documented security and error behavior.
- Added a parity test against `contracts/openapi.yaml` so future routes cannot silently drop their security or failure responses.

## 2.0.0 - 2026-12-03

BREAKING: every non-2xx response now uses one error envelope.

- Old: `{"detail": "..."}`, `{"detail": {"code": "...", "message": "..."}}`, or `{"detail": [{...}]}`.
- New: `{"error": {"code": "...", "message": "...", "details": null | ValidationError[]}}`.

### Decisions

- Adopted a single `error` envelope because the previous `detail` union forced Swift clients to branch on status before decoding.
- Mapped HTTP failures to lowercase status-derived codes such as `unauthorized`, `not_found`, and `too_many_requests` so clients can switch on one stable string.
- Preserved uppercase download domain codes such as `QUEUE_FULL` and `FFMPEG_UNAVAILABLE` in `error.code` so existing download semantics stay visible.
- Returned request-validation failures as `validation_error` with the FastAPI error list in `error.details`.
- Added a 500 fallback that logs the exception and returns `internal_error`, keeping unhandled failures inside the same envelope.
- Kept `details` required and `null` when absent so Swift can decode it without an optional-key distinction.

## 1.0.0 - 2026-12-03

Initial canonical contract for LumaBadger Server `0.0.1.dev114+gb4237f1aa`.

### Decisions

- Adopted OpenAPI 3.1.0 because the generated baseline is 3.1.0 and uses 3.1 nullable and `const` constructs.
- Set the contract version to `1.0.0` while preserving the runtime server version in `info.x-server-version`.
- Counted 34 operations across 30 paths, including the 31 operations present in the generated baseline and the three `include_in_schema=False` routes.
- Documented `GET /pair`, `GET /api/v1/download/{media_id}`, and `GET /api/v1/thumbnails/{media_id}` with `x-hidden: true` and `deprecated: true` because they are callable but omitted from the generated spec.
- Excluded the private Unix-socket admin application because it is not reachable through the public HTTP API.
- Applied `bearerAuth` globally and overrode `security: []` only for `GET /api/v1/server/info`, `POST /api/v1/auth/pin`, `POST /api/v1/auth/pair`, and `GET /pair`.
- Used an opaque `http` bearer scheme rather than a JWT or OAuth scheme because the server stores SHA-256 token digests and issues random URL-safe tokens.
- Documented 401 for missing, malformed, or unknown bearer tokens, with `WWW-Authenticate: Bearer`, matching the shared auth dependency.
- Documented 403 separately for loopback-only PIN/page requests, the remote-access middleware, and path-sandbox violations because those are authorization failures after or outside bearer authentication.
- Stated the remote-access middleware rule in `info.description` because it can reject any non-loopback request before routing, including public routes.
- Modeled the device-name trim and blank rejection as `x-validation` instead of a regex because OpenAPI cannot express `str.strip()`.
- Modeled the current error body as `ErrorResponse.detail` being a string, a download `{code,message}` object, or a FastAPI validation array because there is no single error envelope.
- Left `HTTPValidationError.detail` as an array of `ValidationError` for standard request-validation failures and did not force all failures into that shape.
- Chose RFC 3339 UTC strings with a `Z` suffix for every `datetime` response field because FastAPI serializes timezone-aware UTC datetimes that way.
- Kept `PlaybackProgressResponse.updated_at`, `DeviceInfo.paired_at`, `DeviceInfo.last_seen_at`, `PairedDeviceResponse.paired_at`, and download timestamps as integer Unix epoch seconds because those Pydantic models use `int`.
- Made every response field required and nullable where the server can emit `null` because Pydantic serializes absent optional response values as explicit `null`.
- Declared that clients should ignore unknown response fields because the server does not promise closed response objects.
- Kept `additionalProperties: false` only on request models that set `extra="forbid"` and left query extras ignored, matching FastAPI/Pydantic behavior.
- Encoded all enums as JSON strings because the code uses `Literal` string values and `StrEnum`.
- Preserved the two distinct quality domains: playback `quality` remains an unconstrained nullable string, while download `quality` remains `low|medium|high`.
- Preserved the two different quality alias tables in open questions rather than normalizing them silently.
- Preserved `BrowseItem.kind` as `folder|video|audio|image|other` and `DirectoryEntry.kind` as `directory|video|audio|image|file` because the route conversion deliberately maps between them.
- Preserved `BrowseItem.modified_at` as an RFC 3339 datetime and `DirectoryEntry.modified_at` as epoch seconds because the route converts one into the other.
- Documented `POST /api/v1/downloads` returning both 202 for a new job and 200 for a reused active job, including the `Location` header.
- Left `DownloadJobResponse.status` as `string` because the Pydantic model is `str`; known values are listed in the field description.
- Documented byte-range responses as `200` and `206` with `Accept-Ranges` and `Content-Range`, and `416` with `Content-Range: bytes */<size>`.
- Used `application/octet-stream` for direct media and download artifacts, with open questions noting that the actual response `Content-Type` is guessed from the file extension.
- Used `application/vnd.apple.mpegurl` for both HLS playlists and `text/vtt` for subtitles because those media types are set explicitly in the handlers.
- Documented the HLS playlist readiness contract as `503` with `Retry-After`, matching the session manager wait and retry behavior.
- Documented browse pagination as `limit` (1-1000, default 200) plus `offset` (minimum 0), and left history/download lists unpaginated because the code exposes no cursor or page parameters.
- Kept media, job, session, source, and directory identifiers as plain strings because the server treats them as opaque and does not constrain their format at the HTTP boundary.
- Represented `ClientCapabilities` arrays as string arrays with `uniqueItems: true` because the model uses `set[str]` and normalizes values.
- Generated `contracts/types.ts` from the finalized schemas with required nullable response fields and optional defaulted request fields to match Pydantic serialization and input behavior.
- Left the `PlaybackProgressUpdate` cross-field rule as `x-validation` because OpenAPI cannot express `position_seconds <= duration_seconds`.
