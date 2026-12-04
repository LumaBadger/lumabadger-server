# Open Questions

Contract version `10.0.2` documents current behavior as of server `0.0.1.dev114+gb4237f1aa`. The canonical spec is `contracts/openapi.yaml`; this file records conflicts, gaps, and review decisions. Nothing here has been silently fixed.

## Baseline Differences

### Generated baseline omits hidden routes and the legacy thumbnail query

- Where: `openvideo_server/api/routes_auth.py:83`, `openvideo_server/api/routes_media.py:157`, `openvideo_server/api/routes_media.py:207`.
- What: `GET /pair`, `GET /api/v1/thumbnails/{media_id}`, and `GET /api/v1/download/{media_id}` are callable but have `include_in_schema=False`; the legacy thumbnail route also accepts a `size` query that it ignores.
- Evidence: The three decorators set `include_in_schema=False`; `get_thumbnail_legacy` accepts `size: int | None` and immediately discards it.
- Impact: Clients relying on generated documentation cannot discover these routes, and older clients may send `size` with no documented effect.
- Options: (a) Keep them hidden and mark them deprecated in the canonical spec; (b) remove them after a deprecation window.
- Recommendation: (a) now; schedule (b) once legacy clients are gone.
- Severity: should-fix

### Generated baseline documents only 202 for download creation (RESOLVED)

- Where: `openvideo_server/api/routes_downloads.py:122,202` (`POST /api/v1/downloads`).
- What: The route declares `status_code=202` but returns `200` when an active deduplicated job already exists; the generated spec lists only `202`.
- Evidence: The handler returns `202 if result.created else 200` and always sets `Location`.
- Impact: Generated clients may treat `200` as an undocumented success or fail to decode it.
- Options: (a) Document both `200` and `202`; (b) always return `202` and put reuse in the body.
- Recommendation: (a), because changing the status would break existing clients.
- Resolution: RESOLVED — decision A, contract v10.0.1. Added `responses` metadata to the route so generated OpenAPI advertises both 200 and 202 with `DownloadJobResponse` and the `Location` header; no wire change.
- Severity: should-fix

### Generated baseline leaves binary 200 responses untyped (RESOLVED)

- Where: `openvideo_server/api/routes_media.py:140,190,211`, `openvideo_server/api/routes_downloads.py:235`, `openvideo_server/api/routes_playback.py:285,303,321`, `openvideo_server/api/routes_subtitles.py:37,86`.
- What: The baseline gives these `200` responses an empty schema and no media type; the canonical spec supplies the actual media types and range headers.
- Evidence: The baseline response objects for stream, download, HLS, subtitle, and thumbnail operations contain no `content` schema.
- Impact: Generated clients cannot infer that these endpoints return bytes rather than JSON.
- Options: (a) Document each binary response explicitly in the canonical spec; (b) rely on a hand-written client for media routes.
- Recommendation: (a), and add matching OpenAPI metadata to the server.
- Resolution: RESOLVED — decision A, contract v10.0.2. Added explicit `responses` metadata to the binary routes so generated OpenAPI now carries the canonical media types and range headers; no wire change.
- Severity: should-fix

### Generated baseline overstates 422 on routes with no validated input

- Where: `openvideo_server/main.py:163` (generated baseline), for example `DELETE /api/v1/auth/devices/{device_id}` and `GET /api/v1/downloads`.
- What: FastAPI adds a `422` response to many operations even when all parameters are plain strings or there are no parameters at all.
- Evidence: The baseline lists `422` on operations whose handlers cannot raise request-validation errors.
- Impact: Clients may implement unreachable error paths and misread the actual failure surface.
- Options: (a) Keep `422` only where validation can fail in the canonical spec; (b) mirror the baseline exactly.
- Recommendation: (a), because the canonical spec should describe reachable behavior.
- Severity: nice-to-have

## Authentication and Errors

### Remote-access middleware can return 403 on every route

- Where: `openvideo_server/main.py:263-281` (`_LoopbackOnlyMiddleware`).
- What: When `remote_access_enabled` is false, any non-loopback HTTP request gets `403` with `error.code: "forbidden"` before routing, including routes that are otherwise public.
- Evidence: The middleware short-circuits every HTTP scope with the shared error envelope before calling the app.
- Impact: A client on the LAN can see 403 on `GET /api/v1/server/info` and `POST /api/v1/auth/pair`, not just on loopback-only routes.
- Options: (a) Document the middleware as a global 403 condition; (b) exempt public identity and pairing routes from the middleware.
- Recommendation: (a) for the current contract; consider (b) only if LAN discovery must work with remote access disabled.
- Severity: should-fix

