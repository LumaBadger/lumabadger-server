# Convert-and-Download Client Guide

This document describes the client side of OpenVideo's convert-and-download
feature. It is intentionally implementation-neutral: it defines the HTTP
contract, the polling and retention rules, and the client responsibilities, not
Swift/Android/Kotlin specifics.

## 1. When to use it

Use a download job when the user wants an offline copy of media that the device
cannot play directly, or when the server cannot serve a format the device
supports. For media the device already plays, `GET
/api/v1/media/{media_id}/download` still returns the original file and needs no
conversion.

Check `GET /api/v1/server/info` first. A server advertises the feature with
`capability_version >= 4` and `"download_jobs"` in `capabilities`. If it does
not, hide or disable the offline-download action.

## 2. Requesting a conversion

`POST /api/v1/downloads` with the device bearer token:

```json
{
  "media_id": "opaque-media-id",
  "quality": "high",
  "client_capabilities": {
    "video_codecs": ["h264", "hevc"],
    "audio_codecs": ["aac", "alac"],
    "containers": ["mp4", "mov"]
  }
}
```

- `media_id` is the same opaque ID used by browse, metadata, and streaming.
- `quality` is optional: `low`, `medium`, or `high`. It influences bitrate and
  resolution for a re-encode; it is ignored when a lossless remux is possible.
- `client_capabilities` tells the server what the device can play without a
  re-encode. Send all three arrays. Declaring a codec or container you cannot
  actually play will produce an artifact you cannot use, so keep this list
  conservative.
- Video results are always H.264/AAC MP4. Audio-only results are M4A. The server
  reads only the first audio track.

Responses:

| Status | Meaning | Client action |
|---|---|---|
| `202` | New job created. `Location` header points at the job URL. | Start polling. |
| `200` | An equivalent active job already exists and was reused. | Poll the returned job; do not queue a duplicate. |
| `415` | The file cannot be converted. | Show an unsupported message. |
| `422` | The media could not be inspected or the profile is invalid. | Show an error; do not retry unchanged. |
| `429` | `QUEUE_FULL` or `DEVICE_LIMIT`. Includes `Retry-After: 10`. | Back off and retry later. |
| `503` | `FFMPEG_UNAVAILABLE` or `DISK_LOW`. | Show an error; retry later only if appropriate. |

Deduplication is per device: the same device asking for the same media and
resolved profile while the job still exists gets the existing job. There is no
server-side rule that the device must delete its local copy before asking
again. If the artifact has already been acknowledged and removed, a new request
simply starts a new conversion.

## 3. Polling a job

`GET /api/v1/downloads/{job_id}` returns:

```json
{
  "id": "job-id",
  "media_id": "opaque-media-id",
  "status": "converting",
  "profile": "medium",
  "extension": "mp4",
  "progress": 0.42,
  "size_bytes": null,
  "error_code": null,
  "error_message": null,
  "created_at": 1760000000,
  "updated_at": 1760000010,
  "ready_at": null,
  "expires_at": null,
  "file_url": null
}
```

- `status` is one of `queued`, `converting`, `ready`, `failed`, `canceled`, or
  `expired`.
- `progress` is `0.0`–`1.0` while converting and may be `null`; do not require
  it to advance smoothly.
- `size_bytes` and `file_url` are populated when `ready`.
- `expires_at` is the retention deadline in epoch seconds once ready.
- All timestamps are epoch seconds (UTC).
- `error_code` is machine-readable: `FFMPEG_UNAVAILABLE`,
  `UNSUPPORTED_MEDIA`, `SOURCE_MISSING`, `SOURCE_CHANGED`, `DISK_LOW`,
  `CONVERSION_FAILED`, `OUTPUT_INVALID`, `SERVER_RESTART`, `CANCELED`,
  `QUEUE_FULL`, or `DEVICE_LIMIT`.

`GET /api/v1/downloads` lists the device's jobs. Treat `410 Gone` on a single
job as "the artifact is gone": stop polling and, if the user still wants the
file, submit a new request.

Recommended polling: every 2–3 seconds while `queued` or `converting`, backing
off for long conversions; stop polling on `ready`, `failed`, `canceled`, or
`expired`. Do not poll in the background indefinitely; suspend polling when the
app is not active and resume on foreground.

## 4. Downloading the artifact

`GET /api/v1/downloads/{job_id}/file`:

- `200` returns the complete file.
- `206` returns the requested bytes when a `Range` header is sent. Use ranges
  for resumable downloads and to survive network interruptions.
- `409` means the job is not ready. If queued or converting, it includes
  `Retry-After: 2`; keep polling.
- `410` means the artifact expired or was removed. Start a new job if needed.
- `416` means the requested range is unsatisfiable. Read the `Content-Range`
  response header and retry from a valid offset.
- `Accept-Ranges: bytes` and `Content-Length` are always present.

Download to a temporary location, verify the full expected size, then move the
file into permanent storage atomically. Only after the file is safely stored
should the client acknowledge the job.

## 5. Acknowledge, cancel, and cleanup

- `POST /api/v1/downloads/{job_id}/acknowledge` (no body) returns `204` once the
  device has the file. The server keeps the artifact for the configured
  acknowledge grace period (default 15 minutes), then deletes it. This grace
  period exists so a retry after a crash or an interrupted transfer can still
  succeed. Acknowledging a job that is not `ready` returns `409`.
- `DELETE /api/v1/downloads/{job_id}` returns `204` and cancels the conversion
  or removes the artifact immediately. Use it when the user cancels or changes
  their mind. `404` means the job no longer exists.
- A ready artifact is also deleted after `download.ttl_hours` (default 24)
  counted from `ready_at`, whether or not it was acknowledged.
- If the server restarts mid-conversion, affected jobs fail with
  `SERVER_RESTART`; the client should offer a retry.

The deadline is whichever comes first: the TTL from `ready_at`, or the grace
period after an acknowledge. `expires_at` in the job payload always reflects the
current deadline, and acknowledging may move it earlier.

## 6. Client checklist

1. Confirm `capability_version >= 4` and the `download_jobs` capability.
2. Send accurate `client_capabilities` so remux is preferred over re-encode.
3. Handle `200` (reused job) as success, not as an error.
4. Respect `429` `Retry-After` instead of hammering the server.
5. Poll with backoff and stop on terminal statuses.
6. Download with `Range`, retry `409`/`416`, and verify size before committing.
7. Acknowledge only after the local file is durable.
8. Delete the job explicitly when the user cancels.
9. Treat `410` as an expected expiration, not a bug.
10. Never assume artifacts are shared between devices; each device owns its
    jobs.
