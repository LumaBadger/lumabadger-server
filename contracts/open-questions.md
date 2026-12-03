# Open Questions

Contract version `7.0.0` documents current behavior as of server `0.0.1.dev114+gb4237f1aa`. The canonical spec is `contracts/openapi.yaml`; this file records conflicts, gaps, and review decisions. Nothing here has been silently fixed.

## Baseline Differences

### Generated baseline omits bearer security and almost every failure response

- Where: `openvideo_server/main.py:280` (FastAPI construction) and `openvideo_server/api/dependencies.py:110` (shared bearer dependency); affects every protected endpoint.
- What: The generated `/openapi.json` models `authorization` as an optional header parameter and declares no `securitySchemes`; it documents only `200`/`201`/`204` and `422` for most operations, omitting `401`, `403`, `404`, `409`, `410`, `415`, `416`, `429`, `502`, and `503`.
- Evidence: The baseline has `security: null`, no `components.securitySchemes`, and an optional `authorization` header on protected routes. The handlers raise the omitted statuses directly.
- Impact: A client generated only from `/openapi.json` will not send a token by default and cannot decode the real failure bodies.
- Options: (a) Add a custom `openapi()` transform that adds `bearerAuth`, sets security, removes the generated `authorization` header parameter, and adds the documented error responses; (b) leave `/openapi.json` generated and make `contracts/openapi.yaml` authoritative only, documenting the mismatch; (c) serve the canonical contract directly as `/openapi.json`.
- Recommendation: (a), because it keeps the runtime schema accurate while preserving FastAPI's route introspection.
- Rationale: `create_app` currently passes only title and version to `FastAPI` (`openvideo_server/main.py:280`), and the dependency uses `Header()` (`openvideo_server/api/dependencies.py:110`), which generates an optional header parameter. No test currently exercises `/openapi.json`.
- Impact: No wire behavior changes. The generated schema gains a security scheme, per-operation security, and documented failure responses; work is localized to `create_app` plus a helper and tests. Future routes still need correct status metadata or the transform will omit their failures.
- Default: Leave this blocker OPEN and make no code change if I do not answer this session.
- Resolution: RESOLVED 2026-12-03 (decision A) — added `openvideo_server/api/openapi.py`, wired `install_openapi(app)` in `openvideo_server/main.py`, and added `tests/unit/test_openapi.py` parity coverage.
- Decision: A — custom `openapi()` transform.
- Severity: blocker (resolved)

### Generated baseline omits hidden routes and the legacy thumbnail query

- Where: `openvideo_server/api/routes_auth.py:83`, `openvideo_server/api/routes_media.py:144`, `openvideo_server/api/routes_media.py:181`.
- What: `GET /pair`, `GET /api/v1/thumbnails/{media_id}`, and `GET /api/v1/download/{media_id}` are callable but have `include_in_schema=False`; the legacy thumbnail route also accepts a `size` query that it ignores.
- Evidence: The three decorators set `include_in_schema=False`; `get_thumbnail_legacy` accepts `size: int | None` and immediately discards it.
- Impact: Clients relying on generated documentation cannot discover these routes, and older clients may send `size` with no documented effect.
- Options: (a) Keep them hidden and mark them deprecated in the canonical spec; (b) remove them after a deprecation window.
- Recommendation: (a) now; schedule (b) once legacy clients are gone.
- Severity: should-fix

### Generated baseline documents only 202 for download creation

- Where: `openvideo_server/api/routes_downloads.py:155` (`POST /api/v1/downloads`).
- What: The route declares `status_code=202` but returns `200` when an active deduplicated job already exists; the generated spec lists only `202`.
- Evidence: The handler returns `202 if result.created else 200` and always sets `Location`.
- Impact: Generated clients may treat `200` as an undocumented success or fail to decode it.
- Options: (a) Document both `200` and `202`; (b) always return `202` and put reuse in the body.
- Recommendation: (a), because changing the status would break existing clients.
- Severity: should-fix

### Generated baseline leaves binary 200 responses untyped

