"""Application paths, constants, and default configuration."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def get_base_dir() -> Path:
    """Return directory containing application code or bundled resources."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".smam_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def get_data_dir() -> Path:
    """Return persistent writable data directory next to executable or user AppData."""
    custom = os.environ.get("SMAM_DATA_DIR")
    if custom:
        data_dir = Path(custom).expanduser().resolve()
    elif getattr(sys, "frozen", False):
        portable_dir = Path(sys.executable).resolve().parent / "data"
        if _is_dir_writable(portable_dir):
            data_dir = portable_dir
        elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
            data_dir = Path(os.environ["LOCALAPPDATA"]) / "SmartMediaArchiveManager" / "data"
        else:
            data_dir = Path.home() / ".smart_media_archive_manager" / "data"
    else:
        data_dir = Path(__file__).resolve().parent.parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "posters").mkdir(parents=True, exist_ok=True)
    return data_dir


BASE_DIR = get_base_dir()
BROWSER_UI_DIR = BASE_DIR / "browser_ui"
DATA_DIR = get_data_dir()
POSTERS_DIR = DATA_DIR / "posters"
DB_PATH = DATA_DIR / "archive.db"

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

# Supported media extensions by broad category
VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".webm",
    ".m4v", ".mpg", ".mpeg", ".ts", ".m2ts", ".ogv", ".3gp",
}
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".idx"}
ARCHIVE_EXTENSIONS = {".zip", ".rar", ".7z", ".cbz", ".cbr", ".cb7"}
BOOK_EXTENSIONS = {".pdf", ".epub", ".mobi", ".azw3", ".djvu"}
AUDIO_EXTENSIONS = {".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
GAME_EXTENSIONS = {".iso", ".nfo", ".exe", ".msi", ".nsp", ".xci", ".pkg", ".rom", ".bin", ".cue"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}

ALL_MEDIA_EXTENSIONS = (
    VIDEO_EXTENSIONS
    | SUBTITLE_EXTENSIONS
    | ARCHIVE_EXTENSIONS
    | BOOK_EXTENSIONS
    | AUDIO_EXTENSIONS
    | GAME_EXTENSIONS
)

MEDIA_TYPES = [
    ("anime", "انیمه (Anime)"),
    ("donghua", "دونگهوا (Donghua)"),
    ("animation", "انیمیشن (Animation)"),
    ("cartoon", "کارتون (Cartoon)"),
    ("movie", "فیلم (Movies)"),
    ("tv_series", "سریال (TV Series)"),
    ("manhwa", "مانهوا (Manhwa)"),
    ("manga", "مانگا (Manga)"),
    ("comics", "کمیک (Comics)"),
    ("pdf", "کتاب / PDF"),
    ("music", "موسیقی (Music)"),
    ("game", "بازی (Games)"),
    ("other", "سایر"),
]

# Skip OS metadata folders during archive scan to avoid permission noise
IGNORED_DIR_NAMES = {
    "$recycle.bin",
    "system volume information",
    "recovery",
    "$winreagent",
    ".trash-1000",
    ".trashes",
    "lost+found",
    "__pycache__",
}

IGNORED_FILE_NAMES = {
    "desktop.ini",
    "thumbs.db",
    ".ds_store",
    "pagefile.sys",
    "hiberfil.sys",
    "swapfile.sys",
}

DEFAULT_SETTINGS = {
    "read_only_mode": "true",
    "default_drive": "D:\\",
    "incoming_folder": "",
    "folder_template": "{english_title} - {persian_title} ({year})",
    "folder_template_no_fa": "{english_title} ({year})",
    "folder_template_no_year": "{english_title} - {persian_title}",
    "poster_filename": "poster.jpg",
    "secondary_poster_filename": "folder.jpg",
    "save_secondary_poster": "false",
    "scan_all_extensions": "true",
    "fuzzy_threshold": "62",
    "preferred_quality": "1080p",
    "fallback_quality": "720p",
    "tmdb_api_key": "",
    "online_lookup_enabled": "true",
    "theme": "dark",
    "language": "fa",
    "auto_open_browser": "true",
    "target_archive_roots_json": "{}",
}
