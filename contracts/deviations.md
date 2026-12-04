# Contract Deviations and Ambiguities — API v11.0.2

## D1 — Playback response is a discriminated `oneOf` union — RESOLVED (OUT OF SCOPE)

- Spec location: `contracts/openapi.yaml:505-512` (`POST /api/v1/playback/session` 201 response), schemas at `contracts/openapi.yaml:1312-1329` (`DirectPlaybackResponse`) and `contracts/openapi.yaml:1451-1472` (`HlsPlaybackResponse`).
- Problem: The 201 response is a `oneOf` with an explicit `mode` discriminator. This is valid OpenAPI and unambiguous on the wire, but it is not representable as one synthesized Swift `Codable` struct. A client must inspect `mode` before choosing the concrete shape.
- Evidence: `mode` is `const: direct` or `const: hls`, and the response mapping names both schemas. The client therefore decodes a private mode envelope and then decodes the matching public response model.
- Proposed spec change: None required for correctness. If generated-client ergonomics matter to the server team, publish one response object with `mode` plus optional mode-specific fields, or keep the union and treat the envelope as an expected client responsibility.
- Client impact: `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:6` and `:214` handle the envelope and expose `PlaybackSession`. No server-side fix is needed for this item.
- Recommendation: OUT OF SCOPE
- Rationale: The server declares `PlaybackSessionResponse` as a Pydantic discriminated union over `DirectPlaybackResponse | HlsPlaybackResponse` with `Field(discriminator="mode")` (`openvideo_server/api/routes_playback.py:111-114`) and uses it as the 201 `response_model` (`:128-132`). The concrete models declare `Literal["direct"]` and `Literal["hls"]` (`:90-108`), matching the spec's `oneOf` plus discriminator at `contracts/openapi.yaml:505-512`. The limitation is Swift `Codable` synthesis, not a wire or spec mismatch.
- Proposed spec change: None; keep the discriminated union as-is.
- Impact: No server or contract change. Other clients already receive an unambiguous `mode`-tagged payload. Flattening the response would be a breaking wire change with no server benefit.
- Default: Leave D1 OPEN with no code or spec change.
- Resolution: OUT OF SCOPE (2026-12-04). Closed with no server or spec change; the client handles the valid discriminated union.

## No other open deviations

D2 (`BrowseListing.limit` nullable) was resolved by contract v11.0.2 and removed. No additional undocumented endpoint, field, enum, request body, response schema, or status code is used by the client. Closed enums fail decoding, open capability strings remain strings, and error responses use the single documented envelope.
