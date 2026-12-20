# Download Client Contract

This document is a non-normative companion guide for the offline conversion API. The
canonical machine-readable contract is the download operations in
[`contracts/openapi.yaml`](contracts/openapi.yaml) — job creation (`202` for a
new job, `200` for a reused active one), polling, artifact download,
acknowledge, and cancel. This page explains the job lifecycle and the decisions
a client must make. If the two disagree, the OpenAPI document wins.

All download routes require `Authorization: Bearer <device-token>`. Jobs are
owned by the authenticated device and are never shared between devices.

## Job lifecycle

`POST /api/v1/downloads` accepts:

```json
{
  "media_id": "opaque-media-id",
  "quality": "720p",
  "client_capabilities": {
    "video_codecs": ["h264"],
    "audio_codecs": ["aac"],
    "containers": ["mp4"]
  }
}
```

`media_id` is required. `quality` is optional and is one of `480p`, `720p`, or
`1080p`; `null` requests the Original file. The old `low`, `medium`, and `high`
values are rejected with `422` and are not aliases. The value is a maximum output
height for video and the server never upscales; audio-only media ignores it.
`client_capabilities` is optional; omitted arrays mean the client
declared no support for that category. Capability values are normalized the
same way as playback sessions: surrounding whitespace is stripped, values are
casefolded, leading dots are removed, and duplicates are collapsed. Send
lowercase values without a leading dot.

The response is a `DownloadJobResponse` with either status:

| Status | Meaning |
|---|---|
| `202` | A new conversion job was queued. |
| `200` | An active job for the same device, media, source fingerprint, and resolved profile was reused. |

Both responses carry the same body shape and a relative `Location` header
pointing at the job resource, for example
`Location: /api/v1/downloads/6f1c...`. Clients should treat the response body as
authoritative and use the returned `id`.

The server probes the source and resolves a copy, remux, or encode plan. A
compatible source at or below an explicit ceiling may be copied or remuxed; an
above-ceiling source is scaled down and re-encoded. An incompatible source below
the ceiling is encoded at its source resolution without upscaling. The server
copies compatible audio and encodes incompatible audio to AAC. Video artifacts
are H.264/AAC MP4; audio-only artifacts are M4A. A job is deduplicated only while
it is non-terminal, and its identity includes the requested rendition and
resolved output height. After a job is acknowledged, canceled, failed, or
expired, a later request starts a new conversion.

The direct Original download route (`GET /api/v1/media/{media_id}/download`
or the legacy alias) is a separate fast path and does not honor `quality`. Use
the download job endpoint for `480p`, `720p`, `1080p`, and for any source that
needs remux or encode.

Gate the download-job UI on the `download_jobs` capability from
`GET /api/v1/server/info`. The server advertises `download_jobs` and
`download_quality_renditions` only while offline conversion is operational:
ffmpeg and ffprobe are available and the download cache has free disk space
above the configured `download.disk_buffer_percent` buffer. The server
recomputes that readiness on every `/info` request, so the capability can
disappear between the probe and the create request. A missing capability means
the server cannot start a conversion right now; the direct Original download
route is still available.

`status` is a closed enum:

- `queued`
- `converting`
- `ready`
- `failed`
- `canceled`
- `expired`

Clients may switch exhaustively on these values. An unknown value is a server
defect, not a new wire value.

`progress` is `null` before conversion starts and otherwise a fraction from
`0` to `1`. `size_bytes`, `ready_at`, and `expires_at` are `null` until they are
known. `file_url` is non-null only while the job is `ready`. `created_at`,
`updated_at`, `ready_at`, and `expires_at` are Unix epoch seconds.

## Polling

Poll `GET /api/v1/downloads/{job_id}` until the job reaches a terminal state.
The server never holds the request open for conversion, so every client is a
polling client.

- `200` returns the current job.
- `401` means the bearer token is missing or invalid.
- `404` means the job does not exist for this device.
- `410` means the job has expired.

Use a short interval while `queued` or `converting` (one to two seconds is
reasonable) and back off after repeated errors. `GET /api/v1/downloads` lists
this device's jobs with `limit` and `offset` and returns a `DownloadListing`
envelope (`items`, `total`, `offset`, `limit`, `has_more`).