### Pairing page has no test coverage

- Where: `openvideo_server/api/routes_auth.py:83` (`GET /pair`).
- What: The hidden HTML pairing page is callable but no test references `GET /pair`.
- Evidence: Searches for `get("/pair"` and `'/pair'` under `tests/` return no matches; the `/api/v1/auth/pair` tests do not exercise the page.
- Impact: Loopback gating, HTML content, and future template changes can regress unnoticed.
- Options: (a) Add loopback and non-loopback tests; (b) delete the page if clients no longer need it.
- Recommendation: (a) while the route remains supported.
- Severity: should-fix

### Admin API is outside the public contract

- Where: `openvideo_server/admin/server.py:25-64` (private Unix-socket admin app).
- What: The admin app has its own routes and no application-layer bearer auth; it is protected by a `0600` Unix socket rather than the public HTTP auth layer.
- Evidence: `AdminServer` serves a second ASGI app on a Unix domain socket and sets `SOCKET_MODE = 0o600`.
- Impact: A client cannot reach it over the public HTTP API, so including it would create a false contract.
- Options: (a) Keep it out of the public spec and document the transport boundary; (b) expose a separately versioned admin contract.
- Recommendation: (a).
- Severity: nice-to-have

## Same Concept, Different Shapes

## Endpoint Behavior and Gaps

### Download creation returns 200 for reuse and 202 for a new job (RESOLVED)

- Where: `openvideo_server/api/routes_downloads.py:122,202` (`POST /api/v1/downloads`).
- What: The endpoint has two success statuses with the same body shape, and only the `Location` header is common.
- Evidence: The handler returns `202 if result.created else 200` and sets `Location` in both cases.
- Impact: A client that checks only for `202` will treat a reused job as a failure.
- Options: (a) Document both; (b) collapse to one status.
- Recommendation: (a), because the distinction is useful and already shipped.
- Resolution: RESOLVED — same fix as the baseline entry above; contract v10.0.1.
- Severity: should-fix

### Download job status is an untyped string (RESOLVED)

- Where: `openvideo_server/api/routes_downloads.py:71` (`DownloadJobResponse.status`).
- What: The model declared `status: str`, not a `Literal`, so the contract could not enumerate the actual states.
- Evidence: Every status write uses one of six literals: `queued` (`openvideo_server/core/download_manager.py:237`), `converting` (`openvideo_server/storage/repository.py:516`), `ready` (`:552`), `failed` (`:574` and `:686`), `canceled` (`:592`), and `expired` (`:657` and `:735`). `_serialize` passed `job.status` through unchanged (`openvideo_server/api/routes_downloads.py:321`), and the database column has no check constraint.
- Impact: Swift clients had to treat status as an open string and could not exhaustively switch without a fallback. The contract is now closed, so a Swift client can switch exhaustively. No wire values change for valid jobs; a row with an unexpected legacy value now fails response validation instead of leaking through.
- Options: (a) Change the response field to a `Literal` of the six values and add the enum to the spec; (b) keep `string` and list known values in the description.
- Recommendation: (a), define one six-value string enum shared by the Pydantic response, OpenAPI, and TypeScript.
- Rationale: The server already controls every write, and `openvideo_server/api/routes_downloads.py:317` branches on `ready`; the only open-string path was the response model. Existing tests cover `ready`, `canceled`, `failed`, and `expired`, and the remaining two values are written by the manager and repository.
- Default: Leave this item OPEN and make no code change if I do not answer this session.
- Resolution: RESOLVED — decision A (six-value `Literal`), contract v9.0.0.
- Severity: should-fix

### History silently drops unavailable media (RESOLVED)

