"""SQLite database layer with WAL mode and thread-safe connection helpers."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DB_PATH, DEFAULT_SETTINGS


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS drives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    display_name TEXT DEFAULT '',
    total_bytes INTEGER DEFAULT 0,
    free_bytes INTEGER DEFAULT 0,
    is_selected INTEGER DEFAULT 0,
    is_system_detected INTEGER DEFAULT 1,
    is_custom INTEGER DEFAULT 0,
    media_hint TEXT DEFAULT '',
    scan_status TEXT DEFAULT 'never_scanned',
    last_scan_at TEXT,
    last_error TEXT,
    total_files INTEGER DEFAULT 0,
    total_folders INTEGER DEFAULT 0,
    total_media_items INTEGER DEFAULT 0,
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    drive_id INTEGER NOT NULL,
    scan_type TEXT NOT NULL DEFAULT 'full',
    status TEXT NOT NULL DEFAULT 'pending',
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT,
    current_dir TEXT DEFAULT '',
    dirs_queue_json TEXT DEFAULT '[]',
    processed_dirs INTEGER DEFAULT 0,
    processed_files INTEGER DEFAULT 0,
    new_files INTEGER DEFAULT 0,
    updated_files INTEGER DEFAULT 0,
    deleted_files INTEGER DEFAULT 0,
    renamed_files INTEGER DEFAULT 0,
    error_count INTEGER DEFAULT 0,
    total_bytes_scanned INTEGER DEFAULT 0,
    FOREIGN KEY (drive_id) REFERENCES drives(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS media_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL UNIQUE,
    title_en TEXT DEFAULT '',
    title_fa TEXT DEFAULT '',
    title_latin TEXT DEFAULT '',
    media_type TEXT DEFAULT 'other',
    year INTEGER,
    poster_path TEXT DEFAULT '',
    poster_source TEXT DEFAULT '',
    external_id TEXT DEFAULT '',
    overview TEXT DEFAULT '',
    primary_drive_id INTEGER,
    primary_folder_path TEXT DEFAULT '',
    folder_count INTEGER DEFAULT 0,
    file_count INTEGER DEFAULT 0,
    episode_count INTEGER DEFAULT 0,
    seasons_json TEXT DEFAULT '[]',
    qualities_json TEXT DEFAULT '[]',
    has_duplicates INTEGER DEFAULT 0,
    completeness_status TEXT DEFAULT 'unknown',
    user_verified INTEGER DEFAULT 0,
    last_scan_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (primary_drive_id) REFERENCES drives(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    drive_id INTEGER NOT NULL,
    path TEXT NOT NULL UNIQUE,
    parent_path TEXT DEFAULT '',
    name TEXT NOT NULL,
    depth INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0,
    is_missing INTEGER DEFAULT 0,
    media_item_id INTEGER,
    last_scan_session_id INTEGER,
    last_seen_at TEXT NOT NULL,
    FOREIGN KEY (drive_id) REFERENCES drives(id) ON DELETE CASCADE,
    FOREIGN KEY (media_item_id) REFERENCES media_items(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    drive_id INTEGER NOT NULL,
    folder_id INTEGER,
    path TEXT NOT NULL UNIQUE,
    folder_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    stem TEXT NOT NULL,
    extension TEXT DEFAULT '',
    size_bytes INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0,
    fast_hash TEXT DEFAULT '',
    media_type TEXT DEFAULT 'other',
    media_item_id INTEGER,
    parsed_title_en TEXT DEFAULT '',
    parsed_title_fa TEXT DEFAULT '',
    parsed_year INTEGER,
    parsed_season INTEGER,
    parsed_episode INTEGER,
    parsed_abs_episode INTEGER,
    parsed_part INTEGER,
    parsed_chapter REAL,
    parsed_quality TEXT DEFAULT '',
    parsed_release_info TEXT DEFAULT '',
    is_archive INTEGER DEFAULT 0,
    is_missing INTEGER DEFAULT 0,
    is_duplicate INTEGER DEFAULT 0,
    duplicate_group TEXT DEFAULT '',
    last_scan_session_id INTEGER,
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (drive_id) REFERENCES drives(id) ON DELETE CASCADE,
    FOREIGN KEY (folder_id) REFERENCES folders(id) ON DELETE SET NULL,
    FOREIGN KEY (media_item_id) REFERENCES media_items(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_item_id INTEGER,
    group_key TEXT NOT NULL,
    alias_text TEXT NOT NULL,
    normalized_text TEXT NOT NULL,
    language TEXT DEFAULT 'other',
    source TEXT DEFAULT 'user',
    is_verified INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    UNIQUE(group_key, normalized_text),
    FOREIGN KEY (media_item_id) REFERENCES media_items(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS scan_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_session_id INTEGER,
    drive_id INTEGER,
    path TEXT DEFAULT '',
    error_type TEXT DEFAULT 'IOError',
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (scan_session_id) REFERENCES scan_sessions(id) ON DELETE SET NULL,
    FOREIGN KEY (drive_id) REFERENCES drives(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT DEFAULT 'info',
    category TEXT DEFAULT 'system',
    message TEXT NOT NULL,
    details_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS telegram_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'channel',
    identifier TEXT NOT NULL UNIQUE,
    media_type TEXT DEFAULT 'anime',
    preferred_quality TEXT DEFAULT '1080p',
    fallback_quality TEXT DEFAULT '720p',
    is_enabled INTEGER DEFAULT 0,
    read_only INTEGER DEFAULT 1,
    last_checked_at TEXT,
    last_message_id TEXT,
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_files_drive ON files(drive_id, is_missing);
CREATE INDEX IF NOT EXISTS idx_files_media_item ON files(media_item_id);
CREATE INDEX IF NOT EXISTS idx_files_folder ON files(folder_id);
CREATE INDEX IF NOT EXISTS idx_files_size_name ON files(size_bytes, filename);
CREATE INDEX IF NOT EXISTS idx_folders_drive ON folders(drive_id, is_missing);
CREATE INDEX IF NOT EXISTS idx_folders_media_item ON folders(media_item_id);
CREATE INDEX IF NOT EXISTS idx_aliases_norm ON aliases(normalized_text);
CREATE INDEX IF NOT EXISTS idx_aliases_group ON aliases(group_key);
CREATE INDEX IF NOT EXISTS idx_media_items_type ON media_items(media_type);
"""