- Where: `openvideo_server/api/routes_media.py:177`, `openvideo_server/api/routes_downloads.py:189`, `openvideo_server/api/routes_playback.py:285`, `openvideo_server/api/routes_subtitles.py:37`.
- What: The baseline gives these `200` responses an empty schema and no media type; the canonical spec supplies the actual media types and range headers.
- Evidence: The baseline response objects for stream, download, HLS, subtitle, and thumbnail operations contain no `content` schema.
- Impact: Generated clients cannot infer that these endpoints return bytes rather than JSON.
- Options: (a) Document each binary response explicitly in the canonical spec; (b) rely on a hand-written client for media routes.
- Recommendation: (a), and add matching OpenAPI metadata to the server.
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

### No single error envelope

- Where: `openvideo_server/api/dependencies.py:165` (401), `openvideo_server/api/routes_downloads.py:202` (409 object), `openvideo_server/api/routes_downloads.py:306` (429/503 object), `openvideo_server/api/routes_auth.py:118` (429 string), `openvideo_server/main.py:107` and `:136` (new handlers), and every `HTTPException` that passes a string.
- What: Failure bodies use FastAPI's `{"detail": ...}` wrapper, but `detail` is a string for most failures, an object `{code, message}` for download queue/limit failures, and an array for request-validation failures.
- Evidence: `_unauthorized()` returns a string; download `_request_error()` returns objects; Pydantic validation returns `HTTPValidationError.detail` arrays; the 409 file-not-ready path returns `{code, message}`.
- Impact: A Swift `Codable` error type cannot decode all failures with one shape, and the client must branch on status before decoding `detail`. Implementing one envelope is a breaking change across every error path and requires custom exception handlers, spec/type updates, and test updates.
- Options: (a) Introduce one envelope such as `{"error": {"code": "...", "message": "...", "details": ...}}`; (b) keep the union and publish it as the contract; (c) keep top-level `detail` but make it an object with `code`, `message`, and `details`.
- Recommendation: Adopt one `{"error": {"code", "message", "details"}}` envelope for all non-2xx responses, using status-derived codes and preserving download `code` values in `error.code`.
- Rationale: There is no custom exception handler in `openvideo_server/main.py`; FastAPI defaults emit `detail` strings while `openvideo_server/api/routes_downloads.py:202` and `:306` emit `detail` objects, and `tests/unit/test_auth_routes.py:190` already asserts the string form.
- Default: Leave this blocker OPEN and make no code change if I do not answer this session.
- Resolution: RESOLVED 2026-12-03 (decision A) — added handlers in `openvideo_server/main.py:107` and `:136`; every non-2xx response now uses `{"error": {"code", "message", "details"}}`, including the loopback 403 at `openvideo_server/main.py:395`.
- Decision: A — single `error` envelope.
- Severity: blocker (resolved)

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

### Device identifier has two field names — RESOLVED

- Where: `openvideo_server/api/routes_auth.py:52-57` (`PairedDeviceResponse`) and `openvideo_server/api/routes_auth.py:59-63` (`DeviceInfo`); affects `POST /api/v1/auth/pair` versus `GET /api/v1/auth/devices`.
- What: Pairing returns the new device identifier as `device_id`, while listing returns the same identifier as `id`.
- Evidence: `PairedDeviceResponse(device_id=device.id, ...)` and `DeviceInfo(id=device.id, ...)`.
- Impact: A Swift model cannot reuse one device type, and a client that stores `device_id` from pairing must map it to `id` for revocation.
- Options: (a) Rename pairing's `device_id` to `id`; (b) keep both names and document the mapping.
- Recommendation: (a), rename `PairedDeviceResponse.device_id` to `id`; keep the `DELETE /api/v1/auth/devices/{device_id}` path parameter unchanged.
- Rationale: `SourceSummary` already uses `id` (`openvideo_server/core/browser.py:118`), `DeviceInfo` uses `id`, and the database primary key is `paired_devices.id` (`openvideo_server/storage/migrations.py:5`); only the pairing response is the outlier. `tests/unit/test_auth_routes.py:343-344` already asserts the list `id` equals the pairing `device_id`, so the test change is mechanical.
- Impact: BREAKING for clients that read `device_id` from `POST /api/v1/auth/pair`; they must read `id`. Auth, revocation, and storage are unchanged. Work is one Pydantic field, the spec/types, and auth-route tests.
- Default: Leave this blocker OPEN and make no code change if I do not answer this session.
- Resolution: RESOLVED — decision A. `PairedDeviceResponse.device_id` renamed to `id`; contract v3.0.0. The `DELETE` path parameter remains `device_id`.
- Severity: blocker

