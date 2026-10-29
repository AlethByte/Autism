"""
Shared data layer.

A single small SQLite database is the source of truth for:
  - recordings   (written by capture, read/updated by file_manager + sync)
  - pairing_tokens (one-time QR pairing tokens)
  - sessions      (longer-lived companion-app session keys issued after pairing)

Keeping this in one place means the three subsystems (which run as separate
processes) agree on what recordings exist without talking to each other
directly.
"""

import os
import shutil
import sqlite3
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL UNIQUE,
    filepath TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT,
    duration_sec REAL,
    size_bytes INTEGER,
    synced INTEGER NOT NULL DEFAULT 0,
    flagged INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pairing_tokens (
    token TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    session_key TEXT PRIMARY KEY,
    device_label TEXT,
    created_at TEXT NOT NULL,
    last_seen TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS detections (
    recording_id INTEGER PRIMARY KEY REFERENCES recordings(id) ON DELETE CASCADE,
    detected INTEGER NOT NULL,
    peak_freq_hz REAL,
    band_ratio REAL,
    analyzed_at TEXT NOT NULL,
    error TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_connection():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_connection() as conn:
        conn.executescript(SCHEMA)
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(detections)")}
        if "error" not in cols:
            conn.execute("ALTER TABLE detections ADD COLUMN error TEXT")


# ---------------------------------------------------------------------------
# Recordings
# ---------------------------------------------------------------------------

def add_recording(filename, filepath, start_time, end_time, duration_sec, size_bytes):
    with get_connection() as conn:
        cur = conn.execute(
            """INSERT INTO recordings
               (filename, filepath, start_time, end_time, duration_sec, size_bytes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (filename, str(filepath), start_time, end_time, duration_sec, size_bytes, _now()),
        )
        return cur.lastrowid


def list_recordings(limit=200, newest_first=True):
    order = "DESC" if newest_first else "ASC"
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM recordings ORDER BY start_time {order} LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_recording(recording_id):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (recording_id,)
        ).fetchone()
        return dict(row) if row else None


def delete_recording(recording_id, remove_file=True):
    rec = get_recording(recording_id)
    if not rec:
        return False
    if remove_file:
        try:
            os.remove(rec["filepath"])
        except FileNotFoundError:
            pass
    with get_connection() as conn:
        conn.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))
    return True


def set_flagged(recording_id, flagged: bool):
    with get_connection() as conn:
        conn.execute(
            "UPDATE recordings SET flagged = ? WHERE id = ?", (int(flagged), recording_id)
        )


def mark_synced(recording_id):
    with get_connection() as conn:
        conn.execute(
            "UPDATE recordings SET synced = 1 WHERE id = ?", (recording_id,)
        )


def cleanup_old_recordings(retention_days=None):
    """Delete UNFLAGGED recordings older than retention_days. Flagged
    recordings (therapist marked 'keep') are never touched here."""
    retention_days = retention_days or config.RETENTION_DAYS
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, filepath FROM recordings WHERE flagged = 0 AND start_time < ?",
            (cutoff,),
        ).fetchall()
        for row in rows:
            try:
                os.remove(row["filepath"])
            except FileNotFoundError:
                pass
            conn.execute("DELETE FROM recordings WHERE id = ?", (row["id"],))
        return len(rows)


def free_space_mb(path=None):
    path = path or config.RECORDINGS_DIR
    usage = shutil.disk_usage(path)
    return usage.free / (1024 * 1024)


# ---------------------------------------------------------------------------
# Pairing tokens (QR code flow)
# ---------------------------------------------------------------------------

def create_pairing_token(ttl_seconds=None):
    ttl_seconds = ttl_seconds or config.PAIRING_TOKEN_TTL_SEC
    token = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=ttl_seconds)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO pairing_tokens (token, created_at, expires_at, used) VALUES (?, ?, ?, 0)",
            (token, now.isoformat(), expires.isoformat()),
        )
    return token, expires


def consume_pairing_token(token):
    """Validate a pairing token and mark it used. Returns True if it was
    valid and unused, False otherwise. One-time use only."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM pairing_tokens WHERE token = ?", (token,)
        ).fetchone()
        if not row:
            return False
        if row["used"]:
            return False
        if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
            return False
        conn.execute("UPDATE pairing_tokens SET used = 1 WHERE token = ?", (token,))
        return True


# ---------------------------------------------------------------------------
# Companion-app sessions (issued after a successful pairing)
# ---------------------------------------------------------------------------

def create_session(device_label="companion-app"):
    session_key = secrets.token_urlsafe(32)
    now = _now()
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO sessions (session_key, device_label, created_at, last_seen) VALUES (?, ?, ?, ?)",
            (session_key, device_label, now, now),
        )
    return session_key


def validate_session(session_key):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_key = ?", (session_key,)
        ).fetchone()
        if not row:
            return False
        last_seen = datetime.fromisoformat(row["last_seen"])
        if datetime.now(timezone.utc) - last_seen > timedelta(days=config.SESSION_IDLE_TIMEOUT_DAYS):
            return False
        conn.execute(
            "UPDATE sessions SET last_seen = ? WHERE session_key = ?", (_now(), session_key)
        )
        return True


# ---------------------------------------------------------------------------
# Motion detections (one row per analyzed recording)
# ---------------------------------------------------------------------------

def add_detection(recording_id, detected, peak_freq_hz, band_ratio):
    with get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO detections
               (recording_id, detected, peak_freq_hz, band_ratio, analyzed_at)
               VALUES (?, ?, ?, ?, ?)""",
            (recording_id, int(detected), peak_freq_hz, band_ratio, _now()),
        )


def add_analysis_error(recording_id, message):
    with get_connection() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO detections
               (recording_id, detected, peak_freq_hz, band_ratio, analyzed_at, error)
               VALUES (?, 0, NULL, NULL, ?, ?)""",
            (recording_id, _now(), str(message)[:500]),
        )


def get_detection(recording_id):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM detections WHERE recording_id = ?", (recording_id,)
        ).fetchone()
        return dict(row) if row else None


def list_unanalyzed_recordings(limit=20):
    """Finished recordings (end_time set) with no detections row yet."""
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT r.* FROM recordings r
               LEFT JOIN detections d ON d.recording_id = r.id
               WHERE r.end_time IS NOT NULL AND d.recording_id IS NULL
               ORDER BY r.start_time ASC
               LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
