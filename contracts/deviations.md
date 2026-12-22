# Contract Deviations and Ambiguities — API v11.5.1

## D1 — Playback response is a discriminated `oneOf` union

- Spec location: `contracts/openapi.yaml:505-512` (`POST /api/v1/playback/session` 201 response), schemas at `contracts/openapi.yaml:1312-1329` (`DirectPlaybackResponse`) and `contracts/openapi.yaml:1451-1472` (`HlsPlaybackResponse`).
- Problem: The 201 response is a `oneOf` with an explicit `mode` discriminator. This is valid OpenAPI and unambiguous on the wire, but it is not representable as one synthesized Swift `Codable` struct. A client must inspect `mode` before choosing the concrete shape.
- Evidence: `mode` is `const: direct` or `const: hls`, and the response mapping names both schemas. The client therefore decodes a private mode envelope and then decodes the matching public response model.
- Proposed spec change: None required for correctness. If generated-client ergonomics matter to the server team, publish one response object with `mode` plus optional mode-specific fields, or keep the union and treat the envelope as an expected client responsibility.
- Client impact: `Packages/LumaBadgerKit/Sources/LumaBadgerNetwork/LumaBadgerAPIClient.swift:6` and `:214` handle the envelope and expose `PlaybackSession`. No server-side fix is needed for this item.

## D3 — Direct-download capability name is not enumerated

- Spec location: `contracts/openapi.yaml:1786` (`ServerInfo.capabilities` description): "The direct `download` capability (Original-file download) is always advertised."
- Problem: The contract never enumerates the capability strings. The prose names the always-advertised direct-download capability `download`, while the client's typed enum uses `downloads` (`Packages/LumaBadgerKit/Sources/LumaBadgerNetwork/ServerDTOs.swift:50`). The two names cannot be reconciled from the spec alone, and the spec does not list the full capability vocabulary, so the client cannot verify that it recognizes every advertised string.
- Evidence: `ServerInfo.capabilities` is `type: array` of `type: string` with no `enum` and no example; the only capability names the contract spells out are `download_jobs`, `download_quality_renditions`, `download`, `source_browsing`, `quality_selection`, and the HLS/transcoding names used in earlier versions.
- Proposed spec change: publish the complete capability vocabulary as an `enum` (or an `example` list) on `ServerInfo.capabilities`, including the exact direct-download string.
- Client impact: none today. The client never gates the original-file download path on a capability, so the `download`/`downloads` difference cannot change behavior; the enum case is currently unused (`ServerCapability.downloads`).

## No other open deviations

D2 (`BrowseListing.limit` nullable) was resolved by contract v11.0.2 and removed. Apart from D3, no additional undocumented endpoint, field, enum, request body, response schema, or status code is used by the client. Closed enums fail decoding, open capability strings remain strings, and error responses use the single documented envelope.

## V11.1.0 status-polling behavior

- `GET /api/v1/playback/{session_id}` is the documented status operation; the client uses it for the initial HLS failure check, detached resume preparation, paused-session keepalive, and stall diagnosis. HTTP `404` means an expired session.
- `produced_seconds` is the produced segment duration relative to the session's `start_seconds`, not the full media duration. Resume polling and stall progress compare `start_seconds + produced_seconds` against the target or previous progress.
- Status polling is itself session activity, so it refreshes the idle timeout without a separate keepalive flag. Polling stops on `completed` or `failed`, when playback starts or ends, and when the player is closed or the session is replaced. While paused, the client polls at half of `expires_in_seconds`, clamped 1...30 seconds.
- `expires_in_seconds` describes the remaining idle timeout before the status request refreshed it. The client uses it only to schedule paused-session keepalive, not as a resume deadline.

## V11.2.0 rendition behavior

- `Quality` is now `480p|720p|1080p|null`, and the old `low|medium|high` values
  fail validation without aliases. Clients must switch on the new values.
- Download quality is a maximum height. Sources above it are downscaled; sources
  at or below it may copy or remux and are never upscaled. Audio-only downloads
  ignore quality.
