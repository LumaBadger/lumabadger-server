# Contract Deviations and Ambiguities — API v11.0.2

## D1 — Playback response is a discriminated `oneOf` union — RESOLVED (OUT OF SCOPE)

- Spec location: `contracts/openapi.yaml:505-512` (`POST /api/v1/playback/session` 201 response), schemas at `contracts/openapi.yaml:1312-1329` (`DirectPlaybackResponse`) and `contracts/openapi.yaml:1451-1472` (`HlsPlaybackResponse`).
- Problem: The 201 response is a `oneOf` with an explicit `mode` discriminator. This is valid OpenAPI and unambiguous on the wire, but it is not representable as one synthesized Swift `Codable` struct. A client must inspect `mode` before choosing the concrete shape.
- Evidence: `mode` is `const: direct` or `const: hls`, and the response mapping names both schemas. The client therefore decodes a private mode envelope and then decodes the matching public response model.
- Proposed spec change: None required for correctness. If generated-client ergonomics matter to the server team, publish one response object with `mode` plus optional mode-specific fields, or keep the union and treat the envelope as an expected client responsibility.
- Client impact: `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:6` and `:214` handle the envelope and expose `PlaybackSession`. No server-side fix is needed for this item.
- Recommendation: OUT OF SCOPE
- Rationale: The server declares `PlaybackSessionResponse` as a Pydantic discriminated union over `DirectPlaybackResponse | HlsPlaybackResponse` with `Field(discriminator="mode")` (`openvideo_server/api/routes_playback.py:111-114`) and uses it as the 201 `response_model` (`:128-132`). The concrete models declare `Literal["direct"]` and `Literal["hls"]` (`:90-108`), which matches the spec's `oneOf` plus discriminator at `contracts/openapi.yaml:505-512`. The limitation is Swift `Codable` synthesis, not a wire or spec mismatch.
- Proposed spec change: None; keep the discriminated union as-is.
- Impact: No server or contract change. Other clients already receive an unambiguous `mode`-tagged payload. Flattening the response would be a breaking wire change with no server benefit.
- Default: Leave D1 OPEN with no code or spec change.

## D2 — `BrowseListing.limit` is nullable while other list envelopes are not — RESOLVED (SPEC BUG)

- Spec location: `contracts/openapi.yaml:1236-1265` (`BrowseListing`), compared with `contracts/openapi.yaml:1431-1450` (`HistoryListing`) and `DownloadListing` at `contracts/openapi.yaml:1404-1420`.
- Problem: `BrowseListing.limit` is declared as `type: [integer, "null"]` with `default: 200`, while `HistoryListing.limit` and `DownloadListing.limit` are required non-null integers with the same default. The contract does not explain when browse would return `null`, so pagination consumers cannot rely on a consistent invariant.
- Evidence: All three listings require `limit`, but only `BrowseListing` permits an explicit JSON `null`. The client now models browse `limit` as optional while history and download `limit` remain non-optional integers.
- Proposed spec change: Make `BrowseListing.limit` a non-null integer with `default: 200`, matching the other list envelopes. If `null` is intentional for the virtual root or an unbounded listing, document that condition and add a corresponding regression test.
- Client impact: `Packages/OpenVideoKit/Sources/OpenVideoCore/MediaSource.swift:21` accepts `null` for browse and preserves the value when present. No client workaround or dual decoding path is used. A server-side contract clarification is still needed.
- Recommendation: SPEC BUG
- Rationale: Every browse HTTP handler declares `limit: int = Query(default=200, ge=1, le=1000)` and passes it into the browser (`openvideo_server/api/routes_sources.py:58-64`, `:73-81`, `:94-102`). The virtual-root branch also sets `limit=limit` (`:141-150`). The internal `DirectoryListing.limit` can be `None` (`openvideo_server/core/browser.py:246-257`, `:297-304`), but that state is unreachable through HTTP, so the server never returns `limit: null`.
- Proposed spec change: In `contracts/openapi.yaml`, change `BrowseListing.limit` at lines 1260-1262 from `type: [integer, "null"]` to `type: integer`; keep `default: 200`. Mirror the change in `contracts/types.ts` if it represents the nullable field.
- Impact: No wire change. Generated clients get a non-optional integer, matching history and download listings. Cost is a small spec/types/docs update plus a regression assertion.
- Default: Leave D2 OPEN; no code or spec change.
- Resolution: SPEC BUG (2026-12-04). Tightened `BrowseListing.limit` to a non-null integer and released contract 11.0.2.

## No other deviations

No additional undocumented endpoint, field, enum, request body, response schema, or status code is used by the client. Closed enums fail decoding, open capability strings remain strings, and error responses use the single documented envelope.
