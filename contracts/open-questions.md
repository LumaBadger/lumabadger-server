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
