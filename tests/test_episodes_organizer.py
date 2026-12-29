"""Tests for episode gaps, duplicates, manhwa ZIP chapters, and preview-first safe organizer."""

import pytest


def test_episode_gap_and_duplicate_detection(temp_env):
    temp_env["scanner"].scan_drive_sync(temp_env["drive_d_id"], "full")
    overview = temp_env["episodes"].get_completeness_overview(only_issues=True)

    # Cang Yuan Tu has E01, E02, E04 (missing E03!) and E04 duplicated in 1080p & 720p
    cyt = next(r for r in overview if "Cang Yuan Tu" in (r["media_item"]["title_en"] or ""))
    s1 = cyt["seasons"][0]
    assert 3 in s1["missing_episodes"]
    assert any(d["episode"] == 4 and "1080p" in d["qualities"] and "720p" in d["qualities"] for d in s1["duplicate_episodes"])

    # Solo Leveling ZIP manhwa has Ch 1, 2, 4 (missing Ch 3!)
    solo = next(r for r in overview if "Solo Leveling" in (r["media_item"]["title_en"] or ""))
    assert solo["chapters"] is not None
    assert 3 in solo["chapters"]["missing_chapters"]
    assert solo["chapters"]["archive_files_count"] == 3


def test_organizer_preview_and_safe_apply(temp_env):
    temp_env["scanner"].scan_drive_sync(temp_env["drive_d_id"], "full")
    org = temp_env["organizer"]
    downloads = temp_env["downloads"]
    target_root = temp_env["drive_d"] / "Organized_New"

    preview = org.preview_incoming_folder(str(downloads), str(target_root))
    assert preview["summary"]["total"] == 3
    by_name = {i["filename"]: i for i in preview["items"]}

    # Existing work -> move_to_existing
    assert by_name["Xian Ni - مرتد جاودانه EP02 1080p.mkv"]["action"] == "move_to_existing"
    # Existing episode -> skip_duplicate
    assert by_name["Cang Yuan Tu S01E01 1080p.mkv"]["action"] == "skip_duplicate"
    # New work -> create_new_folder with standard "English Name - نام فارسی (Year)" format
    new_item = by_name["Brand New Show - نمایش جدید [2026] E01 1080p.mkv"]
    assert new_item["action"] == "create_new_folder"
    assert "Brand New Show - نمایش جدید (2026)" in new_item["proposed_folder"]

    # Calling apply without confirmation MUST fail
    with pytest.raises(PermissionError):
        org.apply_plan([new_item], user_confirmed=False)

    # Confirming applies ONLY chosen item and leaves duplicate untouched
    res = org.apply_plan([new_item], user_confirmed=True)
    assert res["moved_count"] == 1
    assert (downloads / "Cang Yuan Tu S01E01 1080p.mkv").exists()
    assert not (downloads / "Brand New Show - نمایش جدید [2026] E01 1080p.mkv").exists()
