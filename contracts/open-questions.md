# Open Questions

Contract version `11.2.0` documents current behavior as of server `0.0.1.dev114+gb4237f1aa`. The canonical spec is `contracts/openapi.yaml`; this file records conflicts, gaps, and review decisions. Nothing here has been silently fixed.

## Resolved in 11.2.0

- The shared quality domain is now `480p|720p|1080p|null` for playback and
  downloads; `low`, `medium`, and `high` are rejected without aliases.
- Download explicit quality is documented as a maximum output height with no
  upscaling, and audio-only media ignores it.
- The direct media-download route is documented as Original-only; the download
  job endpoint is the single intelligent path for non-Original video and for
  remux or encode cases.
- `download_quality_renditions` is advertised under `capability_version: 6`.

No unresolved contract gaps remain for this feature.
