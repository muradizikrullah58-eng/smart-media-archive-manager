"""Shared FastAPI backend serving both the Windows Desktop UI and local Browser UI."""

from __future__ import annotations

import json
import mimetypes
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __app_name__, __version__
from .aliases import AliasManager
from .config import BROWSER_UI_DIR, MEDIA_TYPES, POSTERS_DIR
from .database import Database, utc_now_iso
from .drive_manager import DriveManager
from .episodes import EpisodeAnalyzer
from .explorer import open_in_file_manager
from .metadata import parse_media_name
from .organizer import ArchiveOrganizer
from .posters import PosterManager
from .scanner import ArchiveScanner
from .search import SmartSearchEngine
from .telegram_module.client_adapter import TelegramSourceManager


# --- Request schemas ---
class DriveSelectRequest(BaseModel):
    selected: bool


class SelectAllRequest(BaseModel):
    selected: bool


class CustomDriveRequest(BaseModel):
    path: str
    label: str = ""
    display_name: str = ""
    media_hint: str = ""
    select: bool = True
    notes: str = ""


class DriveUpdateRequest(BaseModel):
    display_name: str | None = None
    media_hint: str | None = None
    notes: str | None = None


class ScanStartRequest(BaseModel):
    drive_ids: list[int] = Field(default_factory=list)
    scan_type: str = "incremental"


class AliasCreateRequest(BaseModel):
    primary_name: str
    alias_name: str
    media_item_id: int | None = None


class MediaUpdateRequest(BaseModel):
    title_en: str | None = None
    title_fa: str | None = None
    year: int | None = None
    media_type: str | None = None
    learn_aliases: bool = True


class PosterSearchRequest(BaseModel):
    title_en: str = ""
    title_fa: str = ""
    media_type: str = "anime"
    year: int | None = None


class PosterAttachRequest(BaseModel):
    media_item_id: int
    poster_url: str
    provider: str = "online"
    external_id: str = ""
    overview: str = ""
    save_to_media_folder: bool = True


class OrganizerPreviewRequest(BaseModel):
    incoming_folder: str
    target_root_folder: str = ""


class OrganizerApplyRequest(BaseModel):
    items: list[dict[str, Any]]
    user_confirmed: bool = False


class ExplorerRequest(BaseModel):
    path: str


class ParseTestRequest(BaseModel):
    name: str
    is_file: bool = True


class SettingsUpdateRequest(BaseModel):
    values: dict[str, str]


class TelegramSourceCreateRequest(BaseModel):
    title: str
    source_type: str = "channel"
    identifier: str
    media_type: str = "anime"
    preferred_quality: str = "1080p"
    fallback_quality: str = "720p"
    notes: str = ""


