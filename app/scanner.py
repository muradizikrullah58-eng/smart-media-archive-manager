"""Read-only recursive full & incremental archive scanner with pause/resume support.

Safety guarantees:
- NEVER scans a drive unless it is explicitly selected in DriveManager.
- Strictly read-only: NEVER modifies, moves, renames, or deletes any user file.
- Error-tolerant: unreadable files/folders are logged to scan_errors and skipped.
- Resumable: pending directory queue is checkpointed to SQLite on every batch.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any

from .aliases import AliasManager
from .config import (
    ALL_MEDIA_EXTENSIONS,
    ARCHIVE_EXTENSIONS,
    IGNORED_DIR_NAMES,
    IGNORED_FILE_NAMES,
    IMAGE_EXTENSIONS,
)
from .database import Database, utc_now_iso
from .drive_manager import DriveManager
from .metadata import ParsedMedia, compact_key, parse_media_name


def _fast_file_signature(file_path: str, size_bytes: int) -> str:
    """Compute lightweight SHA-1 fingerprint from first/last 64KB + size for rename/duplicate checks."""
    if size_bytes <= 0:
        return "empty"
    h = hashlib.sha1()
    h.update(str(size_bytes).encode("utf-8"))
    try:
        with open(file_path, "rb") as f:
            h.update(f.read(65536))
            if size_bytes > 131072:
                f.seek(-65536, os.SEEK_END)
                h.update(f.read(65536))
        return h.hexdigest()[:20]
    except OSError:
        return ""


def _is_poster_file(filename: str) -> bool:
    return filename.lower() in {"poster.jpg", "poster.png", "poster.webp", "folder.jpg", "folder.png", "cover.jpg", "cover.png"}


def _resolve_media_identity(
    parsed_file: ParsedMedia,
    folder_chain_parsed: list[ParsedMedia],
    alias_mgr: AliasManager,
) -> tuple[str, str, str, int | None, str]:
    """Determine (canonical_key, title_en, title_fa, year, media_type) for a file.

    Even when a file sits inside a meaningless parent folder, we extract its title
    from the filename itself first; if the filename is just S01E02.mkv, we walk upward
    through ancestor folders until finding a meaningful title.
    """
    title_en = parsed_file.title_en
    title_fa = parsed_file.title_fa
    year = parsed_file.year
    mtype = parsed_file.media_type_hint

    # Fill missing title/year from nearest meaningful parent folder (ignoring "Season 1", etc.)
    for pf in folder_chain_parsed:
        if not title_en and not title_fa:
            if pf.title_en or pf.title_fa:
                title_en = pf.title_en
                title_fa = pf.title_fa
        else:
            if not title_en and pf.title_en:
                # Only inherit folder English title if folder actually refers to the same work
                if pf.title_fa and title_fa and compact_key(pf.title_fa) == compact_key(title_fa):
                    title_en = pf.title_en
            if not title_fa and pf.title_fa:
                if pf.title_en and title_en and compact_key(pf.title_en) == compact_key(title_en):
                    title_fa = pf.title_fa
        if year is None and pf.year is not None:
            year = pf.year
        if mtype == "other" and pf.media_type_hint != "other":
            mtype = pf.media_type_hint
        if title_en and title_fa and year:
            break

    # Check verified alias groups to merge e.g. "شبدر سیاه" and "Black Clover 2nd Season"
    group_key = None
    for candidate in (title_en, title_fa):
        if candidate:
            gk = alias_mgr.find_group_key_for_text(candidate)
            if gk:
                group_key = gk
                break

    if group_key:
        canonical_key = group_key
    elif title_en:
        canonical_key = compact_key(title_en)
    elif title_fa:
        canonical_key = compact_key(title_fa)
    else:
        canonical_key = compact_key(parsed_file.raw_name) or "unknown"

    return canonical_key, title_en, title_fa, year, mtype


class ArchiveScanner:
    """Thread-safe scanner supporting background execution, pause, resume, and incremental sync."""

    def __init__(self, db: Database, drive_mgr: DriveManager, alias_mgr: AliasManager) -> None:
        self.db = db
        self.drive_mgr = drive_mgr
        self.alias_mgr = alias_mgr
        self._pause_event = threading.Event()
        self._cancel_event = threading.Event()
        self._active_thread: threading.Thread | None = None
        self._active_session_id: int | None = None
        self._state_lock = threading.Lock()
        self._current_status: dict[str, Any] = {
            "is_running": False,
            "session_id": None,
            "drive_id": None,
            "drive_label": "",
            "current_dir": "",
            "processed_dirs": 0,
            "processed_files": 0,
            "new_files": 0,
            "updated_files": 0,
            "deleted_files": 0,
            "renamed_files": 0,
            "error_count": 0,
            "status": "idle",
        }

    def get_status(self) -> dict[str, Any]:
        with self._state_lock:
            snap = dict(self._current_status)
        with self.db.connect() as conn:
            sessions = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT s.*, d.label AS drive_label, d.path AS drive_path
                    FROM scan_sessions s
                    JOIN drives d ON d.id = s.drive_id
                    ORDER BY s.id DESC LIMIT 10
                    """
                ).fetchall()
            ]
        snap["recent_sessions"] = sessions
        return snap

    def is_running(self) -> bool:
        with self._state_lock:
            return bool(self._current_status["is_running"])

    def request_pause(self) -> bool:
        if not self.is_running():
            return False
        self._pause_event.set()
        self.db.log_activity("درخواست توقف موقت اسکن ثبت شد.", category="scanner")
        return True

    def request_cancel(self) -> bool:
        if not self.is_running():
            return False
        self._cancel_event.set()
        self.db.log_activity("درخواست لغو اسکن ثبت شد.", category="scanner")
        return True

    def start_scan_async(
        self,
        drive_ids: list[int],
        scan_type: str = "incremental",
    ) -> list[int]:
        """Validate ALL requested drives are selected, then run scan in a background thread."""
        if self.is_running():
            raise RuntimeError("یک عملیات اسکن در حال اجرا است. ابتدا آن را متوقف کنید یا منتظر پایان آن بمانید.")
        if not drive_ids:
            raise ValueError("هیچ درایوی انتخاب نشده است.")

        # Strict guard: EVERY drive must be explicitly selected
        validated_drives = [self.drive_mgr.ensure_drive_is_selected(did) for did in drive_ids]
        session_ids: list[int] = []
        now = utc_now_iso()

        with self.db.connect() as conn:
            for drv in validated_drives:
                # If no prior scan exists, force full scan
                effective_type = scan_type
                if not drv["last_scan_at"]:
                    effective_type = "full"
                cur = conn.execute(
                    """
                    INSERT INTO scan_sessions
                        (drive_id, scan_type, status, started_at, updated_at, dirs_queue_json)
                    VALUES (?, ?, 'pending', ?, ?, ?)
                    """,
                    (drv["id"], effective_type, now, now, json.dumps([drv["path"]], ensure_ascii=False)),
                )
                session_ids.append(int(cur.lastrowid))

        self._pause_event.clear()
        self._cancel_event.clear()

        t = threading.Thread(
            target=self._run_session_batch,
            args=(session_ids,),
            daemon=True,
            name="SMAM-Scanner",
        )
        with self._state_lock:
            self._active_thread = t
            self._current_status["is_running"] = True
            self._current_status["status"] = "running"
        t.start()
        return session_ids

    def resume_session_async(self, session_id: int) -> int:
        """Resume a paused or interrupted scan session from its saved SQLite queue."""
        if self.is_running():
            raise RuntimeError("یک عملیات اسکن در حال اجرا است.")
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM scan_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise ValueError("جلسه اسکن یافت نشد.")
        if row["status"] not in {"paused", "pending", "running"}:
            raise ValueError("این جلسه اسکن قابل ادامه نیست (تکمیل یا لغو شده است).")

        # Re-verify drive is STILL selected before resuming
        self.drive_mgr.ensure_drive_is_selected(int(row["drive_id"]))

        self._pause_event.clear()
        self._cancel_event.clear()
        t = threading.Thread(
            target=self._run_session_batch,
            args=([session_id],),
            daemon=True,
            name="SMAM-Scanner-Resume",
        )
        with self._state_lock:
            self._active_thread = t
            self._current_status["is_running"] = True
            self._current_status["status"] = "running"
        t.start()
        return session_id

    def scan_drive_sync(self, drive_id: int, scan_type: str = "incremental") -> dict[str, Any]:
        """Run a scan synchronously (used by tests or CLI)."""
        drv = self.drive_mgr.ensure_drive_is_selected(drive_id)
        effective_type = "full" if not drv["last_scan_at"] else scan_type
        now = utc_now_iso()
        with self.db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO scan_sessions
                    (drive_id, scan_type, status, started_at, updated_at, dirs_queue_json)
                VALUES (?, ?, 'pending', ?, ?, ?)
                """,
                (drv["id"], effective_type, now, now, json.dumps([drv["path"]], ensure_ascii=False)),
            )
            session_id = int(cur.lastrowid)
        self._pause_event.clear()
        self._cancel_event.clear()
        self._execute_single_session(session_id)
        with self.db.connect() as conn:
            return dict(conn.execute("SELECT * FROM scan_sessions WHERE id = ?", (session_id,)).fetchone())

    def _run_session_batch(self, session_ids: list[int]) -> None:
        try:
            for sid in session_ids:
                if self._cancel_event.is_set() or self._pause_event.is_set():
                    break
                self._execute_single_session(sid)
        finally:
            with self._state_lock:
                self._current_status["is_running"] = False
                if self._pause_event.is_set():
                    self._current_status["status"] = "paused"
                elif self._cancel_event.is_set():
                    self._current_status["status"] = "cancelled"
                else:
                    self._current_status["status"] = "idle"
                self._active_session_id = None

    def _execute_single_session(self, session_id: int) -> None:
        with self.db.connect() as conn:
            sess = conn.execute("SELECT * FROM scan_sessions WHERE id = ?", (session_id,)).fetchone()
            if not sess:
                return
            drive_id = int(sess["drive_id"])
            drv = conn.execute("SELECT * FROM drives WHERE id = ?", (drive_id,)).fetchone()
            if not drv or not drv["is_selected"]:
                conn.execute(
                    "UPDATE scan_sessions SET status='failed', updated_at=?, finished_at=? WHERE id=?",
                    (utc_now_iso(), utc_now_iso(), session_id),
                )
                return

        drive_path = str(drv["path"])
        drive_label = str(drv["label"])
        scan_type = str(sess["scan_type"])
        scan_all_ext = self.db.get_bool_setting("scan_all_extensions", True)

        queue: list[str] = json.loads(sess["dirs_queue_json"] or "[]")
        processed_dirs = int(sess["processed_dirs"])
        processed_files = int(sess["processed_files"])
        new_files = int(sess["new_files"])
        updated_files = int(sess["updated_files"])
        deleted_files = int(sess["deleted_files"])
        renamed_files = int(sess["renamed_files"])
        error_count = int(sess["error_count"])
        total_bytes = int(sess["total_bytes_scanned"])

        with self._state_lock:
            self._active_session_id = session_id
            self._current_status.update(
                {
                    "is_running": True,
                    "session_id": session_id,
                    "drive_id": drive_id,
                    "drive_label": drive_label,
                    "current_dir": queue[0] if queue else drive_path,
                    "processed_dirs": processed_dirs,
                    "processed_files": processed_files,
                    "new_files": new_files,
                    "updated_files": updated_files,
                    "deleted_files": deleted_files,
                    "renamed_files": renamed_files,
                    "error_count": error_count,
                    "status": "running",
                }
            )

        with self.db.connect() as conn:
            conn.execute(
                "UPDATE scan_sessions SET status='running', updated_at=? WHERE id=?",
                (utc_now_iso(), session_id),
            )
            conn.execute(
                "UPDATE drives SET scan_status='scanning', updated_at=? WHERE id=?",
                (utc_now_iso(), drive_id),
            )
            # Load existing files snapshot for fast incremental comparison
            existing_files = {
                str(r["path"]): dict(r)
                for r in conn.execute(
                    "SELECT id, path, size_bytes, mtime, fast_hash, filename, is_missing, media_item_id FROM files WHERE drive_id = ?",
                    (drive_id,),
                ).fetchall()
            }

        self.db.log_activity(
            f"شروع اسکن ({'کامل' if scan_type == 'full' else 'افزایشی'}) درایو {drive_label} ({drive_path})",
            category="scanner",
            details={"session_id": session_id, "drive_id": drive_id},
        )

        # Cache parsed ancestor folder chains to avoid reparsing repeatedly
        folder_parse_cache: dict[str, ParsedMedia] = {}
        media_item_cache: dict[str, int] = {}
        poster_candidates: dict[str, str] = {}  # folder_path -> poster_path

        def get_parsed_folder(fpath: str) -> ParsedMedia:
            if fpath not in folder_parse_cache:
                name = os.path.basename(fpath.rstrip("/\\"))
                folder_parse_cache[fpath] = parse_media_name(name, is_file=False)
            return folder_parse_cache[fpath]

        def get_ancestor_chain(folder_path: str) -> list[ParsedMedia]:
            chain: list[ParsedMedia] = []
            cur = os.path.normpath(folder_path)
            root_norm = os.path.normpath(drive_path)
            depth_guard = 0
            while depth_guard < 16:
                depth_guard += 1
                if os.path.normcase(cur) == os.path.normcase(root_norm):
                    break
                name = os.path.basename(cur.rstrip("/\\"))
                if name:
                    chain.append(get_parsed_folder(cur))
                parent = os.path.dirname(cur)
                if parent == cur:
                    break
                cur = parent
            return chain

        def record_error(path_str: str, exc: Exception) -> None:
            nonlocal error_count
            error_count += 1
            with self.db.connect() as conn:
                conn.execute(
                    """
                    INSERT INTO scan_errors (scan_session_id, drive_id, path, error_type, message, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, drive_id, path_str, type(exc).__name__, str(exc), utc_now_iso()),
                )

        def save_checkpoint(status: str) -> None:
            now_cp = utc_now_iso()
            with self.db.connect() as conn:
                conn.execute(
                    """
                    UPDATE scan_sessions
                    SET status=?, updated_at=?, current_dir=?, dirs_queue_json=?,
                        processed_dirs=?, processed_files=?, new_files=?, updated_files=?,
                        deleted_files=?, renamed_files=?, error_count=?, total_bytes_scanned=?
                    WHERE id=?
                    """,
                    (
                        status,
                        now_cp,
                        self._current_status["current_dir"],
                        json.dumps(queue, ensure_ascii=False),
                        processed_dirs,
                        processed_files,
                        new_files,
                        updated_files,
                        deleted_files,
                        renamed_files,
                        error_count,
                        total_bytes,
                        session_id,
                    ),
                )

        try:
            if not os.path.exists(drive_path):
                raise FileNotFoundError(f"مسیر درایو در دسترس نیست: {drive_path}")

            dirs_since_checkpoint = 0
            while queue:
                if self._pause_event.is_set():
                    save_checkpoint("paused")
                    with self.db.connect() as conn:
                        conn.execute(
                            "UPDATE drives SET scan_status='paused', updated_at=? WHERE id=?",
                            (utc_now_iso(), drive_id),
                        )
                    self.db.log_activity(f"اسکن درایو {drive_label} متوقف موقت شد و وضعیت ذخیره گردید.", category="scanner")
                    return

                if self._cancel_event.is_set():
                    save_checkpoint("cancelled")
                    with self.db.connect() as conn:
                        conn.execute(
                            "UPDATE drives SET scan_status='cancelled', updated_at=? WHERE id=?",
                            (utc_now_iso(), drive_id),
                        )
                    self.db.log_activity(f"اسکن درایو {drive_label} لغو شد.", category="scanner")
                    return

                current_dir = queue.pop(0)
                with self._state_lock:
                    self._current_status["current_dir"] = current_dir

                try:
                    entries = list(os.scandir(current_dir))
                except OSError as exc:
                    record_error(current_dir, exc)
                    continue

                now = utc_now_iso()
                rel = os.path.relpath(current_dir, drive_path)
                depth = 0 if rel == "." else len(Path(rel).parts)
                try:
                    dir_mtime = os.stat(current_dir).st_mtime
                except OSError:
                    dir_mtime = 0.0

                with self.db.connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO folders (drive_id, path, parent_path, name, depth, mtime, is_missing, last_scan_session_id, last_seen_at)
                        VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            mtime=excluded.mtime, is_missing=0,
                            last_scan_session_id=excluded.last_scan_session_id, last_seen_at=excluded.last_seen_at
                        """,
                        (
                            drive_id,
                            os.path.normpath(current_dir),
                            os.path.dirname(os.path.normpath(current_dir)),
                            os.path.basename(current_dir.rstrip("/\\")) or drive_label,
                            depth,
                            dir_mtime,
                            session_id,
                            now,
                        ),
                    )
                    folder_row = conn.execute(
                        "SELECT id FROM folders WHERE path = ?", (os.path.normpath(current_dir),)
                    ).fetchone()
                    folder_id = int(folder_row["id"]) if folder_row else None

                ancestor_chain = get_ancestor_chain(current_dir)
                file_batch_new_or_updated: list[tuple] = []
                file_batch_seen_paths: list[str] = []

                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.lower() in IGNORED_DIR_NAMES:
                                continue
                            queue.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError as exc:
                        record_error(entry.path, exc)
                        continue

                    fname = entry.name
                    if fname.lower() in IGNORED_FILE_NAMES:
                        continue

                    norm_fpath = os.path.normpath(entry.path)
                    ext = os.path.splitext(fname)[1].lower()

                    if _is_poster_file(fname):
                        poster_candidates[os.path.normpath(current_dir)] = norm_fpath

                    if not scan_all_ext and ext not in ALL_MEDIA_EXTENSIONS and ext not in IMAGE_EXTENSIONS:
                        continue

                    try:
                        st = entry.stat(follow_symlinks=False)
                        size_bytes = int(st.st_size)
                        mtime = float(st.st_mtime)
                    except OSError as exc:
                        record_error(norm_fpath, exc)
                        continue

                    processed_files += 1
                    total_bytes += size_bytes

                    prev = existing_files.get(norm_fpath)
                    if prev and not prev["is_missing"] and int(prev["size_bytes"]) == size_bytes and abs(float(prev["mtime"]) - mtime) < 0.5:
                        # Unchanged file: just mark seen in this session
                        file_batch_seen_paths.append(norm_fpath)
                        continue

                    # New or modified file -> parse metadata
                    parsed = parse_media_name(fname, is_file=True, parent_path=current_dir)
                    canon_key, title_en, title_fa, year, mtype = _resolve_media_identity(
                        parsed, ancestor_chain, self.alias_mgr
                    )
                    fast_hash = _fast_file_signature(norm_fpath, size_bytes) if ext in (ALL_MEDIA_EXTENSIONS) else ""

                    if prev is None:
                        new_files += 1
                    else:
                        updated_files += 1

                    file_batch_new_or_updated.append(
                        (
                            norm_fpath,
                            os.path.normpath(current_dir),
                            folder_id,
                            fname,
                            os.path.splitext(fname)[0],
                            ext,
                            size_bytes,
                            mtime,
                            fast_hash,
                            mtype,
                            parsed,
                            canon_key,
                            title_en,
                            title_fa,
                            year,
                            1 if ext in ARCHIVE_EXTENSIONS else 0,
                        )
                    )

                # Commit batch for this folder
                with self.db.connect() as conn:
                    if file_batch_seen_paths:
                        conn.executemany(
                            "UPDATE files SET last_scan_session_id=?, last_seen_at=?, is_missing=0 WHERE path=?",
                            [(session_id, now, p) for p in file_batch_seen_paths],
                        )

                    for item in file_batch_new_or_updated:
                        (
                            norm_fpath,
                            norm_folder,
                            f_id,
                            fname,
                            stem,
                            ext,
                            size_bytes,
                            mtime,
                            fast_hash,
                            mtype,
                            parsed,
                            canon_key,
                            title_en,
                            title_fa,
                            year,
                            is_archive,
                        ) = item

                        # Skip indexing tiny poster/thumb images as standalone media items
                        if ext in IMAGE_EXTENSIONS and _is_poster_file(fname):
                            media_item_id = None
                        else:
                            media_item_id = self._upsert_media_item(
                                conn,
                                media_item_cache,
                                canon_key=canon_key,
                                title_en=title_en,
                                title_fa=title_fa,
                                media_type=mtype,
                                year=year,
                                drive_id=drive_id,
                                folder_path=norm_folder,
                                now=now,
                            )
                            if f_id and media_item_id:
                                conn.execute(
                                    "UPDATE folders SET media_item_id = COALESCE(media_item_id, ?) WHERE id = ?",
                                    (media_item_id, f_id),
                                )

                        conn.execute(
                            """
                            INSERT INTO files (
                                drive_id, folder_id, path, folder_path, filename, stem, extension,
                                size_bytes, mtime, fast_hash, media_type, media_item_id,
                                parsed_title_en, parsed_title_fa, parsed_year, parsed_season,
                                parsed_episode, parsed_abs_episode, parsed_part, parsed_chapter,
                                parsed_quality, parsed_release_info, is_archive, is_missing,
                                last_scan_session_id, last_seen_at, created_at, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                            ON CONFLICT(path) DO UPDATE SET
                                folder_id=excluded.folder_id,
                                folder_path=excluded.folder_path,
                                filename=excluded.filename,
                                stem=excluded.stem,
                                extension=excluded.extension,
                                size_bytes=excluded.size_bytes,
                                mtime=excluded.mtime,
                                fast_hash=excluded.fast_hash,
                                media_type=excluded.media_type,
                                media_item_id=excluded.media_item_id,
                                parsed_title_en=excluded.parsed_title_en,
                                parsed_title_fa=excluded.parsed_title_fa,
                                parsed_year=excluded.parsed_year,
                                parsed_season=excluded.parsed_season,
                                parsed_episode=excluded.parsed_episode,
                                parsed_abs_episode=excluded.parsed_abs_episode,
                                parsed_part=excluded.parsed_part,
                                parsed_chapter=excluded.parsed_chapter,
                                parsed_quality=excluded.parsed_quality,
                                parsed_release_info=excluded.parsed_release_info,
                                is_archive=excluded.is_archive,
                                is_missing=0,
                                last_scan_session_id=excluded.last_scan_session_id,
                                last_seen_at=excluded.last_seen_at,
                                updated_at=excluded.updated_at
                            """,
                            (
                                drive_id, f_id, norm_fpath, norm_folder, fname, stem, ext,
                                size_bytes, mtime, fast_hash, mtype, media_item_id,
                                parsed.title_en, parsed.title_fa, parsed.year, parsed.season,
                                parsed.episode, parsed.abs_episode, parsed.part, parsed.chapter,
                                parsed.quality, parsed.release_info, is_archive,
                                session_id, now, now, now,
                            ),
                        )

                        # Learn bilingual aliases automatically from parsed filenames!
                        if media_item_id:
                            for extra in [parsed.title_en, parsed.title_fa, *parsed.extra_aliases]:
                                if extra:
                                    self._learn_alias_in_tx(conn, media_item_id, canon_key, extra, now)

                processed_dirs += 1
                dirs_since_checkpoint += 1
                with self._state_lock:
                    self._current_status.update(
                        {
                            "processed_dirs": processed_dirs,
                            "processed_files": processed_files,
                            "new_files": new_files,
                            "updated_files": updated_files,
                            "error_count": error_count,
                        }
                    )

                if dirs_since_checkpoint >= 15:
                    save_checkpoint("running")
                    dirs_since_checkpoint = 0

            # Finalize: detect missing/deleted & renamed files on this drive ONLY
            deleted_files, renamed_files = self._reconcile_changes(drive_id, session_id)

            # Attach existing local poster.jpg / folder.jpg found during scan
            self._attach_local_posters(poster_candidates)

            # Rebuild duplicate markers & aggregate media item stats
            self._recompute_aggregates(drive_id)

            finished = utc_now_iso()
            with self.db.connect() as conn:
                conn.execute(
                    """
                    UPDATE scan_sessions
                    SET status='completed', updated_at=?, finished_at=?, current_dir='', dirs_queue_json='[]',
                        processed_dirs=?, processed_files=?, new_files=?, updated_files=?,
                        deleted_files=?, renamed_files=?, error_count=?, total_bytes_scanned=?
                    WHERE id=?
                    """,
                    (
                        finished, finished, processed_dirs, processed_files, new_files,
                        updated_files, deleted_files, renamed_files, error_count, total_bytes, session_id,
                    ),
                )
                total_f = conn.execute(
                    "SELECT COUNT(*) FROM files WHERE drive_id=? AND is_missing=0", (drive_id,)
                ).fetchone()[0]
                total_d = conn.execute(
                    "SELECT COUNT(*) FROM folders WHERE drive_id=? AND is_missing=0", (drive_id,)
                ).fetchone()[0]
                total_m = conn.execute(
                    "SELECT COUNT(DISTINCT media_item_id) FROM files WHERE drive_id=? AND is_missing=0 AND media_item_id IS NOT NULL",
                    (drive_id,),
                ).fetchone()[0]
                conn.execute(
                    """
                    UPDATE drives
                    SET scan_status='completed', last_scan_at=?, last_error=NULL,
                        total_files=?, total_folders=?, total_media_items=?, updated_at=?
                    WHERE id=?
                    """,
                    (finished, total_f, total_d, total_m, finished, drive_id),
                )

            with self._state_lock:
                self._current_status.update(
                    {
                        "deleted_files": deleted_files,
                        "renamed_files": renamed_files,
                        "current_dir": "",
                    }
                )

            self.db.log_activity(
                f"اسکن درایو {drive_label} تکمیل شد: {processed_files} فایل بررسی، {new_files} جدید، {updated_files} تغییریافته، {deleted_files} حذف‌شده، {renamed_files} تغییرنام‌یافته، {error_count} خطا.",
                category="scanner",
                details={"session_id": session_id, "drive_id": drive_id},
            )
        except Exception as exc:
            record_error(drive_path, exc)
            finished = utc_now_iso()
            with self.db.connect() as conn:
                conn.execute(
                    "UPDATE scan_sessions SET status='failed', updated_at=?, finished_at=?, error_count=? WHERE id=?",
                    (finished, finished, error_count, session_id),
                )
                conn.execute(
                    "UPDATE drives SET scan_status='failed', last_error=?, updated_at=? WHERE id=?",
                    (str(exc), finished, drive_id),
                )
            self.db.log_activity(f"خطا در اسکن درایو {drive_label}: {exc}", level="error", category="scanner")

    def _upsert_media_item(
        self,
        conn: Any,
        cache: dict[str, int],
        canon_key: str,
        title_en: str,
        title_fa: str,
        media_type: str,
        year: int | None,
        drive_id: int,
        folder_path: str,
        now: str,
    ) -> int:
        if canon_key in cache:
            mid = cache[canon_key]
            conn.execute(
                """
                UPDATE media_items
                SET title_en = CASE WHEN title_en = '' AND ? != '' THEN ? ELSE title_en END,
                    title_fa = CASE WHEN title_fa = '' AND ? != '' THEN ? ELSE title_fa END,
                    year = COALESCE(year, ?),
                    media_type = CASE WHEN media_type = 'other' AND ? != 'other' THEN ? ELSE media_type END,
                    last_scan_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (title_en, title_en, title_fa, title_fa, year, media_type, media_type, now, now, mid),
            )
            return mid

        row = conn.execute("SELECT id FROM media_items WHERE canonical_key = ?", (canon_key,)).fetchone()
        if row:
            mid = int(row["id"])
            conn.execute(
                """
                UPDATE media_items
                SET title_en = CASE WHEN title_en = '' AND ? != '' THEN ? ELSE title_en END,
                    title_fa = CASE WHEN title_fa = '' AND ? != '' THEN ? ELSE title_fa END,
                    year = COALESCE(year, ?),
                    media_type = CASE WHEN media_type = 'other' AND ? != 'other' THEN ? ELSE media_type END,
                    last_scan_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (title_en, title_en, title_fa, title_fa, year, media_type, media_type, now, now, mid),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO media_items (
                    canonical_key, title_en, title_fa, media_type, year,
                    primary_drive_id, primary_folder_path, last_scan_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (canon_key, title_en, title_fa, media_type, year, drive_id, folder_path, now, now, now),
            )
            mid = int(cur.lastrowid)
        cache[canon_key] = mid
        return mid

    def _learn_alias_in_tx(self, conn: Any, media_item_id: int, group_key: str, text: str, now: str) -> None:
        from .metadata import detect_language, normalize_for_search

        norm = normalize_for_search(text)
        if not norm or len(norm) < 2:
            return
        conn.execute(
            """
            INSERT OR IGNORE INTO aliases
                (media_item_id, group_key, alias_text, normalized_text, language, source, is_verified, created_at)
            VALUES (?, ?, ?, ?, ?, 'learned', 0, ?)
            """,
            (media_item_id, group_key, text.strip(), norm, detect_language(text), now),
        )

    def _reconcile_changes(self, drive_id: int, session_id: int) -> tuple[int, int]:
        """Mark unseen files/folders on this drive as missing and detect likely renames."""
        with self.db.connect() as conn:
            missing_rows = conn.execute(
                """
                SELECT id, path, size_bytes, fast_hash, filename
                FROM files
                WHERE drive_id = ? AND is_missing = 0 AND (last_scan_session_id IS NULL OR last_scan_session_id != ?)
                """,
                (drive_id, session_id),
            ).fetchall()
            if missing_rows:
                conn.executemany(
                    "UPDATE files SET is_missing = 1, updated_at = ? WHERE id = ?",
                    [(utc_now_iso(), int(r["id"])) for r in missing_rows],
                )
            conn.execute(
                """
                UPDATE folders SET is_missing = 1
                WHERE drive_id = ? AND is_missing = 0 AND (last_scan_session_id IS NULL OR last_scan_session_id != ?)
                """,
                (drive_id, session_id),
            )

            # Detect renamed/moved files (missing old file with same size + non-empty fast_hash as newly created file)
            renamed = 0
            new_rows = conn.execute(
                """
                SELECT id, path, size_bytes, fast_hash, filename
                FROM files
                WHERE drive_id = ? AND is_missing = 0 AND last_scan_session_id = ? AND fast_hash != ''
                """,
                (drive_id, session_id),
            ).fetchall()
            new_by_sig = {(int(r["size_bytes"]), str(r["fast_hash"])): r for r in new_rows}
            for mr in missing_rows:
                sig = (int(mr["size_bytes"]), str(mr["fast_hash"]))
                if sig[1] and sig in new_by_sig:
                    renamed += 1
            return len(missing_rows), renamed

    def _attach_local_posters(self, poster_candidates: dict[str, str]) -> None:
        if not poster_candidates:
            return
        with self.db.connect() as conn:
            for folder_path, poster_path in poster_candidates.items():
                conn.execute(
                    """
                    UPDATE media_items
                    SET poster_path = ?, poster_source = 'local_folder', updated_at = ?
                    WHERE id IN (
                        SELECT DISTINCT media_item_id FROM files
                        WHERE folder_path = ? AND media_item_id IS NOT NULL AND is_missing = 0
                    ) AND (poster_path = '' OR poster_path IS NULL)
                    """,
                    (poster_path, utc_now_iso(), folder_path),
                )

    def _recompute_aggregates(self, drive_id: int) -> None:
        """Compute duplicate groups, episode counts, seasons, and qualities."""
        with self.db.connect() as conn:
            # Reset duplicate flags on active files for this drive
            conn.execute("UPDATE files SET is_duplicate = 0, duplicate_group = '' WHERE is_missing = 0")

            # Mark duplicate groups by (media_item_id, season, episode) or identical (size_bytes, fast_hash)
            hash_dups = conn.execute(
                """
                SELECT size_bytes, fast_hash, COUNT(*) AS cnt
                FROM files
                WHERE is_missing = 0 AND size_bytes > 0 AND fast_hash != ''
                GROUP BY size_bytes, fast_hash
                HAVING cnt > 1
                """
            ).fetchall()
            for r in hash_dups:
                grp = f"hash:{r['size_bytes']}:{r['fast_hash']}"
                conn.execute(
                    "UPDATE files SET is_duplicate = 1, duplicate_group = ? WHERE is_missing = 0 AND size_bytes = ? AND fast_hash = ?",
                    (grp, r["size_bytes"], r["fast_hash"]),
                )

            # Episode duplicates inside same media item (same season & episode)
            ep_dups = conn.execute(
                """
                SELECT media_item_id, COALESCE(parsed_season, 1) AS s, parsed_episode AS e, COUNT(*) AS cnt
                FROM files
                WHERE is_missing = 0 AND media_item_id IS NOT NULL AND parsed_episode IS NOT NULL
                GROUP BY media_item_id, s, e
                HAVING cnt > 1
                """
            ).fetchall()
            for r in ep_dups:
                grp = f"ep:{r['media_item_id']}:S{r['s']}E{r['e']}"
                conn.execute(
                    """
                    UPDATE files SET is_duplicate = 1, duplicate_group = CASE WHEN duplicate_group = '' THEN ? ELSE duplicate_group END
                    WHERE is_missing = 0 AND media_item_id = ? AND COALESCE(parsed_season, 1) = ? AND parsed_episode = ?
                    """,
                    (grp, r["media_item_id"], r["s"], r["e"]),
                )

            # Recompute media_items stats
            items = conn.execute("SELECT id FROM media_items").fetchall()
            for ir in items:
                mid = int(ir["id"])
                files = conn.execute(
                    """
                    SELECT drive_id, folder_path, parsed_season, parsed_episode, parsed_abs_episode,
                           parsed_chapter, parsed_quality, is_duplicate
                    FROM files
                    WHERE media_item_id = ? AND is_missing = 0
                    """,
                    (mid,),
                ).fetchall()
                if not files:
                    continue
                folders = sorted({str(f["folder_path"]) for f in files})
                seasons = sorted({int(f["parsed_season"]) for f in files if f["parsed_season"] is not None})
                ep_set = {
                    (int(f["parsed_season"] or 1), int(f["parsed_episode"]))
                    for f in files
                    if f["parsed_episode"] is not None
                }
                ch_set = {float(f["parsed_chapter"]) for f in files if f["parsed_chapter"] is not None}
                qualities = sorted({str(f["parsed_quality"]) for f in files if f["parsed_quality"]})
                has_dup = 1 if any(int(f["is_duplicate"]) == 1 for f in files) else 0

                # Completeness check based on real episode/chapter numbers (NOT just file count!)
                completeness = "unknown"
                if ep_set:
                    by_season: dict[int, list[int]] = {}
                    for s, e in ep_set:
                        by_season.setdefault(s, []).append(e)
                    has_gap = False
                    for s, eps in by_season.items():
                        eps_sorted = sorted(eps)
                        expected = set(range(1, max(eps_sorted) + 1))
                        if expected - set(eps_sorted):
                            has_gap = True
                            break
                    completeness = "incomplete" if has_gap else "complete_so_far"
                elif ch_set:
                    ch_ints = sorted({int(c) for c in ch_set if c == int(c)})
                    if ch_ints:
                        expected_ch = set(range(1, max(ch_ints) + 1))
                        completeness = "incomplete" if (expected_ch - set(ch_ints)) else "complete_so_far"

                conn.execute(
                    """
                    UPDATE media_items
                    SET primary_drive_id = ?, primary_folder_path = ?,
                        folder_count = ?, file_count = ?, episode_count = ?,
                        seasons_json = ?, qualities_json = ?, has_duplicates = ?,
                        completeness_status = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(files[0]["drive_id"]),
                        folders[0],
                        len(folders),
                        len(files),
                        len(ep_set) if ep_set else len(ch_set),
                        json.dumps(seasons),
                        json.dumps(qualities),
                        has_dup,
                        completeness,
                        utc_now_iso(),
                        mid,
                    ),
                )
