"""Tests for strict drive selection guard, read-only scanning, and incremental change detection."""

import pytest


def test_unselected_drive_is_blocked_from_scanning(temp_env):
    # Drive E: is NOT selected -> MUST raise PermissionError
    with pytest.raises(PermissionError):
        temp_env["scanner"].scan_drive_sync(temp_env["drive_e_id"], "full")


def test_incremental_scan_detects_new_deleted_and_renamed_files(temp_env):
    scanner = temp_env["scanner"]
    drive_d = temp_env["drive_d"]
    did = temp_env["drive_d_id"]

    # First full scan
    s1 = scanner.scan_drive_sync(did, "full")
    assert s1["status"] == "completed"
    assert s1["new_files"] >= 10
    assert s1["error_count"] == 0

    # Add a new file, rename one file, delete one file
    new_f = drive_d / "Anime" / "Azure Legacy" / "Azure Legacy[2026][S3E04][070].[1080p].mkv"
    new_f.write_bytes(b"NEW70" * 400)

    old_rename = drive_d / "Anime" / "Misc" / "One Peice[وان پیس=لوفی] E01 1080p.mkv"
    new_rename = drive_d / "Anime" / "Misc" / "One Piece[وان پیس] E01 1080p.mkv"
    old_rename.rename(new_rename)

    to_delete = drive_d / "Animation" / "Hexed&افسون [2026]" / "Hexed&افسون [2026] 1080p.mp4"
    to_delete.unlink()

    # Second scan must be incremental and detect all changes without touching disk files
    s2 = scanner.scan_drive_sync(did, "incremental")
    assert s2["scan_type"] == "incremental"
    assert s2["status"] == "completed"
    assert s2["new_files"] == 2  # brand new file + renamed destination path
    assert s2["deleted_files"] == 2  # deleted file + old renamed path
    assert s2["renamed_files"] == 1  # recognized exact content signature!


def test_scan_is_strictly_read_only(temp_env):
    drive_d = temp_env["drive_d"]
    before = sorted(str(p) for p in drive_d.rglob("*"))
    temp_env["scanner"].scan_drive_sync(temp_env["drive_d_id"], "full")
    after = sorted(str(p) for p in drive_d.rglob("*"))
    assert before == after