## Downloading the artifact

Request `GET /api/v1/downloads/{job_id}/file` only after the job is `ready`.

| Status | Meaning |
|---|---|
| `200` | Full artifact body. |
| `206` | Partial body for a valid `Range` request; `Content-Range` is set. |
| `401` | Missing or invalid bearer token. |
| `404` | Job not found for this device. |
| `409` | Artifact is not ready. `error.code` is the job's `error_code` or `NOT_READY`. |
| `410` | The job or artifact has expired. |
| `416` | The requested byte range is not satisfiable; `Content-Range` is `bytes */<size>`. |

While a job is `queued` or `converting`, the `409` response includes
`Retry-After: 2`. Clients may resume downloads with byte ranges. Artifact
responses include `Accept-Ranges: bytes` and `Content-Disposition: attachment;
filename="<media_id>.<extension>"`. Video is served as `video/mp4`; audio-only
is served as `audio/mp4`.

Do not construct artifact URLs from local paths or assume `file_url` is
absolute. Resolve it relative to the server base URL and send the bearer token.

## Acknowledging and canceling

After the artifact has been saved durably, call
`POST /api/v1/downloads/{job_id}/acknowledge`:

- `204` means the acknowledgement was recorded.
- `401` means the bearer token is missing or invalid.
- `404` means the job does not exist for this device.
- `409` means the job is not `ready` and cannot be acknowledged.
- `410` means the job has expired.

Acknowledging shortens the artifact's expiry to
`download.ack_grace_seconds` from the acknowledgement, or the original
`download.ttl_hours` deadline, whichever comes first. It is not additive.

To abandon a job, call `DELETE /api/v1/downloads/{job_id}`:

- `204` means the job was canceled and its artifact removed.
- `401` means the bearer token is missing or invalid.
- `404` means the job does not exist for this device.

Deleting removes the job record as well as the artifact, so a later request
starts a fresh conversion. Do not require the user to delete a local copy
first.

## Expiry

A `ready` job remains downloadable until `expires_at`. The background sweeper
removes expired artifacts and marks jobs `expired`; it does not remove an
artifact while a byte-range response is streaming. Clients should treat `410`
as a normal expired-download outcome and request a new job if the media is
still needed.

## Request errors

`POST /api/v1/downloads` can fail before a job exists:

| Status | `error.code` | Meaning |
|---|---|---|
| `401` | `unauthorized` | Missing or invalid bearer token. |
| `403` | `forbidden` | The resolved media path is outside the configured source. |
| `404` | `not_found` | The media was not found or its source is unavailable. |
| `415` | `unsupported_media_type` | The media type cannot be converted. |
| `422` | `unprocessable_entity` | The media cannot be inspected or no compatible profile exists. |
| `429` | `QUEUE_FULL`, `DEVICE_LIMIT` | The global queue or this device's active-job limit is reached. `Retry-After: 10` is set. |
| `503` | `FFMPEG_UNAVAILABLE`, `DISK_LOW` | Conversion cannot start because FFmpeg is unavailable or free disk space is below the configured buffer. |

All of these responses are expected outcomes even when the `download_jobs`
capability was present: readiness can change between the capability probe and
the create request.

All non-2xx responses use the standard error envelope:

```json
{
  "error": {
    "code": "NOT_READY",
    "message": "Download is not ready",
    "details": null
  }
}
```

`details` is `null` unless the server has structured validation detail to add.
Clients should display `message` when present and may branch on `code` for
retry or user-facing behavior.

## Contract maintenance

When the download HTTP contract, job-state enum, status codes, headers, or
error codes change, update the canonical download operations in
`contracts/openapi.yaml` first, then `contracts/types.ts`, `docs/api.md`, this
file, and `contracts/CHANGELOG.md` together. Bump `capability_version` only when
clients must gate the change. See
[`contracts/README.md`](contracts/README.md) for the full checklist.

## Encoder startup

An early VideoToolbox encoding failure can trigger one software retry within
the same job. Continue polling the original ID. Audio-only and video copy
operations skip this retry.