- Where: `openvideo_server/api/routes_history.py:128-136` (`GET /api/v1/history`).
- What: Rows whose media can no longer be resolved are skipped, so the response is shorter than the stored history without any indication and pagination shifts.
- Evidence: `get_media_name_and_kind` calls `get_media_path`, which raises `SourceUnavailableError` when the file is missing (`openvideo_server/core/browser.py:316-334`); the handler catches every `BrowserError` and `continue`s (`openvideo_server/api/routes_history.py:135-136`). `HistoryListing` has no count of omitted rows, and `total` is computed after filtering (`openvideo_server/api/routes_history.py:147`).
- Impact: A temporarily offline source or unmounted drive erases its history from the client and changes `total`/page contents between polls.
- Options: (a) Include the row with `available: false`, `name: null`, and `kind: "other"`; (b) add `skipped`/`total` counts and keep dropping.
- Recommendation: (a), include unavailable rows so identity and pagination stay stable.
- Rationale: The history row already carries `media_id`, position, duration, and timestamp; only display metadata is missing. Returning the row with `available: false` needs no database migration and lets the client show an unavailable item instead of silently losing it. The old listing test seeded an `unknown-media` row without a device id, so it never exercised this path; the test now uses the test device and asserts inclusion.
- Default: Leave this item OPEN and make no code change if I do not answer this session.
- Resolution: RESOLVED — decision A (include every row with `available: false`, `name: null`, `kind: "other"`), contract v10.0.0. This is a breaking response shape: `HistoryItem` gains required `available: boolean`, `name` becomes nullable, and pagination covers all history rows.
- Severity: should-fix

### Global history branch is unreachable

- Where: `openvideo_server/api/routes_history.py:115-118` and `openvideo_server/api/dependencies.py:110` (`require_pairing=True`).
- What: The route has a `device is None` branch that queries global history, but the auth dependency is always created with `require_pairing=True`, so `device` is never `None`.
- Evidence: `create_auth_router` passes `require_pairing=True`; `GET /api/v1/history` always receives an `AuthContext`.
- Impact: The documented "global history" behavior cannot be exercised, and the branch can rot.
- Options: (a) Remove the dead branch; (b) expose a separate admin/global endpoint.
- Recommendation: (a) unless a global view is a planned feature.
- Severity: nice-to-have

### Legacy routes duplicate canonical routes

- Where: `openvideo_server/api/routes_media.py:144-150` (legacy thumbnail), `openvideo_server/api/routes_media.py:181-183` (legacy download), `openvideo_server/api/routes_auth.py:83-90` (`GET /pair`).
- What: Three hidden routes duplicate behavior that is also available on a canonical route.
- Evidence: The legacy thumbnail and download handlers call the same helpers as the canonical handlers; the pairing page is a separate HTML route.
- Impact: Two paths can drift, and clients have no deprecation signal.
- Options: (a) Mark deprecated and remove after a window; (b) keep indefinitely with documentation.
- Recommendation: (a); the canonical spec marks them `deprecated: true`.
- Severity: should-fix

### Docs omit the HLS media playlist and sidecar subtitle route

- Where: `docs/api.md:30-33`.
- What: The endpoint table lists the HLS master playlist, segments, and embedded subtitles, but omits `GET /api/v1/playback/{session_id}/stream.m3u8` and `GET /api/v1/subtitles/{media_id}/sidecar/{track_index}.vtt`.
- Evidence: Both routes exist in `openvideo_server/api/routes_playback.py:285` and `openvideo_server/api/routes_subtitles.py:77`, and the generated baseline includes them, but the docs table does not.
- Impact: A client reading only `docs/api.md` may not know how to fetch the media playlist or sidecar subtitles.
- Options: (a) Add both rows; (b) generate the table from the spec.
- Recommendation: (a) now, (b) as a follow-up.
- Severity: should-fix

### Docs understate source fields and browse kinds

- Where: `docs/api.md:21` (`GET /api/v1/sources`) and `docs/api.md:24` (`GET /api/v1/browse/{directory_id}`).
- What: The docs say sources return `id` and `name`, but the model also returns `read_only`; the docs say directory contents include subfolders, video, and audio, but the model also returns image and file entries.
- Evidence: `SourceSummary` includes `read_only`; `DirectoryEntry.kind` includes `image` and `file`.
- Impact: A client built from the docs may ignore `read_only` and fail to render image/file entries.
- Options: (a) Update the docs; (b) point the docs at the canonical spec.
- Recommendation: (a), then (b).
- Severity: nice-to-have

### Database column `bytes` is exposed as `size_bytes`

- Where: `openvideo_server/storage/migrations.py:42` (`download_jobs.bytes`) and `openvideo_server/storage/repository.py:57` (`DownloadJob.size_bytes`); exposed at `openvideo_server/api/routes_downloads.py:66`.
- What: The persisted column is `bytes`, but the repository and API field are `size_bytes`.
- Evidence: The migration declares `bytes INTEGER`; `_download_job_from_row` maps positional column 13 into `size_bytes`.
- Impact: This is an internal mapping today, but any future direct row serialization or migration tooling can leak `bytes` and break clients.
- Options: (a) Rename the column in a migration; (b) keep the mapping and add a regression test.
- Recommendation: (b) now, (a) only with a compatibility migration.
- Severity: should-fix

