"""SQLite schema definitions and initialization."""

INITIAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS paired_devices (
    id TEXT PRIMARY KEY,
    device_name TEXT NOT NULL,
    client_token TEXT NOT NULL UNIQUE,
    paired_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS playback_history (
    id TEXT PRIMARY KEY,
    media_id TEXT NOT NULL,
    device_id TEXT,
    position_seconds REAL DEFAULT 0.0,
    duration_seconds REAL NOT NULL,
    completed INTEGER DEFAULT 0,
    updated_at INTEGER NOT NULL,
    FOREIGN KEY(device_id) REFERENCES paired_devices(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_playback_media
    ON playback_history(media_id);
CREATE INDEX IF NOT EXISTS idx_playback_device
    ON playback_history(device_id);

CREATE TABLE IF NOT EXISTS download_jobs (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    dedup_key TEXT NOT NULL,
    media_id TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL,
    profile TEXT NOT NULL,
    extension TEXT NOT NULL,
    status TEXT NOT NULL,
    progress REAL,
    error_code TEXT,
    error_message TEXT,
    output_path TEXT,
    size_bytes INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    ready_at INTEGER,
    acked_at INTEGER,
    expires_at INTEGER,
    FOREIGN KEY(device_id) REFERENCES paired_devices(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_download_jobs_device
    ON download_jobs(device_id, created_at);
CREATE INDEX IF NOT EXISTS idx_download_jobs_status
    ON download_jobs(status);
CREATE UNIQUE INDEX IF NOT EXISTS idx_download_jobs_dedup_active
    ON download_jobs(dedup_key)
    WHERE status IN ('queued', 'converting', 'ready');
"""
