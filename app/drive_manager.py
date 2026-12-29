"""Cross-platform Drive Manager with strict opt-in drive selection.

On Windows, detects real logical drives (C:\\, D:\\, E:\\, ...), volume labels,
and capacities using Win32 API via ctypes (no extra dependencies).
Only D:\\ is selected by default when present. Unselected drives are never scanned.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import string
from pathlib import Path
from typing import Any

from .database import Database, utc_now_iso


def normalize_drive_path(path_str: str) -> str:
    """Normalize a drive or folder path consistently per OS."""
    cleaned = path_str.strip()
    if platform.system() == "Windows":
        if len(cleaned) == 2 and cleaned[1] == ":" and cleaned[0].isalpha():
            cleaned = cleaned + "\\"
        elif len(cleaned) == 1 and cleaned[0].isalpha():
            cleaned = cleaned + ":\\"
        return os.path.normpath(cleaned)
    return str(Path(cleaned).expanduser().resolve())


def _get_windows_volume_label(drive_root: str) -> str:
    """Read Windows volume label safely via GetVolumeInformationW."""
    try:
        volume_name = ctypes.create_unicode_buffer(261)
        fs_name = ctypes.create_unicode_buffer(261)
        serial = ctypes.c_uint32()
        max_comp = ctypes.c_uint32()
        flags = ctypes.c_uint32()
        ok = ctypes.windll.kernel32.GetVolumeInformationW(  # type: ignore[attr-defined]
            ctypes.c_wchar_p(drive_root),
            volume_name,
            len(volume_name),
            ctypes.byref(serial),
            ctypes.byref(max_comp),
            ctypes.byref(flags),
            fs_name,
            len(fs_name),
        )
        if ok:
            return volume_name.value or ""
    except Exception:
        pass
    return ""


def _detect_system_drives() -> list[dict[str, Any]]:
    """Detect real mounted drives on Windows or POSIX systems."""
    found: list[dict[str, Any]] = []
    system = platform.system()

    if system == "Windows":
        try:
            bitmask = ctypes.windll.kernel32.GetLogicalDrives()  # type: ignore[attr-defined]
            for idx, letter in enumerate(string.ascii_uppercase):
                if not (bitmask & (1 << idx)):
                    continue
                root = f"{letter}:\\"
                try:
                    usage = shutil.disk_usage(root)
                    total, free = int(usage.total), int(usage.free)
                except OSError:
                    total, free = 0, 0
                vol_label = _get_windows_volume_label(root)
                display = f"{letter}: ({vol_label})" if vol_label else f"درایو {letter}:"
                found.append(
                    {
                        "label": f"{letter}:",
                        "path": root,
                        "display_name": display,
                        "total_bytes": total,
                        "free_bytes": free,
                        "is_system_detected": 1,
                    }
                )
        except Exception:
            for letter in string.ascii_uppercase:
                root = f"{letter}:\\"
                if os.path.exists(root):
                    try:
                        usage = shutil.disk_usage(root)
                        total, free = int(usage.total), int(usage.free)
                    except OSError:
                        total, free = 0, 0
                    found.append(
                        {
                            "label": f"{letter}:",
                            "path": root,
                            "display_name": f"درایو {letter}:",
                            "total_bytes": total,
                            "free_bytes": free,
                            "is_system_detected": 1,
                        }
                    )
    else:
        # On Linux/macOS, expose real mounted storage roots safely
        candidates: list[tuple[str, str]] = [("/", "ریشه سیستم (/)")]
        for parent in ["/mnt", "/media"]:
            p = Path(parent)
            if p.exists() and p.is_dir():
                try:
                    for entry in sorted(p.iterdir()):
                        if entry.is_dir() and not entry.name.startswith("."):
                            candidates.append((str(entry), f"{entry.name} ({parent})"))
                except PermissionError:
                    pass
        seen: set[str] = set()
        for mount_path, label in candidates:
            if mount_path in seen or not os.path.exists(mount_path):
                continue
            seen.add(mount_path)
            try:
                usage = shutil.disk_usage(mount_path)
                total, free = int(usage.total), int(usage.free)
            except OSError:
                total, free = 0, 0
            found.append(
                {
                    "label": Path(mount_path).name or "/",
                    "path": mount_path,
                    "display_name": label,
                    "total_bytes": total,
                    "free_bytes": free,
                    "is_system_detected": 1,
                }
            )
    return found


class DriveManager:
    """Manages connected drives and enforces strict user opt-in selection."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def refresh_drives(self, ensure_default_selection: bool = True) -> list[dict[str, Any]]:
        """Detect connected drives and sync metadata into SQLite without altering user selections."""
        now = utc_now_iso()
        detected = _detect_system_drives()
        default_drive = self.db.get_setting("default_drive", "D:\\").upper().rstrip("\\")

        with self.db.connect() as conn:
            existing_count = conn.execute("SELECT COUNT(*) FROM drives").fetchone()[0]
            any_selected = conn.execute("SELECT COUNT(*) FROM drives WHERE is_selected = 1").fetchone()[0]

            for drv in detected:
                row = conn.execute("SELECT id, is_selected FROM drives WHERE path = ?", (drv["path"],)).fetchone()
                if row:
                    conn.execute(
                        """
                        UPDATE drives
                        SET label = ?, display_name = CASE WHEN display_name = '' THEN ? ELSE display_name END,
                            total_bytes = ?, free_bytes = ?, is_system_detected = 1, updated_at = ?
                        WHERE id = ?
                        """,
                        (drv["label"], drv["display_name"], drv["total_bytes"], drv["free_bytes"], now, row["id"]),
                    )
                else:
                    # Strictly select ONLY D:\ on initial setup when present; never auto-select other drives!
                    is_default = (
                        ensure_default_selection
                        and existing_count == 0
                        and any_selected == 0
                        and drv["label"].upper().rstrip("\\") == default_drive
                    )
                    conn.execute(
                        """
                        INSERT INTO drives
                            (label, path, display_name, total_bytes, free_bytes, is_selected,
                             is_system_detected, is_custom, scan_status, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, 1, 0, 'never_scanned', ?, ?)
                        """,
                        (
                            drv["label"],
                            drv["path"],
                            drv["display_name"],
                            drv["total_bytes"],
                            drv["free_bytes"],
                            1 if is_default else 0,
                            now,
                            now,
                        ),
                    )
        return self.list_drives()

    def register_custom_drive(
        self,
        path_str: str,
        label: str = "",
        display_name: str = "",
        media_hint: str = "",
        select: bool = True,
        notes: str = "",
    ) -> dict[str, Any]:
        """Add a custom drive or root archive folder (useful for testing or network shares)."""
        norm_path = normalize_drive_path(path_str)
        if not os.path.exists(norm_path) or not os.path.isdir(norm_path):
            raise ValueError(f"مسیر وجود ندارد یا پوشه نیست: {norm_path}")
        try:
            usage = shutil.disk_usage(norm_path)
            total, free = int(usage.total), int(usage.free)
        except OSError:
            total, free = 0, 0
        final_label = label.strip() or Path(norm_path).name or norm_path
        final_display = display_name.strip() or f"مسیر سفارشی ({final_label})"
        now = utc_now_iso()
        with self.db.connect() as conn:
            existing = conn.execute("SELECT id FROM drives WHERE path = ?", (norm_path,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE drives
                    SET label = ?, display_name = ?, total_bytes = ?, free_bytes = ?,
                        is_selected = ?, media_hint = ?, notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (final_label, final_display, total, free, 1 if select else 0, media_hint, notes, now, existing["id"]),
                )
                drive_id = int(existing["id"])
            else:
                cur = conn.execute(
                    """
                    INSERT INTO drives
                        (label, path, display_name, total_bytes, free_bytes, is_selected,
                         is_system_detected, is_custom, media_hint, notes, scan_status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, 1, ?, ?, 'never_scanned', ?, ?)
                    """,
                    (final_label, norm_path, final_display, total, free, 1 if select else 0, media_hint, notes, now, now),
                )
                drive_id = int(cur.lastrowid)
        self.db.log_activity(f"درایو/مسیر اضافه شد: {final_display} ({norm_path})", category="drives")
        return self.get_drive(drive_id)  # type: ignore[return-value]

    def list_drives(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT d.*,
                       (SELECT id FROM scan_sessions s WHERE s.drive_id = d.id ORDER BY s.id DESC LIMIT 1) AS last_session_id,
                       (SELECT status FROM scan_sessions s WHERE s.drive_id = d.id ORDER BY s.id DESC LIMIT 1) AS last_session_status,
                       (SELECT processed_files FROM scan_sessions s WHERE s.drive_id = d.id ORDER BY s.id DESC LIMIT 1) AS last_session_files
                FROM drives d
                ORDER BY d.is_selected DESC, d.is_custom DESC, d.label ASC
                """
            ).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                d["is_selected"] = bool(d["is_selected"])
                d["is_system_detected"] = bool(d["is_system_detected"])
                d["is_custom"] = bool(d["is_custom"])
                d["exists"] = os.path.exists(d["path"])
                items.append(d)
            return items

    def get_drive(self, drive_id: int) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM drives WHERE id = ?", (drive_id,)).fetchone()
            if not r:
                return None
            d = dict(r)
            d["is_selected"] = bool(d["is_selected"])
            d["is_system_detected"] = bool(d["is_system_detected"])
            d["is_custom"] = bool(d["is_custom"])
            d["exists"] = os.path.exists(d["path"])
            return d

    def get_selected_drives(self) -> list[dict[str, Any]]:
        return [d for d in self.list_drives() if d["is_selected"]]

    def set_drive_selection(self, drive_id: int, selected: bool) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT id, label, path FROM drives WHERE id = ?", (drive_id,)).fetchone()
            if not row:
                raise ValueError("درایو مورد نظر پیدا نشد.")
            conn.execute(
                "UPDATE drives SET is_selected = ?, updated_at = ? WHERE id = ?",
                (1 if selected else 0, utc_now_iso(), drive_id),
            )
        state_text = "انتخاب شد" if selected else "از فهرست انتخاب خارج شد"
        self.db.log_activity(f"درایو {row['label']} ({row['path']}) {state_text}.", category="drives")
        return self.get_drive(drive_id)  # type: ignore[return-value]

    def set_all_selections(self, selected: bool) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE drives SET is_selected = ?, updated_at = ?",
                (1 if selected else 0, utc_now_iso()),
            )
        state_text = "انتخاب شدند" if selected else "از انتخاب خارج شدند"
        self.db.log_activity(f"تمام درایوها {state_text}.", category="drives")
        return self.list_drives()

    def update_drive_notes(self, drive_id: int, display_name: str | None = None, media_hint: str | None = None, notes: str | None = None) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM drives WHERE id = ?", (drive_id,)).fetchone()
            if not row:
                raise ValueError("درایو مورد نظر پیدا نشد.")
            conn.execute(
                """
                UPDATE drives
                SET display_name = ?, media_hint = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    display_name if display_name is not None else row["display_name"],
                    media_hint if media_hint is not None else row["media_hint"],
                    notes if notes is not None else row["notes"],
                    utc_now_iso(),
                    drive_id,
                ),
            )
        return self.get_drive(drive_id)  # type: ignore[return-value]

    def remove_custom_drive(self, drive_id: int) -> None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT id, label, is_custom FROM drives WHERE id = ?", (drive_id,)).fetchone()
            if not row:
                raise ValueError("درایو مورد نظر پیدا نشد.")
            if not row["is_custom"]:
                raise ValueError("درایوهای سیستمی را نمی‌توان حذف کرد؛ فقط می‌توانید از فهرست انتخاب خارج کنید.")
            conn.execute("DELETE FROM drives WHERE id = ?", (drive_id,))
        self.db.log_activity(f"مسیر سفارشی حذف شد: {row['label']}", category="drives")

    def ensure_drive_is_selected(self, drive_id: int) -> dict[str, Any]:
        """Hard guard ensuring unselected drives are NEVER scanned."""
        drv = self.get_drive(drive_id)
        if not drv:
            raise ValueError("درایو مورد نظر در پایگاه داده یافت نشد.")
        if not drv["is_selected"]:
            raise PermissionError(
                f"درایو {drv['label']} ({drv['path']}) انتخاب نشده است. برنامه حق ندارد بدون انتخاب شما آن را اسکن کند."
            )
        return drv

    def get_drive_report(self, drive_id: int) -> dict[str, Any]:
        drv = self.get_drive(drive_id)
        if not drv:
            raise ValueError("درایو یافت نشد.")
        with self.db.connect() as conn:
            sessions = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM scan_sessions WHERE drive_id = ? ORDER BY id DESC LIMIT 10",
                    (drive_id,),
                ).fetchall()
            ]
            ext_rows = conn.execute(
                """
                SELECT extension, COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS total_bytes
                FROM files WHERE drive_id = ? AND is_missing = 0
                GROUP BY extension ORDER BY count DESC LIMIT 15
                """,
                (drive_id,),
            ).fetchall()
            type_rows = conn.execute(
                """
                SELECT media_type, COUNT(*) AS count
                FROM files WHERE drive_id = ? AND is_missing = 0
                GROUP BY media_type ORDER BY count DESC
                """,
                (drive_id,),
            ).fetchall()
            errors = self.db.get_scan_errors(limit=50, drive_id=drive_id)
            total_size = conn.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) FROM files WHERE drive_id = ? AND is_missing = 0",
                (drive_id,),
            ).fetchone()[0]
            dup_count = conn.execute(
                "SELECT COUNT(*) FROM files WHERE drive_id = ? AND is_missing = 0 AND is_duplicate = 1",
                (drive_id,),
            ).fetchone()[0]
        return {
            "drive": drv,
            "total_indexed_bytes": total_size,
            "duplicate_files": dup_count,
            "sessions": sessions,
            "extensions": [dict(r) for r in ext_rows],
            "media_types": [dict(r) for r in type_rows],
            "recent_errors": errors,
        }