### Direct play depends on capabilities the client may omit

- Where: `openvideo_server/api/routes_playback.py:174` (`request.client_capabilities.has_any`) and `openvideo_server/api/capabilities.py:6-25`.
- What: `client_capabilities` defaults to empty, and direct play is selected only when `has_any` is true; an omitted or empty object forces HLS even when the media is directly playable.
- Evidence: `PlaybackSessionRequest` uses `default_factory=ClientCapabilities`; the route computes `direct_play = request.client_capabilities.has_any and _supports_direct_play(...)`.
- Impact: A client that omits capabilities gets transcoding and higher CPU use; a client that sends only one capability may get an unexpected direct-play decision.
- Options: (a) Require at least one capability for direct play and document it; (b) infer capabilities from `User-Agent`; (c) keep the current fallback and document it.
- Recommendation: (c) for compatibility, with an explicit note that empty capabilities mean HLS.
- Severity: should-fix

### Binary endpoints have dynamic Content-Type (RESOLVED)

- Where: `openvideo_server/api/routes_media.py:41` (`_media_type_for`), `openvideo_server/api/routes_downloads.py:333` (artifact response), and `openvideo_server/api/routes_playback.py:352-357` (HLS segment response).
- What: The actual `Content-Type` is guessed from the file extension (or fixed per segment), while the canonical spec uses `application/octet-stream` for direct media and download artifacts.
- Evidence: `_media_type_for()` calls `mimetypes.guess_type()` with an `audio/mp4` override; HLS segments are returned as `video/mp4`; the spec cannot enumerate every possible file extension.
- Impact: A generated client may not know the response is playable media; a Swift client using `AVPlayer` generally ignores this, but a generic downloader may not.
- Options: (a) Document `application/octet-stream` as the conservative type; (b) list the common media types per endpoint; (c) add a response header such as `X-Content-Type`.
- Recommendation: (a) for the contract, with (b) in endpoint descriptions.
- Resolution: RESOLVED — decision A with (b) in descriptions, contract v10.0.2. The contract keeps `application/octet-stream` as the conservative type and documents common concrete types in the media, download-artifact, and HLS segment descriptions; the served wire `Content-Type` is unchanged.
- Severity: should-fix

### Client capability normalization is not expressible in OpenAPI

- Where: `openvideo_server/api/capabilities.py:15-21`.
- What: The model strips, casefolds, removes a leading dot, and deduplicates capability strings; OpenAPI can only declare string arrays with `uniqueItems`.
- Evidence: `field_validator` normalizes each value; the response/request schema cannot encode casefolding or dot removal.
- Impact: A client may send `H264` or `.mp4` and get behavior it cannot predict from the schema alone.
- Options: (a) Document normalization and recommend lowercase values; (b) make the API reject non-normalized values.
- Recommendation: (a), because normalization is already shipped.
- Severity: nice-to-have

### Playback progress has cross-field and finite-number rules OpenAPI cannot express

- Where: `openvideo_server/api/routes_history.py:30-40` (`PlaybackProgressUpdate`).
- What: `position_seconds` must be less than or equal to `duration_seconds`, and both floats must be finite; OpenAPI can express `ge`/`gt` but not the cross-field comparison or `allow_inf_nan=False`.
- Evidence: A `model_validator(mode="after")` compares the fields; both use `Field(..., allow_inf_nan=False)`.
- Impact: A client can generate a request that passes schema validation but receives `422` from the server.
- Options: (a) Keep the `x-validation` note and document the rule; (b) clamp or normalize invalid values server-side.
- Recommendation: (a); clamping would hide client bugs.
- Severity: should-fix

### Device name trimming and blank rejection are not expressible in OpenAPI

- Where: `openvideo_server/api/routes_auth.py:45-49` (`PairRequest.device_name` validator).
- What: The server strips leading/trailing whitespace and rejects a value that becomes empty; the field itself is only `min_length=1`, `max_length=128`.
- Evidence: `normalize_device_name` calls `value.strip()` and raises `ValueError("device_name cannot be blank")`.
- Impact: A client can send a whitespace-only name that passes the schema but returns `422`.
- Options: (a) Document the trim/blank rule; (b) reject whitespace-only values in the schema with a pattern.
- Recommendation: (a); the canonical spec uses `x-validation` rather than an approximate regex.
- Severity: nice-to-have
