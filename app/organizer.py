"""Safe incoming-file analyzer and preview-first archive organizer.

Safety guarantees:
- Preview/analysis NEVER modifies, moves, renames, or deletes any file.
- Execution strictly requires explicit user_confirmed=True AND refuses to overwrite existing files.
- Ambiguous matches are flagged for manual review instead of guessing.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

from .aliases import AliasManager
from .config import ALL_MEDIA_EXTENSIONS, IGNORED_FILE_NAMES
from .database import Database, utc_now_iso
from .metadata import parse_media_name
from .search import SmartSearchEngine

WIN_INVALID_CHARS = re.compile(r'[<>:"/\\|?*]')


def sanitize_folder_name(name: str) -> str:
    """Remove characters forbidden in Windows folder/file names."""
    cleaned = WIN_INVALID_CHARS.sub(" ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "Untitled"


def format_standard_folder_name(
    title_en: str,
    title_fa: str,
    year: int | None,
    template: str = "{english_title} - {persian_title} ({year})",
) -> str:
    """Build standardized folder name like 'Cang Yuan Tu - شکارچی شیطان (2026)'."""
    en = title_en.strip()
    fa = title_fa.strip()
    if en and fa and year:
        name = template.format(english_title=en, persian_title=fa, year=year)
    elif en and fa:
        name = f"{en} - {fa}"
    elif en and year:
        name = f"{en} ({year})"
    elif fa and year:
        name = f"{fa} ({year})"
    else:
        name = en or fa or "Untitled"
    return sanitize_folder_name(name)


def _detect_season_subfolder(base_folder: str, season: int | None) -> str | None:
    """If base_folder already separates seasons into subfolders, pick the matching one."""
    if season is None or not os.path.isdir(base_folder):
        return None
    try:
        subdirs = [d for d in os.scandir(base_folder) if d.is_dir()]
    except OSError:
        return None
    season_patterns = [
        re.compile(rf"(?i)^(?:season|s|فصل)\s*0*{season}(?!\d)"),
        re.compile(rf"(?i)\b0*{season}(?:st|nd|rd|th)\s+season\b"),
    ]
    for d in subdirs:
        if any(pat.search(d.name) for pat in season_patterns):
            return d.path
    return None


class ArchiveOrganizer:
    """Analyzes incoming downloads and prepares safe, user-approved organization plans."""

    def __init__(self, db: Database, alias_mgr: AliasManager, search_engine: SmartSearchEngine) -> None:
        self.db = db
        self.alias_mgr = alias_mgr
        self.search_engine = search_engine

    def preview_incoming_folder(
        self,
        incoming_folder: str,
        target_root_folder: str = "",
    ) -> dict[str, Any]:
        """Scan incoming folder read-only and generate a complete preview plan."""
        inc = os.path.normpath(incoming_folder.strip())
        if not inc or not os.path.isdir(inc):
            raise ValueError(f"پوشه فایل‌های جدید وجود ندارد یا معتبر نیست: {inc}")

        template = self.db.get_setting("folder_template", "{english_title} - {persian_title} ({year})")
        default_root = target_root_folder.strip() or self._guess_default_target_root()

        items: list[dict[str, Any]] = []
        for root, _, filenames in os.walk(inc):
            for fname in sorted(filenames):
                if fname.lower() in IGNORED_FILE_NAMES:
                    continue
                ext = os.path.splitext(fname)[1].lower()
                if ext not in ALL_MEDIA_EXTENSIONS:
                    continue
                full_path = os.path.normpath(os.path.join(root, fname))
                try:
                    size_bytes = os.path.getsize(full_path)
                except OSError:
                    size_bytes = 0

                parsed = parse_media_name(fname, is_file=True, parent_path=root)
                query_text = parsed.title_en or parsed.title_fa or fname
                search_res = self.search_engine.search(query_text, limit=5)
                hits = search_res["results"]

                duplicate_found = False
                ambiguous = False
                reason = ""
                action = "create_new_folder"
                proposed_folder = ""
                matched_media: dict[str, Any] | None = None
                confidence = 0.0

                if hits:
                    top = hits[0]
                    confidence = float(top["score"])
                    # Flag ambiguity if two different works scored closely
                    if len(hits) >= 2 and abs(float(hits[0]["score"]) - float(hits[1]["score"])) < 7.0 and top["score"] < 96.0:
                        ambiguous = True
                        action = "needs_review"
                        reason = f"چند اثر مشابه پیدا شد ({top['title_en'] or top['title_fa']} و {hits[1]['title_en'] or hits[1]['title_fa']}). نیاز به تأیید دستی شما دارد."
                    elif top["score"] >= 76.0:
                        matched_media = {
                            "id": top["id"],
                            "title_en": top["title_en"],
                            "title_fa": top["title_fa"],
                            "year": top["year"],
                            "folder_count": top["folder_count"],
                        }
                        base_folder = top["locations"][0]["folder_path"]
                        season_sub = _detect_season_subfolder(base_folder, parsed.season)
                        if season_sub:
                            proposed_folder = season_sub
                            reason = f"پوشه اثر در آرشیو پیدا شد و فصل {parsed.season} پوشه جداگانه دارد."
                        elif parsed.season is not None and any("season" in os.path.basename(loc["folder_path"]).lower() for loc in top["locations"]):
                            proposed_folder = os.path.join(os.path.dirname(base_folder), f"Season {parsed.season:02d}")
                            reason = f"پوشه فصل‌های این اثر جداست؛ پوشه فصل {parsed.season} پیشنهاد می‌شود."
                        else:
                            proposed_folder = base_folder
                            reason = f"تطابق با اثر موجود «{top['title_en'] or top['title_fa']}» (امتیاز {top['score']})."

                        duplicate_found = self._check_episode_exists(
                            int(top["id"]), parsed.season, parsed.episode, parsed.chapter, fname
                        )
                        action = "skip_duplicate" if duplicate_found else "move_to_existing"
                        if duplicate_found:
                            reason = "این قسمت یا چپتر از قبل در آرشیو موجود است؛ برای جلوگیری از نسخه تکراری جابه‌جا نشود."
                    else:
                        ambiguous = True
                        action = "needs_review"
                        reason = f"شباهت قطعی نیست (بهترین گزینه: {top['title_en'] or top['title_fa']} با امتیاز {top['score']})."

                if action == "create_new_folder":
                    std_name = format_standard_folder_name(parsed.title_en, parsed.title_fa, parsed.year, template)
                    if default_root:
                        proposed_folder = os.path.join(default_root, std_name)
                        if parsed.season is not None:
                            proposed_folder = os.path.join(proposed_folder, f"Season {parsed.season:02d}")
                    else:
                        proposed_folder = os.path.join(inc, "_آماده_انتقال", std_name)
                    reason = "این اثر در آرشیو اسکن‌شده وجود ندارد؛ ساخت پوشه جدید با نام استاندارد پیشنهاد می‌شود."

                proposed_dest = os.path.normpath(os.path.join(proposed_folder, fname)) if proposed_folder else ""
                items.append(
                    {
                        "source_path": full_path,
                        "filename": fname,
                        "size_bytes": size_bytes,
                        "parsed": parsed.to_dict(),
                        "action": action,
                        "ambiguous": ambiguous,
                        "duplicate_found": duplicate_found,
                        "confidence": confidence,
                        "matched_media": matched_media,
                        "proposed_folder": proposed_folder,
                        "proposed_dest": proposed_dest,
                        "reason": reason,
                        "alternative_matches": [
                            {
                                "id": h["id"],
                                "title_en": h["title_en"],
                                "title_fa": h["title_fa"],
                                "score": h["score"],
                                "folder_path": h["locations"][0]["folder_path"] if h["locations"] else "",
                            }
                            for h in hits[:3]
                        ],
                    }
                )

        summary = {
            "total": len(items),
            "move_to_existing": sum(1 for x in items if x["action"] == "move_to_existing"),
            "create_new_folder": sum(1 for x in items if x["action"] == "create_new_folder"),
            "skip_duplicate": sum(1 for x in items if x["action"] == "skip_duplicate"),
            "needs_review": sum(1 for x in items if x["action"] == "needs_review"),
        }
        return {
            "incoming_folder": inc,
            "target_root_folder": default_root,
            "folder_template": template,
            "read_only_mode": self.db.get_bool_setting("read_only_mode", True),
            "summary": summary,
            "items": items,
        }

    def apply_plan(self, approved_items: list[dict[str, Any]], user_confirmed: bool = False) -> dict[str, Any]:
        """Execute ONLY explicitly approved items after user confirmation. Never overwrites files."""
        if not user_confirmed:
            raise PermissionError("اجرای جابه‌جایی بدون تأیید صریح کاربر مجاز نیست.")

        moved: list[dict[str, str]] = []
        skipped: list[dict[str, str]] = []
        errors: list[dict[str, str]] = []

        for item in approved_items:
            src = os.path.normpath(str(item.get("source_path", "")))
            dst = os.path.normpath(str(item.get("proposed_dest", "")))
            if not src or not dst:
                skipped.append({"source_path": src, "reason": "مسیر مبدا یا مقصد خالی است."})
                continue
            if not os.path.isfile(src):
                errors.append({"source_path": src, "error": "فایل مبدا پیدا نشد."})
                continue
            if os.path.exists(dst):
                skipped.append({"source_path": src, "dest_path": dst, "reason": "فایلی با همین نام در مقصد وجود دارد؛ بازنویسی انجام نشد."})
                continue
            try:
                dst_dir = os.path.dirname(dst)
                os.makedirs(dst_dir, exist_ok=True)
                shutil.move(src, dst)
                moved.append({"source_path": src, "dest_path": dst})
                self.db.log_activity(
                    f"فایل با تأیید کاربر منتقل شد: {os.path.basename(src)} ← {dst_dir}",
                    level="action",
                    category="organizer",
                    details={"source": src, "destination": dst},
                )
            except OSError as exc:
                errors.append({"source_path": src, "error": str(exc)})
                self.db.log_activity(f"خطا در انتقال فایل {src}: {exc}", level="error", category="organizer")

        return {
            "moved_count": len(moved),
            "skipped_count": len(skipped),
            "error_count": len(errors),
            "moved": moved,
            "skipped": skipped,
            "errors": errors,
            "timestamp": utc_now_iso(),
        }

    def _check_episode_exists(
        self,
        media_item_id: int,
        season: int | None,
        episode: int | None,
        chapter: float | None,
        filename: str,
    ) -> bool:
        with self.db.connect() as conn:
            # Exact filename check
            if conn.execute(
                "SELECT 1 FROM files WHERE media_item_id = ? AND is_missing = 0 AND LOWER(filename) = LOWER(?) LIMIT 1",
                (media_item_id, filename),
            ).fetchone():
                return True
            if episode is not None:
                s = season if season is not None else 1
                if conn.execute(
                    "SELECT 1 FROM files WHERE media_item_id = ? AND is_missing = 0 AND COALESCE(parsed_season, 1) = ? AND parsed_episode = ? LIMIT 1",
                    (media_item_id, s, episode),
                ).fetchone():
                    return True
            if chapter is not None:
                if conn.execute(
                    "SELECT 1 FROM files WHERE media_item_id = ? AND is_missing = 0 AND parsed_chapter = ? LIMIT 1",
                    (media_item_id, chapter),
                ).fetchone():
                    return True
        return False

    def _guess_default_target_root(self) -> str:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT path FROM drives WHERE is_selected = 1 ORDER BY last_scan_at DESC LIMIT 1"
            ).fetchone()
            return str(row["path"]) if row else ""
