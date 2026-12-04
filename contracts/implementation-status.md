# OpenVideo iOS Implementation Status — API Contract v11.0.2

Implemented contract version: **v11.0.2**
Last verified: 2026-12-04
Verification: `cd Packages/OpenVideoKit && swift test --disable-sandbox`

All audited endpoints and schemas are implemented by the local Swift client.

## Endpoints

| Spec item | Status | Client file:line |
|---|---|---|
| `GET /api/v1/server/info` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:108` |
| `GET /api/v1/server/endpoints` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:113` |
| `POST /api/v1/auth/pin` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:121` |
| `POST /api/v1/auth/pair` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:128` |
| `GET /api/v1/auth/devices` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:135` |
| `DELETE /api/v1/auth/devices/{device_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:142` |
| `GET /api/v1/sources` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:168` |
| `GET /api/v1/sources/{source_id}/browse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:172` |
| `GET /api/v1/browse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:150` |
| `GET /api/v1/browse/{directory_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:184` |
| `GET /api/v1/media/{media_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:316` |
| `GET /api/v1/media/{media_id}/stream` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoPlayer/PlaybackController.swift:602` |
| `GET /api/v1/media/{media_id}/download` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:341` |
| `GET /api/v1/download/{media_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:341` |
| `GET /api/v1/thumbnails/{media_id}.jpg` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:334` |
| `GET /api/v1/thumbnails/{media_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:334` |
| `POST /api/v1/playback/session` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:214` |
| `DELETE /api/v1/playback/{session_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:266` |
| `GET /api/v1/playback/{session_id}/master.m3u8` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoPlayer/PlaybackController.swift:602` |
| `GET /api/v1/playback/{session_id}/stream.m3u8` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoPlayer/PlaybackController.swift:602` |
| `GET /api/v1/playback/{session_id}/{segment_name}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoPlayer/PlaybackController.swift:602` |
| `GET /api/v1/subtitles/{media_id}/sidecar/{track_index}.vtt` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:323` |
| `GET /api/v1/subtitles/{media_id}/{track_id}.vtt` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:323` |
| `PUT /api/v1/history/{media_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:275` |
| `DELETE /api/v1/history/{media_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:304` |
| `GET /api/v1/history` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:289` |
| `DELETE /api/v1/history` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:310` |
| `POST /api/v1/downloads` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:350` |
| `GET /api/v1/downloads` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:375` |
| `GET /api/v1/downloads/{job_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:368` |
| `DELETE /api/v1/downloads/{job_id}` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:408` |
| `GET /api/v1/downloads/{job_id}/file` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:398` |
| `POST /api/v1/downloads/{job_id}/acknowledge` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:402` |

## Schemas

| Spec item | Status | Client file:line |
|---|---|---|
| `ErrorResponse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/APIError.swift:58` |
| `ErrorDetail` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/APIError.swift:45` |
| `ValidationError` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/APIError.swift:4` |
| `AudioCapabilities` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:19` |
| `BrowseItem` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/MediaItem.swift:159` |
| `BrowseListing` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/MediaSource.swift:21` |
| `ClientCapabilities` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:69` |
| `Quality` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/DownloadJob.swift:28` |
| `DeviceInfo` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/PairedDevice.swift:4` |
| `DirectPlaybackResponse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:6` |
| `DownloadCreateRequest` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/DownloadJobDTOs.swift:98` |
| `DownloadJobResponse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/DownloadJobDTOs.swift:5` |
| `DownloadListing` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/DownloadJobDTOs.swift:90` |
| `HistoryItem` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/HistoryEntry.swift:16` |
| `HistoryListing` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:235` |
| `HlsPlaybackResponse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:6` |
| `MediaProbeResult` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/MediaItem.swift:96` |
| `MediaStreamInfo` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/MediaItem.swift:3` |
| `PairRequest` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:215` |
| `PairedDeviceResponse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:166` |
| `PinResponse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:197` |
| `PlaybackProgressResponse` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/HistoryEntry.swift:77` |
| `PlaybackProgressUpdate` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:225` |
| `PlaybackSessionRequest` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/OpenVideoAPIClient.swift:62` |
| `PlaybackSubtitleTrack` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/PlaybackSession.swift:8` |
| `ServerEndpoint` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/ServerEndpoint.swift:28` |
| `ServerEndpoints` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:150` |
| `ServerInfo` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoNetwork/ServerDTOs.swift:59` |
| `SourceSummary` | IMPLEMENTED | `Packages/OpenVideoKit/Sources/OpenVideoCore/MediaSource.swift:4` |