class Database:
    """Thread-safe SQLite manager used by both desktop and browser versions."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _make_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a managed SQLite connection committing cleanly on exit."""
        with self._lock:
            conn = self._make_conn()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            now = utc_now_iso()
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, value, now),
                )

    # --- Settings helpers ---
    def get_setting(self, key: str, default: str = "") -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def get_all_settings(self) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings ORDER BY key").fetchall()
            return {str(r["key"]): str(r["value"]) for r in rows}

    def set_setting(self, key: str, value: Any) -> None:
        now = utc_now_iso()
        val_str = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, val_str, now),
            )

    def get_bool_setting(self, key: str, default: bool = False) -> bool:
        raw = self.get_setting(key, "true" if default else "false").strip().lower()
        return raw in {"1", "true", "yes", "on"}

    # --- Activity log helpers ---
    def log_activity(
        self,
        message: str,
        level: str = "info",
        category: str = "system",
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO activity_logs (level, category, message, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (level, category, message, json.dumps(details or {}, ensure_ascii=False), utc_now_iso()),
            )

    def get_activity_logs(self, limit: int = 100, level: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if level:
                rows = conn.execute(
                    "SELECT * FROM activity_logs WHERE level = ? ORDER BY id DESC LIMIT ?",
                    (level, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                try:
                    d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
                except json.JSONDecodeError:
                    d["details"] = {}
                result.append(d)
            return result

    def get_scan_errors(self, limit: int = 200, drive_id: int | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if drive_id is not None:
                rows = conn.execute(
                    """
                    SELECT se.*, d.label AS drive_label, d.path AS drive_path
                    FROM scan_errors se
                    LEFT JOIN drives d ON d.id = se.drive_id
                    WHERE se.drive_id = ?
                    ORDER BY se.id DESC LIMIT ?
                    """,
                    (drive_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT se.*, d.label AS drive_label, d.path AS drive_path
                    FROM scan_errors se
                    LEFT JOIN drives d ON d.id = se.drive_id
                    ORDER BY se.id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_dashboard_stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            media_items = conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0]
            total_files = conn.execute("SELECT COUNT(*) FROM files WHERE is_missing = 0").fetchone()[0]
            total_folders = conn.execute("SELECT COUNT(*) FROM folders WHERE is_missing = 0").fetchone()[0]
            total_drives = conn.execute("SELECT COUNT(*) FROM drives").fetchone()[0]
            selected_drives = conn.execute("SELECT COUNT(*) FROM drives WHERE is_selected = 1").fetchone()[0]
            scanned_drives = conn.execute(
                "SELECT COUNT(*) FROM drives WHERE last_scan_at IS NOT NULL"
            ).fetchone()[0]
            unscanned_drives = conn.execute(
                "SELECT COUNT(*) FROM drives WHERE last_scan_at IS NULL"
            ).fetchone()[0]
            duplicate_files = conn.execute(
                "SELECT COUNT(*) FROM files WHERE is_missing = 0 AND is_duplicate = 1"
            ).fetchone()[0]
            last_scan_row = conn.execute(
                "SELECT MAX(last_scan_at) FROM drives"
            ).fetchone()
            last_scan_at = last_scan_row[0] if last_scan_row else None
            last_session = conn.execute(
                "SELECT * FROM scan_sessions ORDER BY id DESC LIMIT 1"
            ).fetchone()
            new_files_last_scan = int(last_session["new_files"]) if last_session else 0
            error_count = conn.execute("SELECT COUNT(*) FROM scan_errors").fetchone()[0]
            alias_count = conn.execute("SELECT COUNT(*) FROM aliases").fetchone()[0]
            total_size = conn.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) FROM files WHERE is_missing = 0"
            ).fetchone()[0]
            missing_media = conn.execute(
                "SELECT COUNT(*) FROM media_items WHERE completeness_status = 'incomplete'"
            ).fetchone()[0]
            type_rows = conn.execute(
                "SELECT media_type, COUNT(*) AS cnt FROM media_items GROUP BY media_type ORDER BY cnt DESC"
            ).fetchall()
            return {
                "media_items": media_items,
                "total_files": total_files,
                "total_folders": total_folders,
                "total_drives": total_drives,
                "selected_drives": selected_drives,
                "scanned_drives": scanned_drives,
                "unscanned_drives": unscanned_drives,
                "duplicate_files": duplicate_files,
                "new_files_last_scan": new_files_last_scan,
                "error_count": error_count,
                "alias_count": alias_count,
                "missing_episodes_items": missing_media,
                "total_size_bytes": total_size,
                "last_scan_at": last_scan_at,
                "media_type_breakdown": [dict(r) for r in type_rows],
            }
