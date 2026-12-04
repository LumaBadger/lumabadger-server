# Open Questions

Contract version `11.0.0` documents current behavior as of server `0.0.1.dev114+gb4237f1aa`. The canonical spec is `contracts/openapi.yaml`; this file records conflicts, gaps, and review decisions. Nothing here has been silently fixed.

## Endpoint Behavior and Gaps

### Global history branch is unreachable

- Where: `openvideo_server/api/routes_history.py:115-118` and `openvideo_server/api/dependencies.py:110` (`require_pairing=True`).
- What: The route has a `device is None` branch that queries global history, but the auth dependency is always created with `require_pairing=True`, so `device` is never `None`.
- Evidence: `create_auth_router` passes `require_pairing=True`; `GET /api/v1/history` always receives an `AuthContext`.
- Impact: The documented "global history" behavior cannot be exercised, and the branch can rot.
- Options: (a) Remove the dead branch; (b) expose a separate admin/global endpoint.
- Recommendation: (a) unless a global view is a planned feature.
- Severity: nice-to-have

### Client capability normalization is not expressible in OpenAPI

- Where: `openvideo_server/api/capabilities.py:15-21`.
- What: The model strips, casefolds, removes a leading dot, and deduplicates capability strings; OpenAPI can only declare string arrays with `uniqueItems`.
- Evidence: `field_validator` normalizes each value; the response/request schema cannot encode casefolding or dot removal.
- Impact: A client may send `H264` or `.mp4` and get behavior it cannot predict from the schema alone.
- Options: (a) Document normalization and recommend lowercase values; (b) make the API reject non-normalized values.
- Recommendation: (a), because normalization is already shipped.
- Severity: nice-to-have