### Root browse IDs are source IDs, but directory browse expects opaque directory IDs — RESOLVED

- Where: `openvideo_server/api/routes_sources.py:126-134` (root items) and `openvideo_server/api/routes_sources.py:94-110` (`GET /api/v1/browse/{directory_id}`), backed by `openvideo_server/core/browser.py:388-393`.
- What: At `/api/v1/browse?path=/`, each `BrowseItem.id` is a configured source ID, but `GET /api/v1/browse/{directory_id}` resolves only browser-issued opaque identifiers.
- Evidence: Root items set `id=source.id`; `browse_directory` calls `browser.browse_directory(directory_id)`, which calls `_resolve_identifier()` and raises `InvalidIdentifierError` for an unknown ID. Source IDs are not registered in that identifier store.
- Impact: A client that follows the natural `id` field from a root listing into `/api/v1/browse/{directory_id}` gets `404 Directory not found`; it must instead use the root item's `path` with `/api/v1/browse?path=...`.
- Options: (a) Make root `BrowseItem.id` the opaque directory identifier for the source root; (b) keep the source ID and document that root items are not directory-addressable.
- Recommendation: (a), because `id` should be usable as the `directory_id` path parameter in every browse listing.
- Rationale: `Browser.browse_source()` already derives the root identifier with `self._identifier(source.id, PurePosixPath())` (`openvideo_server/core/browser.py:198-204`) and the constructor registers that same identifier (`openvideo_server/core/browser.py:170-175`), so the route can return an already-valid opaque ID without changing resolution. `tests/unit/test_sources_route.py:166-183` currently pins `id` to `"films"` and will need updating; `test_browse_directory_accepts_opaque_identifier` already exercises the opaque path.
- Impact: BREAKING for clients that treat the root `id` as the configured source ID; they should use `path` or the source list for that value. Root navigation by `id` starts working. Work is one browser accessor, the root item assignment, a spec description, and one test.
- Default: Leave this blocker OPEN and make no code change if I do not answer this session.
- Resolution: RESOLVED — decision A. Root `BrowseItem.id` now returns the source root's opaque directory identifier; `path` remains `/source_id`. Contract v4.0.0.
- Severity: blocker

### Browse and directory listings use different field names

