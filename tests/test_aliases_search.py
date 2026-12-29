"""Tests for multi-name Persian/English/Latin/alias/typo smart search."""


def test_multi_name_search_examples(temp_env):
    temp_env["scanner"].scan_drive_sync(temp_env["drive_d_id"], "full")
    s = temp_env["search"]

    # Example 1: شکارچی شیطان <-> Cang Yuan Tu <-> The Demon Hunter
    r1 = s.search("شکارچی شیطان")
    assert r1["total_results"] >= 1
    assert any("Cang Yuan Tu" in x["title_en"] for x in r1["results"])
    assert any("CangYuanTu" in t for t in r1["expanded_terms"])

    r1_en = s.search("The Demon Hunter")
    assert any("Cang Yuan Tu" in x["title_en"] for x in r1_en["results"])

    # Example 2: مرتد جاودانه <-> Xian Ni <-> Renegade Immortal (inside unrelated folder!)
    r2 = s.search("مرتد جاودانه")
    assert r2["total_results"] >= 1
    assert any("Xian Ni" in x["title_en"] for x in r2["results"])

    r2_en = s.search("Renegade Immortal")
    assert any("Xian Ni" in x["title_en"] for x in r2_en["results"])

    # Example 3: شبدر سیاه <-> Black Clover (found across multiple folders!)
    r3 = s.search("شبدر سیاه")
    assert r3["total_results"] >= 1
    bc_hit = next(x for x in r3["results"] if "Black Clover" in x["title_en"] or "black clover" in x["title_en"].lower())
    assert bc_hit["folder_count"] >= 2

    # Example 4: وان پیس <-> One Piece <-> One Peice <-> لوفی
    r4 = s.search("وان پیس")
    assert r4["total_results"] >= 1
    assert any("one" in (x["title_en"] or "").lower() or "وان پیس" in (x["title_fa"] or "") for x in r4["results"])

    r4_luffy = s.search("لوفی")
    assert r4_luffy["total_results"] >= 1

    # Fuzzy typo search
    r_typo = s.search("Azurre Legcy")
    assert any("Azure Legacy" in x["title_en"] for x in r_typo["results"])


def test_not_found_warns_about_unscanned_drive(temp_env):
    # Only D: is scanned; E: (containing Naruto) is UNSELECTED and UNSCANNED
    temp_env["scanner"].scan_drive_sync(temp_env["drive_d_id"], "full")
    res = temp_env["search"].search("Naruto")
    assert res["total_results"] == 0
    assert "این اثر در درایوهای اسکن‌شده پیدا نشد." in res["message"]
    assert any(d["label"] == "E:" for d in res["unscanned_drives"])


def test_user_can_add_custom_alias(temp_env):
    temp_env["scanner"].scan_drive_sync(temp_env["drive_d_id"], "full")
    temp_env["alias_mgr"].add_alias_pair("Azure Legacy", "میراث لاجوردی")
    res = temp_env["search"].search("میراث لاجوردی")
    assert any("Azure Legacy" in x["title_en"] for x in res["results"])
