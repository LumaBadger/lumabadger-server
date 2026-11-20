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
"""