- Where: `openvideo_server/api/routes_sources.py:32-39` (`BrowseListing`) and `openvideo_server/core/browser.py:108-115` (`DirectoryListing`); affects `GET /api/v1/browse` and `GET /api/v1/browse/{directory_id}` versus `GET /api/v1/sources/{source_id}/browse`.
- What: One endpoint family returns `items`, `total`, and no `source_id`/`directory_id`; the other returns `entries`, `total_entries`, `source_id`, and `directory_id`.
- Evidence: The two Pydantic models use different field names for the same list and count concepts.
- Impact: A Swift client needs two listing models and cannot share pagination or cell code without adapters.
- Options: (a) Unify all three listing endpoints on `BrowseListing`/`BrowseItem`; (b) keep both shapes and document which endpoint returns which.
- Recommendation: (a), using `BrowseListing` (`items`, `total`, `path`, `parent_path`) for every listing and adding nullable `source_id`/`directory_id` to the envelope.
- Rationale: `/api/v1/browse` is the primary path-addressed client surface and already returns `BrowseListing` (`openvideo_server/api/routes_sources.py:70-110`); `DirectoryListing` is only exposed by the two source/directory routes (`openvideo_server/api/routes_sources.py:53-105`) and internally by `Browser` (`openvideo_server/core/browser.py:108-115`). Converting at the route boundary lets `Browser` keep its internal model while the public contract has one listing shape.
- Impact: BREAKING for `/api/v1/sources/{source_id}/browse` and `/api/v1/browse/{directory_id}`: `entries` becomes `items`, `total_entries` becomes `total`, each item gains `path`, and the envelope gains `path`/`parent_path` plus nullable `source_id`/`directory_id`. Root `/api/v1/browse?path=/` gains nullable `source_id`/`directory_id`. This also forces one item representation, so it settles the kind-enum and timestamp blockers in the same shape; I recommend the existing `BrowseItem` values (`folder|video|audio|image|other`, RFC 3339) because they are the primary path contract. Work is route-level conversion, two browser accessors for logical paths, and spec/types/test updates.
- Resolution: RESOLVED — decision A. All three listing endpoints return `BrowseListing`/`BrowseItem`; `BrowseListing` gains nullable `source_id` and `directory_id`, and `Browser` keeps its internal `DirectoryListing`. Contract v5.0.0.
- Default: Leave this blocker OPEN and make no code change if I do not answer this session.
- Severity: blocker (resolved)

### Browse item kind and directory entry kind use different enum values

- Where: `openvideo_server/api/routes_sources.py:27` (`BrowseItem.kind`) and `openvideo_server/core/browser.py:92-97` (`EntryKind`).
- What: Browse uses `folder|video|audio|image|other`; directory entries use `directory|video|audio|image|file`.
- Evidence: `_app_kind()` maps `EntryKind.DIRECTORY` to `"folder"` and `EntryKind.FILE` to `"other"` before building `BrowseItem`.
- Impact: A client cannot use one enum for both browse responses, and `file` becomes `other` only on one path.
- Options: (a) Use one enum everywhere; (b) keep the app-facing enum and document the mapping.
- Recommendation: (a), using `folder|video|audio|image|other`; ordinary files map to `other`.
- Resolution: RESOLVED — decision A on the unified listing shape. All listings now use `BrowseItem.kind` with `folder|video|audio|image|other`; `EntryKind.FILE` maps to `other`. Contract v5.0.0. If a distinct `file` value is needed, reopen as a new decision.
- Severity: blocker (resolved)

### Browse item timestamps are ISO strings but directory entry timestamps are epoch integers

- Where: `openvideo_server/api/routes_sources.py:29` (`BrowseItem.modified_at`) and `openvideo_server/core/browser.py:105` (`DirectoryEntry.modified_at`); conversion at `openvideo_server/api/routes_sources.py:163`.
- What: `BrowseItem.modified_at` is a `datetime` serialized as RFC 3339; `DirectoryEntry.modified_at` is an integer Unix timestamp.
- Evidence: The route builds `datetime.fromtimestamp(entry.modified_at, tz=UTC)` for browse items and returns the raw integer for directory entries.
- Impact: Swift date decoding differs by endpoint, and a shared media cell cannot decode both without a custom decoder.
- Options: (a) Use RFC 3339 everywhere; (b) use epoch integers everywhere; (c) keep both and document per endpoint.
- Recommendation: (a) RFC 3339 everywhere; nullable for virtual root items.
- Resolution: RESOLVED — decision A on the unified listing shape. All listing timestamps are RFC 3339 UTC (`BrowseItem.modified_at`, nullable for virtual root items); the epoch integer form is removed from the public contract. Contract v5.0.0.
- Severity: blocker (resolved)

### History and playback-progress timestamps use different encodings

