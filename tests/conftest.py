"""Shared pytest fixtures building a realistic D:\\-like archive tree with user's exact samples."""

from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.aliases import AliasManager
from app.database import Database
from app.drive_manager import DriveManager
from app.episodes import EpisodeAnalyzer
from app.organizer import ArchiveOrganizer
from app.scanner import ArchiveScanner
from app.search import SmartSearchEngine


@pytest.fixture
def temp_env(tmp_path: Path):
    """Create isolated SQLite DB, simulated D: drive, unselected E: drive, and Downloads folder."""
    db_path = tmp_path / "test_archive.db"
    drive_d = tmp_path / "SIM_DRIVE_D"
    drive_e = tmp_path / "SIM_DRIVE_E"
    downloads = tmp_path / "Downloads"

    # Realistic multi-layer folder structure using user's EXACT naming examples
    (drive_d / "Donghua" / "Cang Yuan Tu - شکارچی شیطان").mkdir(parents=True)
    (drive_d / "Donghua" / "Cang Yuan Tu - شکارچی شیطان" / "S01E01.1080p.mkv").write_bytes(b"A" * 2048)
    (drive_d / "Donghua" / "Cang Yuan Tu - شکارچی شیطان" / "S01E02.1080p.mkv").write_bytes(b"B" * 2048)
    # Episode 3 intentionally missing to test gap detection!
    (drive_d / "Donghua" / "Cang Yuan Tu - شکارچی شیطان" / "S01E04.1080p.mkv").write_bytes(b"D" * 2048)
    (drive_d / "Donghua" / "Cang Yuan Tu - شکارچی شیطان" / "S01E04.720p.mkv").write_bytes(b"E" * 1024)

    # Xian Ni inside unrelated nested folder (must still be discovered by filename/folder!)
    (drive_d / "Random_Stuff" / "Xian Ni - مرتد جاودانه").mkdir(parents=True)
    (drive_d / "Random_Stuff" / "Xian Ni - مرتد جاودانه" / "Xian Ni - مرتد جاودانه EP01 1080p.mkv").write_bytes(b"X1" * 1000)

    # Azure Legacy exact sample
    (drive_d / "Anime" / "Azure Legacy").mkdir(parents=True)
    (drive_d / "Anime" / "Azure Legacy" / "Azure Legacy[2026][S3E03][069].[1080p].mkv").write_bytes(b"AZ" * 1000)

    # Hexed&افسون [2026]
    (drive_d / "Animation" / "Hexed&افسون [2026]").mkdir(parents=True)
    (drive_d / "Animation" / "Hexed&افسون [2026]" / "Hexed&افسون [2026] 1080p.mp4").write_bytes(b"HX" * 1000)

    # Black Clover in two separate folders with different naming
    (drive_d / "Anime" / "Black Clover 2nd Season 2026").mkdir(parents=True)
    (drive_d / "Anime" / "Black Clover 2nd Season 2026" / "Black Clover 2nd Season 2026 S02E01.mkv").write_bytes(b"BC1" * 700)
    (drive_d / "Anime" / "black.clover[شبدر سیاه]").mkdir(parents=True)
    (drive_d / "Anime" / "black.clover[شبدر سیاه]" / "black.clover[شبدر سیاه] S01E01 1080p.mkv").write_bytes(b"BC2" * 700)

    # Chitose-kun Part 2
    (drive_d / "Anime" / "Chitose-kun wa Ramune Bin no Naka Part 2 2026").mkdir(parents=True)
    (drive_d / "Anime" / "Chitose-kun wa Ramune Bin no Naka Part 2 2026" / "Chitose-kun wa Ramune Bin no Naka Part 2 2026 E01.mkv").write_bytes(b"CH" * 700)

    # One Peice typo sample
    (drive_d / "Anime" / "Misc").mkdir(parents=True)
    (drive_d / "Anime" / "Misc" / "One Peice[وان پیس=لوفی] E01 1080p.mkv").write_bytes(b"OP" * 900)

    # Manhwa ZIP archives (Ch 1, 2, 4 — Ch 3 missing!)
    manhwa_dir = drive_d / "Manhwa" / "Solo Leveling"
    manhwa_dir.mkdir(parents=True)
    for ch in (1, 2, 4):
        zpath = manhwa_dir / f"Solo Leveling Chapter {ch:02d}.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("page1.jpg", b"IMGDATA")

    # Separate UNSELECTED drive E:
    (drive_e / "Secret" / "Naruto").mkdir(parents=True)
    (drive_e / "Secret" / "Naruto" / "Naruto S01E01.mkv").write_bytes(b"NR" * 500)

    # Downloads folder with incoming test files
    downloads.mkdir(parents=True)
    (downloads / "Xian Ni - مرتد جاودانه EP02 1080p.mkv").write_bytes(b"XN2" * 500)  # move to existing
    (downloads / "Cang Yuan Tu S01E01 1080p.mkv").write_bytes(b"CYT_DUP" * 500)  # duplicate!
    (downloads / "Brand New Show - نمایش جدید [2026] E01 1080p.mkv").write_bytes(b"NEW" * 500)  # new folder

    db = Database(db_path)
    drive_mgr = DriveManager(db)
    alias_mgr = AliasManager(db)
    scanner = ArchiveScanner(db, drive_mgr, alias_mgr)
    search_engine = SmartSearchEngine(db, alias_mgr)
    ep_analyzer = EpisodeAnalyzer(db)
    organizer = ArchiveOrganizer(db, alias_mgr, search_engine)

    drv_d_obj = drive_mgr.register_custom_drive(str(drive_d), label="D:", display_name="درایو آزمایشی D:", select=True)
    drv_e_obj = drive_mgr.register_custom_drive(str(drive_e), label="E:", display_name="درایو آزمایشی E:", select=False)

    return {
        "tmp_path": tmp_path,
        "db": db,
        "drive_mgr": drive_mgr,
        "alias_mgr": alias_mgr,
        "scanner": scanner,
        "search": search_engine,
        "episodes": ep_analyzer,
        "organizer": organizer,
        "drive_d": drive_d,
        "drive_e": drive_e,
        "drive_d_id": drv_d_obj["id"],
        "drive_e_id": drv_e_obj["id"],
        "downloads": downloads,
    }