- `POST /api/v1/downloads` is the only route that honors an explicit rendition;
  `GET /api/v1/media/{id}/download` remains the Original-only fast path.
- `download_quality_renditions` advertises the new download behavior under
  `capability_version: 6`. No endpoint, status code, job state, or lifecycle
  behavior changed.
- Client behavior: explicit streaming quality requires v6 plus
  `quality_selection`; explicit download renditions require v6,
  `download_jobs`, and `download_quality_renditions`. Older servers show
  Original-only controls. Non-Original video downloads use
  `POST /api/v1/downloads` even when the file is locally playable, and the
  client never silently falls back to the Original direct download for an
  explicit quality. Audio and images ignore download quality, and existing
  completed downloads are left untouched.
- Persisted `high|medium|low` conversion qualities and download-job
  `requested_quality` values are migrated to internal `p1080|p720|p480`; only
  the request payload uses `1080p|720p|480p`.

## V11.3.0 pairing server identity

- `PairedDeviceResponse` and `PinResponse` now carry a required `server_id`. The
  client decodes it as an optional field (`decodeIfPresent`) so servers older
  than v11.3.0 still pair. Required decoding would make every v11.2.x server
  fail `POST /api/v1/auth/pair` with a decoding error.
- The pairing-reported identity is compared with the identity the same address
  reports through unauthenticated `GET /api/v1/server/info`. A conflict rejects
  the pairing; a missing identity on either side is never a conflict.
- The stored bookmark identity never rejects a pairing. Re-pairing after a
  server identity change must keep working, so the stored value is only a
  fallback for persistence.
- `capability_version` is unchanged at 6, so the client cannot tell a v11.2.x
  server from a v11.3.0 server before pairing. Optional decoding plus the
  server-info comparison covers both cases without a version handshake.
- Proposed server change: none required. If the server wants clients to require
  the field, advertise a capability flag for it.

## V11.4.0 conversion readiness

- `GET /api/v1/server/info` recomputes conversion readiness on every request. `download_jobs` and `download_quality_renditions` are advertised only while ffmpeg and ffprobe are available and the download cache has free disk space above the configured disk buffer; the direct Original-file download stays advertised.
- `capability_version` stays 6, so a client cannot detect the readiness behavior from the version alone and must read the capability list on every server-info response.
- Readiness can be lost between the server-info probe and a job request, so `415`, `422`, `429`, and `503` remain expected create/poll responses; a `503` carries `FFMPEG_UNAVAILABLE` or `DISK_LOW`.
- Client behavior: the client gates offline-conversion controls on the advertised capability list, treats `FFMPEG_UNAVAILABLE` and `DISK_LOW` on create, poll, or a failed, canceled, or expired job as readiness loss, and refreshes `GET /api/v1/server/info` so the UI reflects the current capabilities. The original-file download path is never gated on conversion readiness.

## V11.5.0 privacy denials and encoder failure detail

- The shared `Forbidden` (`403`) response now covers an operating-system privacy denial in addition to the loopback, remote-access, and path-sandbox cases. `401` remains the authentication failure, so the two statuses stay distinct for the client. The contract does not enumerate a per-route error code for the new case; the client therefore keys off the HTTP status and the server's message text rather than a code.
- `PlaybackSessionStatus.error` now carries the encoder failure summary followed by a bounded tail of the ffmpeg stderr output (paths redacted), and the HLS playlist route returns the same detail under its `502`. The contract does not state the bound or the separator between the summary and the stderr tail, and it does not define a matching `502` body schema for the playlist route.
- Client behavior: the client surfaces the server's privacy-denial message verbatim and falls back to wording that names the Full Disk Access requirement when no message is present; a download `403` is classified as a non-retryable `ACCESS_DENIED` failure rather than an authorization failure; and the encoder detail is trimmed and capped at 4,000 characters before it is shown.
- Proposed server change (optional): publish the stderr-tail length bound and the summary/stderr separator, and give the HLS playlist `502` the documented `ErrorResponse` envelope, so clients can parse the detail without relying on the current text format.