- Where: `openvideo_server/api/routes_history.py:48` (`HistoryItem.updated_at`) and `openvideo_server/api/routes_history.py:57` (`PlaybackProgressResponse.updated_at`).
- What: The history list returns `updated_at` as an RFC 3339 datetime; the progress update response returns it as an integer Unix timestamp.
- Evidence: `HistoryItem` declares `updated_at: datetime` and the route converts with `datetime.fromtimestamp(...)`; `PlaybackProgressResponse` declares `updated_at: int`. The database stores the same concept as `playback_history.updated_at INTEGER` (`openvideo_server/storage/migrations.py:19`).
- Impact: The same concept changes type between two adjacent history endpoints, forcing a client-side split model.
- Options: (a) Use one encoding for both; (b) keep both and document the difference.
- Recommendation: (a), RFC 3339 UTC for both endpoints.
- Rationale: `HistoryItem` already emits RFC 3339 via `datetime.fromtimestamp(row.updated_at, tz=UTC)` and its test parses the value with `datetime.fromisoformat` (`tests/unit/test_history_routes.py:205`); browse now uses RFC 3339 for the same display concept. `PlaybackProgressResponse` is the outlier at `updated_at: int`.
- Impact: BREAKING for `PUT /api/v1/history/{media_id}`: `updated_at` changes from integer epoch seconds to an RFC 3339 string. The Swift model changes from `Int` to `Date`/`String`; the DB column stays `INTEGER`, so no migration is needed. Work is one model/route change plus spec/types/tests.
- Resolution: RESOLVED — decision A. `PlaybackProgressResponse.updated_at` is now an RFC 3339 UTC string; the database column remains `INTEGER`. Contract v6.0.0.
- Default: Leave this blocker OPEN and make no code change if I do not answer this session.
- Severity: blocker (resolved)

### Playback quality is unconstrained while download quality is an enum

- Where: `openvideo_server/api/routes_playback.py:71` (`PlaybackSessionRequest.quality`) and `openvideo_server/api/routes_downloads.py:57` (`DownloadCreateRequest.quality`).
- What: Playback accepts any string up to 32 characters and silently maps unknown values to `auto`; download accepts only `low|medium|high` or `null`.
- Evidence: Playback uses `quality: str | None = Field(default=None, max_length=32)`; download uses `Literal["low", "medium", "high"] | None`.
- Impact: A client cannot reuse one quality selector, and a typo in playback silently changes behavior while the same typo in download returns `422`.
- Options: (a) Define one shared quality enum; (b) keep playback free-form and document the accepted aliases.
- Recommendation: (a), using one shared `low|medium|high` enum with `null` meaning the server default, and reject other playback strings.
- Rationale: Download already enforces `Literal["low", "medium", "high"] | None` (`openvideo_server/api/routes_downloads.py:57`), while playback accepts any string and silently falls back to `auto` for unknown values (`openvideo_server/core/session_manager.py:111-123`). The playback aliases are undocumented and overlap with download without matching its semantics.
- Impact: BREAKING for `POST /api/v1/playback/session`: clients sending `360p`, `720p`, `1080p`, `auto`, `4k`, or the other aliases will receive `422` instead of a rendition. The Swift client can use one enum for both endpoints; work covers the request model, resolver, tests, spec, and types.
- Resolution: RESOLVED — decision A. Both endpoints now use `low|medium|high`; playback rejects every other value with `422`. Contract v7.0.0.
- Default: Leave this blocker OPEN and make no code change if I do not answer this session.
- Severity: blocker (resolved)

### Playback and download quality aliases disagree

- Where: `openvideo_server/core/session_manager.py` (`resolve_quality`) and `openvideo_server/media/downloads.py:256-262` (`_quality_preset`).
- What: Playback previously mapped aliases such as `low`/`sd` to `480p`, `medium`/`hd` to `720p`, and `high`/`fhd`/`4k` to `1080p`; download maps `low`/`480p`/`540p` to low, `high`/`1080p`/`1440p`/`2160p`/`4k` to high, and everything else to medium.
- Evidence: The two tables overlapped but disagreed on `540p` and `720p` handling, and download had no `auto`/`original`/`source` aliases.
- Impact: The same quality string could select different renditions depending on whether the client streamed or downloaded.
- Options: (a) Share one resolver; (b) document the two domains separately.
- Recommendation: (a), using the shared `low|medium|high` enum.
- Resolution: RESOLVED by blocker 9. Playback rejects aliases with `422`, and only `low|medium|high` reach both endpoints. Contract v7.0.0.
- Severity: should-fix (resolved)

