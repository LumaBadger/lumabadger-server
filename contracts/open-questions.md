# Open Questions

Contract version `11.0.0` documents current behavior as of server `0.0.1.dev114+gb4237f1aa`. The canonical spec is `contracts/openapi.yaml`; this file records conflicts, gaps, and review decisions. Nothing here has been silently fixed.

## Baseline Differences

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

### Admin API is outside the public contract

- Where: `openvideo_server/admin/server.py:25-64` (private Unix-socket admin app).
- What: The admin app has its own routes and no application-layer bearer auth; it is protected by a `0600` Unix socket rather than the public HTTP auth layer.
- Evidence: `AdminServer` serves a second ASGI app on a Unix domain socket and sets `SOCKET_MODE = 0o600`.
- Impact: A client cannot reach it over the public HTTP API, so including it would create a false contract.
- Options: (a) Keep it out of the public spec and document the transport boundary; (b) expose a separately versioned admin contract.
- Recommendation: (a).
- Severity: nice-to-have

## Endpoint Behavior and Gaps

### Global history branch is unreachable

- Where: `openvideo_server/api/routes_history.py:115-118` and `openvideo_server/api/dependencies.py:110` (`require_pairing=True`).
- What: The route has a `device is None` branch that queries global history, but the auth dependency is always created with `require_pairing=True`, so `device` is never `None`.
- Evidence: `create_auth_router` passes `require_pairing=True`; `GET /api/v1/history` always receives an `AuthContext`.
- Impact: The documented "global history" behavior cannot be exercised, and the branch can rot.
- Options: (a) Remove the dead branch; (b) expose a separate admin/global endpoint.
- Recommendation: (a) unless a global view is a planned feature.
- Severity: nice-to-have

### Docs understate source fields and browse kinds

- Where: `docs/api.md:21` (`GET /api/v1/sources`) and `docs/api.md:24` (`GET /api/v1/browse/{directory_id}`).
- What: The docs say sources return `id` and `name`, but the model also returns `read_only`; the docs say directory contents include subfolders, video, and audio, but the model also returns image and file entries.
- Evidence: `SourceSummary` includes `read_only`; `DirectoryEntry.kind` includes `image` and `file`.
- Impact: A client built from the docs may ignore `read_only` and fail to render image/file entries.
- Options: (a) Update the docs; (b) point the docs at the canonical spec.
- Recommendation: (a), then (b).
- Severity: nice-to-have

### Client capability normalization is not expressible in OpenAPI

- Where: `openvideo_server/api/capabilities.py:15-21`.
- What: The model strips, casefolds, removes a leading dot, and deduplicates capability strings; OpenAPI can only declare string arrays with `uniqueItems`.
- Evidence: `field_validator` normalizes each value; the response/request schema cannot encode casefolding or dot removal.
- Impact: A client may send `H264` or `.mp4` and get behavior it cannot predict from the schema alone.
- Options: (a) Document normalization and recommend lowercase values; (b) make the API reject non-normalized values.
- Recommendation: (a), because normalization is already shipped.
- Severity: nice-to-have

### Device name trimming and blank rejection are not expressible in OpenAPI

- Where: `openvideo_server/api/routes_auth.py:45-49` (`PairRequest.device_name` validator).
- What: The server strips leading/trailing whitespace and rejects a value that becomes empty; the field itself is only `min_length=1`, `max_length=128`.
- Evidence: `normalize_device_name` calls `value.strip()` and raises `ValueError("device_name cannot be blank")`.
- Impact: A client can send a whitespace-only name that passes the schema but returns `422`.
- Options: (a) Document the trim/blank rule; (b) reject whitespace-only values in the schema with a pattern.
- Recommendation: (a); the canonical spec uses `x-validation` rather than an approximate regex.
- Severity: nice-to-have
