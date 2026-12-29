"""Telethon client adapter interface for Phase 6 (read-only Saved Messages safe design).

Telethon is intentionally OPTIONAL so Phases 1-5 run without Telegram dependencies.
"""

from __future__ import annotations

import importlib.util
from typing import Any

from ..database import Database, utc_now_iso


def is_telethon_installed() -> bool:
    return importlib.util.find_spec("telethon") is not None


class TelegramSourceManager:
    """Stores planned Telegram channels & websites in SQLite without mixing into Phase 1 scan."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def get_status(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute("SELECT * FROM telegram_sources ORDER BY id DESC").fetchall()
            ]
        return {
            "phase": "phase_6_module_ready",
            "telethon_installed": is_telethon_installed(),
            "saved_messages_mode": "read_only",
            "sources": rows,
            "message": (
                "ماژول تلگرام به‌صورت جداگانه آماده است. در این نسخه هیچ فایل تلگرامی تغییر یا حذف نمی‌شود."
            ),
        }

    def add_source(
        self,
        title: str,
        source_type: str,
        identifier: str,
        media_type: str = "anime",
        preferred_quality: str = "1080p",
        fallback_quality: str = "720p",
        notes: str = "",
    ) -> dict[str, Any]:
        if source_type not in {"saved_messages", "channel", "website"}:
            raise ValueError("نوع منبع نامعتبر است.")
        # Saved messages MUST always default to read_only=1
        read_only = 1 if source_type == "saved_messages" else 1
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO telegram_sources
                    (title, source_type, identifier, media_type, preferred_quality, fallback_quality,
                     is_enabled, read_only, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    title.strip(),
                    source_type,
                    identifier.strip(),
                    media_type,
                    preferred_quality,
                    fallback_quality,
                    read_only,
                    notes.strip(),
                    utc_now_iso(),
                ),
            )
            row = conn.execute("SELECT * FROM telegram_sources WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    def remove_source(self, source_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM telegram_sources WHERE id = ?", (source_id,))
