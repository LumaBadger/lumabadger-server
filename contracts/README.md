# API Contract

This directory owns the public HTTP contract for LumaBadger Server. The local
admin application runs on a private Unix domain socket and is intentionally not
part of this contract.

## Artifacts

| File | Role |
|---|---|
| `openapi.yaml` | Canonical OpenAPI 3.1 contract. This is the source of truth. |
| `types.ts` | TypeScript mirror of the request, response, and shared schemas. |
| `CHANGELOG.md` | Contract version history and the decisions behind each change. |
| `open-questions.md` | Unresolved contract gaps and questions. Remove an item when it is settled. |
| `../docs/api.md` | Human-readable API reference. It must agree with the canonical spec. |
| `../DOWNLOAD_CLIENT.md` | Non-normative companion guide for the download job lifecycle and retry guidance. The canonical download contract is the download operations in `openapi.yaml`. |

The running server serves its generated document at `/openapi.json`, with
interactive documentation at `/docs` and `/redoc`. The generated document is not
the source of truth; `contracts/openapi.yaml` is.

## When to update the contract

Update the contract in the same change as any public API change, including:

- adding, removing, or renaming a route;
- changing a request or response field, type, nullability, default, or enum;
- changing an authentication or authorization requirement;
- adding or changing a status code, response header, or error `code`;
- changing a capability advertised by `GET /api/v1/server/info`;
- changing a client-visible job state, retry rule, or expiry rule.

Documentation-only clarifications that do not change the wire contract still
get a `contracts/CHANGELOG.md` entry so clients can tell which revision of the
document they are reading.

## Change checklist

1. Update `openapi.yaml`.
2. Update `types.ts` when a schema changed.
3. Update `docs/api.md` when behavior or usage changed.
4. Update the download operations in `openapi.yaml` first; update
   `../DOWNLOAD_CLIENT.md` only as a companion guide when the canonical download
   contract changed.
5. Add a `contracts/CHANGELOG.md` section with the new contract version, date,
   summary, and decisions.
6. Remove resolved entries from `open-questions.md` and add new ones as needed.
7. Bump `capability_version` only when clients must gate a feature on the new
   behavior. Do not bump it for documentation-only changes.
8. Run the contract parity test.

## Versioning

`info.version` in `openapi.yaml` is the contract version and must match the
top `CHANGELOG.md` heading. Use:

- **MAJOR** for a breaking wire or schema change;
- **MINOR** for a backward-compatible addition;
- **PATCH** for documentation, descriptions, or other clarifications that do
  not change the wire contract.

`info.x-server-version` records the server package version used when the
document was generated. It is informational and is not the contract version.

`capability_version` is separate from the contract version. It is the value
clients compare to decide whether the server supports a feature. Bump it only
when the client must change behavior, not for every contract edit.

## Verification

Run the OpenAPI parity test:

```bash
uv run pytest tests/unit/test_openapi.py -q
```

For broader confidence, run the unit suite:

```bash
uv run pytest tests/unit -q
```

The parity test compares the generated `/openapi.json` against
`contracts/openapi.yaml` for security, error responses, and documented schemas.