class AppContext:
    """Holds shared backend services backed by one SQLite database."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db = Database(db_path)
        self.drive_mgr = DriveManager(self.db)
        self.alias_mgr = AliasManager(self.db)
        self.scanner = ArchiveScanner(self.db, self.drive_mgr, self.alias_mgr)
        self.search_engine = SmartSearchEngine(self.db, self.alias_mgr)
        self.episode_analyzer = EpisodeAnalyzer(self.db)
        self.organizer = ArchiveOrganizer(self.db, self.alias_mgr, self.search_engine)
        self.poster_mgr = PosterManager(self.db)
        self.telegram_mgr = TelegramSourceManager(self.db)
        # Detect connected drives cleanly (selecting only D:\ if present on first launch)
        self.drive_mgr.refresh_drives(ensure_default_selection=True)


def create_app(db_path: Path | str | None = None) -> FastAPI:
    ctx = AppContext(db_path)
    app = FastAPI(title=__app_name__, version=__version__)
    app.state.ctx = ctx

    if BROWSER_UI_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(BROWSER_UI_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def serve_index() -> HTMLResponse:
        index_file = BROWSER_UI_DIR / "index.html"
        if not index_file.exists():
            return HTMLResponse("<h1>Smart Media Archive Manager</h1><p>UI files not found.</p>")
        return HTMLResponse(index_file.read_text(encoding="utf-8"))

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> HTMLResponse:
        return HTMLResponse(status_code=204, content="")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "app": __app_name__, "version": __version__, "db_path": str(ctx.db.db_path)}

    @app.get("/api/dashboard")
    def dashboard() -> dict[str, Any]:
        return {
            "stats": ctx.db.get_dashboard_stats(),
            "scan": ctx.scanner.get_status(),
            "drives": ctx.drive_mgr.list_drives(),
            "recent_logs": ctx.db.get_activity_logs(limit=15),
            "media_types": [{"key": k, "label": v} for k, v in MEDIA_TYPES],
            "read_only_mode": ctx.db.get_bool_setting("read_only_mode", True),
        }

    # --- Drives ---
    @app.get("/api/drives")
    def list_drives() -> dict[str, Any]:
        return {"drives": ctx.drive_mgr.list_drives()}

    @app.post("/api/drives/refresh")
    def refresh_drives() -> dict[str, Any]:
        return {"drives": ctx.drive_mgr.refresh_drives(ensure_default_selection=False)}

    @app.post("/api/drives/custom")
    def add_custom_drive(req: CustomDriveRequest) -> dict[str, Any]:
        try:
            drv = ctx.drive_mgr.register_custom_drive(
                path_str=req.path,
                label=req.label,
                display_name=req.display_name,
                media_hint=req.media_hint,
                select=req.select,
                notes=req.notes,
            )
            return {"drive": drv}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/drives/{drive_id}/select")
    def select_drive(drive_id: int, req: DriveSelectRequest) -> dict[str, Any]:
        try:
            return {"drive": ctx.drive_mgr.set_drive_selection(drive_id, req.selected)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/drives/select-all")
    def select_all_drives(req: SelectAllRequest) -> dict[str, Any]:
        return {"drives": ctx.drive_mgr.set_all_selections(req.selected)}

    @app.patch("/api/drives/{drive_id}")
    def update_drive(drive_id: int, req: DriveUpdateRequest) -> dict[str, Any]:
        try:
            return {"drive": ctx.drive_mgr.update_drive_notes(drive_id, req.display_name, req.media_hint, req.notes)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/drives/{drive_id}")
    def delete_custom_drive(drive_id: int) -> dict[str, Any]:
        try:
            ctx.drive_mgr.remove_custom_drive(drive_id)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/drives/{drive_id}/report")
    def drive_report(drive_id: int) -> dict[str, Any]:
        try:
            return ctx.drive_mgr.get_drive_report(drive_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Scanner ---
    @app.post("/api/scan/start")
    def start_scan(req: ScanStartRequest) -> dict[str, Any]:
        drive_ids = req.drive_ids or [d["id"] for d in ctx.drive_mgr.get_selected_drives()]
        try:
            session_ids = ctx.scanner.start_scan_async(drive_ids, scan_type=req.scan_type)
            return {"session_ids": session_ids, "status": "started"}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/scan/pause")
    def pause_scan() -> dict[str, Any]:
        return {"requested": ctx.scanner.request_pause()}

    @app.post("/api/scan/cancel")
    def cancel_scan() -> dict[str, Any]:
        return {"requested": ctx.scanner.request_cancel()}

    @app.post("/api/scan/resume/{session_id}")
    def resume_scan(session_id: int) -> dict[str, Any]:
        try:
            sid = ctx.scanner.resume_session_async(session_id)
            return {"session_id": sid, "status": "resumed"}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/scan/status")
    def scan_status() -> dict[str, Any]:
        return ctx.scanner.get_status()

    # --- Smart Search ---
    @app.get("/api/search")
    def smart_search(
        q: str = Query(default=""),
        media_type: str = Query(default=""),
        drive_id: int | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        return ctx.search_engine.search(q, media_type=media_type, drive_id=drive_id, limit=limit)

    # --- Media Library ---
    @app.get("/api/media")
    def list_media(
        media_type: str = Query(default=""),
        completeness: str = Query(default=""),
        missing_poster: bool = Query(default=False),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        sql = """
            SELECT m.*, d.label AS drive_label
            FROM media_items m
            LEFT JOIN drives d ON d.id = m.primary_drive_id
            WHERE m.file_count > 0
        """
        params: list[Any] = []
        if media_type:
            sql += " AND m.media_type = ?"
            params.append(media_type)
        if completeness:
            sql += " AND m.completeness_status = ?"
            params.append(completeness)
        if missing_poster:
            sql += " AND (m.poster_path IS NULL OR m.poster_path = '')"
        sql += " ORDER BY m.updated_at DESC, m.id DESC LIMIT ?"
        params.append(limit)
        with ctx.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["seasons"] = json.loads(d.pop("seasons_json", "[]") or "[]")
            d["qualities"] = json.loads(d.pop("qualities_json", "[]") or "[]")
            d["has_duplicates"] = bool(d["has_duplicates"])
            d["user_verified"] = bool(d["user_verified"])
            items.append(d)
        return {"items": items, "total": len(items)}

    @app.get("/api/media/{media_id}")
    def get_media(media_id: int) -> dict[str, Any]:
        with ctx.db.connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="اثر مورد نظر یافت نشد.")
            files = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT f.*, d.label AS drive_label
                    FROM files f
                    JOIN drives d ON d.id = f.drive_id
                    WHERE f.media_item_id = ? AND f.is_missing = 0
                    ORDER BY COALESCE(f.parsed_season, 1), COALESCE(f.parsed_episode, 0), COALESCE(f.parsed_chapter, 0), f.filename
                    """,
                    (media_id,),
                ).fetchall()
            ]
            aliases = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM aliases WHERE media_item_id = ? OR group_key = ?",
                    (media_id, row["canonical_key"]),
                ).fetchall()
            ]
        item = dict(row)
        item["seasons"] = json.loads(item.pop("seasons_json", "[]") or "[]")
        item["qualities"] = json.loads(item.pop("qualities_json", "[]") or "[]")
        item["has_duplicates"] = bool(item["has_duplicates"])
        return {"item": item, "files": files, "aliases": aliases}

    @app.patch("/api/media/{media_id}")
    def update_media(media_id: int, req: MediaUpdateRequest) -> dict[str, Any]:
        with ctx.db.connect() as conn:
            row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="اثر مورد نظر یافت نشد.")
            new_en = req.title_en if req.title_en is not None else row["title_en"]
            new_fa = req.title_fa if req.title_fa is not None else row["title_fa"]
            new_year = req.year if req.year is not None else row["year"]
            new_type = req.media_type if req.media_type is not None else row["media_type"]
            conn.execute(
                """
                UPDATE media_items
                SET title_en = ?, title_fa = ?, year = ?, media_type = ?, user_verified = 1, updated_at = ?
                WHERE id = ?
                """,
                (new_en, new_fa, new_year, new_type, utc_now_iso(), media_id),
            )
        if req.learn_aliases:
            gk = str(row["canonical_key"])
            if new_en:
                ctx.alias_mgr.learn_alias(media_id, new_en, gk)
            if new_fa:
                ctx.alias_mgr.learn_alias(media_id, new_fa, gk)
            ctx.alias_mgr.link_group_to_media(gk, media_id)
        ctx.db.log_activity(f"اطلاعات اثر اصلاح و یادگیری شد: {new_en} / {new_fa}", level="action", category="media")
        return get_media(media_id)

    @app.get("/api/media/{media_id}/episodes")
    def media_episodes(media_id: int) -> dict[str, Any]:
        try:
            return ctx.episode_analyzer.analyze_media_item(media_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/media/{media_id}/poster-image")
    def serve_poster_image(media_id: int) -> FileResponse:
        with ctx.db.connect() as conn:
            row = conn.execute("SELECT poster_path FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row or not row["poster_path"]:
            raise HTTPException(status_code=404, detail="پوستر ثبت نشده است.")
        p = Path(str(row["poster_path"]))
        if not p.is_file():
            raise HTTPException(status_code=404, detail="فایل پوستر روی دیسک پیدا نشد.")
        # Restrict serving to posters cache or allowed image extensions only
        mime, _ = mimetypes.guess_type(str(p))
        if not (mime and mime.startswith("image/")):
            raise HTTPException(status_code=400, detail="نوع فایل تصویر نامعتبر است.")
        return FileResponse(str(p), media_type=mime)

    # --- Episodes Overview ---
    @app.get("/api/episodes/overview")
    def episodes_overview(only_issues: bool = Query(default=False)) -> dict[str, Any]:
        return {"reports": ctx.episode_analyzer.get_completeness_overview(only_issues=only_issues)}

    # --- Aliases ---
    @app.get("/api/aliases")
    def list_aliases(q: str = Query(default="")) -> dict[str, Any]:
        return {"groups": ctx.alias_mgr.list_groups(query=q)}

    @app.post("/api/aliases")
    def create_alias(req: AliasCreateRequest) -> dict[str, Any]:
        try:
            return ctx.alias_mgr.add_alias_pair(req.primary_name, req.alias_name, req.media_item_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/aliases/{alias_id}")
    def remove_alias(alias_id: int) -> dict[str, Any]:
        try:
            ctx.alias_mgr.delete_alias(alias_id)
            return {"ok": True}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Posters ---
    @app.post("/api/posters/search")
    def search_posters(req: PosterSearchRequest) -> dict[str, Any]:
        return ctx.poster_mgr.search_candidates(req.title_en, req.title_fa, req.media_type, req.year)

    @app.post("/api/posters/attach")
    def attach_poster(req: PosterAttachRequest) -> dict[str, Any]:
        try:
            return ctx.poster_mgr.download_and_attach_poster(
                media_item_id=req.media_item_id,
                poster_url=req.poster_url,
                provider=req.provider,
                external_id=req.external_id,
                overview=req.overview,
                save_to_media_folder=req.save_to_media_folder,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/posters/upload/{media_id}")
    async def upload_poster(media_id: int, file: UploadFile = File(...)) -> dict[str, Any]:
        try:
            data = await file.read()
            return ctx.poster_mgr.save_manual_poster(media_id, data, file.filename or "poster.jpg")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Organizer (Preview first!) ---
    @app.post("/api/organizer/preview")
    def organizer_preview(req: OrganizerPreviewRequest) -> dict[str, Any]:
        try:
            return ctx.organizer.preview_incoming_folder(req.incoming_folder, req.target_root_folder)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/organizer/apply")
    def organizer_apply(req: OrganizerApplyRequest) -> dict[str, Any]:
        try:
            return ctx.organizer.apply_plan(req.items, user_confirmed=req.user_confirmed)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Parse Tester ---
    @app.post("/api/parse-test")
    def parse_test(req: ParseTestRequest) -> dict[str, Any]:
        return parse_media_name(req.name, is_file=req.is_file).to_dict()

    # --- File Explorer ---
    @app.post("/api/open-explorer")
    def open_explorer(req: ExplorerRequest) -> dict[str, Any]:
        try:
            return open_in_file_manager(req.path)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    # --- Logs & Errors ---
    @app.get("/api/logs")
    def get_logs(level: str = Query(default=""), limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
        return {"logs": ctx.db.get_activity_logs(limit=limit, level=level or None)}

    @app.get("/api/errors")
    def get_errors(drive_id: int | None = Query(default=None), limit: int = Query(default=200, ge=1, le=500)) -> dict[str, Any]:
        return {"errors": ctx.db.get_scan_errors(limit=limit, drive_id=drive_id)}

    # --- Settings ---
    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return {"settings": ctx.db.get_all_settings()}

    @app.patch("/api/settings")
    def update_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
        for k, v in req.values.items():
            ctx.db.set_setting(k, str(v))
        ctx.db.log_activity("تنظیمات برنامه به‌روزرسانی شد.", category="settings")
        return {"settings": ctx.db.get_all_settings()}

    # --- Telegram (Phase 6 isolated module) ---
    @app.get("/api/telegram/status")
    def telegram_status() -> dict[str, Any]:
        return ctx.telegram_mgr.get_status()

    @app.post("/api/telegram/sources")
    def add_telegram_source(req: TelegramSourceCreateRequest) -> dict[str, Any]:
        try:
            return {"source": ctx.telegram_mgr.add_source(**req.model_dump())}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/telegram/sources/{source_id}")
    def delete_telegram_source(source_id: int) -> dict[str, Any]:
        ctx.telegram_mgr.remove_source(source_id)
        return {"ok": True}

    return app
