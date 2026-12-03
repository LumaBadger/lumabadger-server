export type RFC3339DateTime = string;
export type UnixEpochSeconds = number;

export interface ErrorResponse {
  detail: string | DownloadErrorDetail | ValidationError[];
}

export interface DownloadErrorDetail {
  code: string;
  message: string;
}

export interface HTTPValidationError {
  detail: ValidationError[];
}

export interface ValidationError {
  loc: (string | number)[];
  msg: string;
  type: string;
  input?: unknown;
  ctx?: Record<string, unknown>;
}

export interface AudioCapabilities {
  containers: string[];
  codecs: string[];
}

export interface BrowseItem {
  id: string;
  name: string;
  path: string;
  kind: "folder" | "video" | "audio" | "image" | "other";
  size_bytes: number | null;
  modified_at: RFC3339DateTime | null;
}

export interface BrowseListing {
  path: string;
  parent_path: string | null;
  items: BrowseItem[];
  total: number;
  offset: number;
  limit: number | null;
  has_more: boolean;
}

export interface ClientCapabilities {
  video_codecs?: string[];
  audio_codecs?: string[];
  containers?: string[];
}

export interface DeviceInfo {
  id: string;
  device_name: string;
  paired_at: UnixEpochSeconds;
  last_seen_at: UnixEpochSeconds;
}

export interface DirectPlaybackResponse {
  mode: "direct";
  stream_url: string;
  duration_seconds: number | null;
  resume_position_seconds: number;
  subtitle_tracks: PlaybackSubtitleTrack[];
}

export type EntryKind = "directory" | "video" | "audio" | "image" | "file";

export interface DirectoryEntry {
  id: string;
  name: string;
  kind: EntryKind;
  size_bytes: number | null;
  modified_at: UnixEpochSeconds;
}

export interface DirectoryListing {
  source_id: string;
  directory_id: string;
  entries: DirectoryEntry[];
  total_entries: number;
  offset: number;
  limit: number | null;
  has_more: boolean;
}

export interface DownloadCreateRequest {
  media_id: string;
  quality?: "low" | "medium" | "high" | null;
  client_capabilities?: ClientCapabilities;
}

export interface DownloadJobResponse {
  id: string;
  media_id: string;
  status: string;
  profile: string;
  extension: string;
  progress: number | null;
  size_bytes: number | null;
  error_code: string | null;
  error_message: string | null;
  created_at: UnixEpochSeconds;
  updated_at: UnixEpochSeconds;
  ready_at: UnixEpochSeconds | null;
  expires_at: UnixEpochSeconds | null;
  file_url: string | null;
}

export interface HistoryItem {
  media_id: string;
  name: string;
  kind: "video" | "audio" | "other";
  position_seconds: number;
  duration_seconds: number;
  updated_at: RFC3339DateTime;
}

export interface HistoryListing {
  items: HistoryItem[];
}

export interface HlsPlaybackResponse {
  mode: "hls";
  session_id: string;
  playlist_url: string;
  video_encoder: string;
  remux: boolean;
  audio_only: boolean;
  start_seconds: number;
  duration_seconds: number | null;
  resume_position_seconds: number;
  subtitle_tracks: PlaybackSubtitleTrack[];
}

export interface MediaProbeResult {
  format_name: string | null;
  duration_seconds: number | null;
  streams: MediaStreamInfo[];
}

export interface MediaStreamInfo {
  index: number;
  codec_type: string;
  codec_name: string | null;
  width: number | null;
  height: number | null;
  sample_aspect_ratio: string | null;
  display_aspect_ratio: string | null;
  aspect_ratio: number | null;
  rotation_degrees: number;
  sample_rate: number | null;
  channels: number | null;
  channel_layout: string | null;
  language: string | null;
  title: string | null;
  attached_pic: boolean;
}

export interface PairRequest {
  device_name: string;
  pin: string;
}

export interface PairedDeviceResponse {
  device_id: string;
  device_name: string;
  client_token: string;
  paired_at: UnixEpochSeconds;
}

export interface PinResponse {
  pin: string;
  expires_at: UnixEpochSeconds;
  expires_in_seconds: number;
}

export interface PlaybackProgressResponse {
  media_id: string;
  position_seconds: number;
  duration_seconds: number;
  completed: boolean;
  updated_at: UnixEpochSeconds;
}

export interface PlaybackProgressUpdate {
  position_seconds: number;
  duration_seconds: number;
}

export interface PlaybackSessionRequest {
  media_id: string;
  client_capabilities?: ClientCapabilities;
  quality?: string | null;
  start_seconds?: number;
}

export interface PlaybackSubtitleTrack {
  id: string;
  kind: "embedded" | "sidecar";
  language: string | null;
  label: string | null;
  codec: string | null;
  url: string;
}

export type PlaybackSessionResponse =
  | DirectPlaybackResponse
  | HlsPlaybackResponse;

export interface ServerEndpoint {
  url: string;
  kind: "external" | "bonjour" | "lan";
  label: string;
}

export interface ServerEndpoints {
  server_id: string;
  endpoints: ServerEndpoint[];
}

export interface ServerInfo {
  name: string;
  server_id: string;
  version: string;
  pairing_required: boolean;
  pairing_available: boolean;
  capability_version: number;
  capabilities: string[];
  audio_capabilities: AudioCapabilities;
}

export interface SourceSummary {
  id: string;
  name: string;
  read_only: boolean;
}