## Endpoint Behavior and Gaps

### Download creation returns 200 for reuse and 202 for a new job

- Where: `openvideo_server/api/routes_downloads.py:155` (`POST /api/v1/downloads`).
- What: The endpoint has two success statuses with the same body shape, and only the `Location` header is common.
- Evidence: The handler returns `202 if result.created else 200` and sets `Location` in both cases.
- Impact: A client that checks only for `202` will treat a reused job as a failure.
- Options: (a) Document both; (b) collapse to one status.
- Recommendation: (a), because the distinction is useful and already shipped.
- Severity: should-fix

### Download job status is an untyped string

- Where: `openvideo_server/api/routes_downloads.py:66` (`DownloadJobResponse.status`).
- What: The model declares `status: str`, not a `Literal`, so the contract cannot enumerate the actual states.
- Evidence: The download manager uses `queued`, `converting`, `ready`, `failed`, `canceled`, and `expired`, but the response model does not constrain them.
- Impact: Swift clients must treat status as an open string and cannot exhaustively switch without a fallback.
- Options: (a) Change the model to a `Literal`/`StrEnum`; (b) keep `string` and list known values in the description.
- Recommendation: (a) in the next version; the current spec documents the known values in the field description.
- Severity: should-fix

### History and download lists have no pagination

- Where: `openvideo_server/api/routes_history.py:112-114` (`GET /api/v1/history`) and `openvideo_server/api/routes_downloads.py:175-177` (`GET /api/v1/downloads`).
- What: Both endpoints return unbounded arrays and define no cursor, limit, or offset.
- Evidence: `list_history` returns `HistoryListing(items=items)` and `list_downloads` returns `list[DownloadJobResponse]` with no query parameters.
- Impact: A long-lived device can receive an arbitrarily large response, and a client cannot request the next page or resume after a dropped connection.
- Options: (a) Add `limit`/`offset` or a cursor; (b) add a cursor with a documented opaque format.
- Recommendation: (a) for symmetry with browse, then (b) if history grows beyond a few hundred rows.
- Severity: blocker

### History silently drops unavailable media

- Where: `openvideo_server/api/routes_history.py:118-130` (`GET /api/v1/history`).
- What: Rows whose media can no longer be resolved are skipped, so the response is shorter than the stored history without any indication.
- Evidence: The loop catches `BrowserError` and `continue`s; `HistoryListing` has no `total` or `skipped` count.
- Impact: A client cannot tell whether history is complete or whether a source is temporarily unavailable, and the list can change size between polls.
- Options: (a) Include unavailable entries with a status flag; (b) add a `skipped`/`total` count; (c) keep dropping and document it.
- Recommendation: (a), because it preserves stable identity and lets the client show an unavailable item.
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

### Binary endpoints have dynamic Content-Type

- Where: `openvideo_server/api/routes_media.py:41` (`_media_type_for`), `openvideo_server/api/routes_downloads.py:257` (artifact response), and `openvideo_server/api/routes_playback.py:320` (HLS segment response).
- What: The actual `Content-Type` is guessed from the file extension (or fixed per segment), while the canonical spec uses `application/octet-stream` for direct media and download artifacts.
- Evidence: `_media_type_for()` calls `mimetypes.guess_type()` with an `audio/mp4` override; HLS segments are returned as `video/mp4`; the spec cannot enumerate every possible file extension.
- Impact: A generated client may not know the response is playable media; a Swift client using `AVPlayer` generally ignores this, but a generic downloader may not.
- Options: (a) Document `application/octet-stream` as the conservative type; (b) list the common media types per endpoint; (c) add a response header such as `X-Content-Type`.
- Recommendation: (a) for the contract, with (b) in endpoint descriptions.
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
