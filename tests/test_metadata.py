"""Tests verifying all 8 real-world user naming examples and edge cases."""

from app.metadata import parse_media_name


def test_user_sample_1_cang_yuan_tu():
    p = parse_media_name("Cang Yuan Tu - شکارچی شیطان", is_file=False)
    assert p.title_en == "Cang Yuan Tu"
    assert p.title_fa == "شکارچی شیطان"


def test_user_sample_2_xian_ni():
    p = parse_media_name("Xian Ni - مرتد جاودانه", is_file=False)
    assert p.title_en == "Xian Ni"
    assert p.title_fa == "مرتد جاودانه"


def test_user_sample_3_azure_legacy():
    p = parse_media_name("Azure Legacy[2026][S3E03][069].[1080p]", is_file=False)
    assert p.title_en == "Azure Legacy"
    assert p.year == 2026
    assert p.season == 3
    assert p.episode == 3
    assert p.abs_episode == 69
    assert p.quality == "1080p"


def test_user_sample_4_hexed():
    p = parse_media_name("Hexed&افسون [2026]", is_file=False)
    assert p.title_en == "Hexed"
    assert p.title_fa == "افسون"
    assert p.year == 2026


def test_user_sample_5_black_clover_2nd_season():
    p = parse_media_name("Black Clover 2nd Season 2026", is_file=False)
    assert p.title_en == "Black Clover"
    assert p.season == 2
    assert p.year == 2026


def test_user_sample_6_chitose_part_2():
    p = parse_media_name("Chitose-kun wa Ramune Bin no Naka Part 2 2026", is_file=False)
    assert "Chitose-kun wa Ramune Bin no Naka" in p.title_en
    assert p.part == 2
    assert p.year == 2026


def test_user_sample_7_black_clover_dots():
    p = parse_media_name("black.clover[شبدر سیاه]", is_file=False)
    assert p.title_en.lower() == "black clover"
    assert p.title_fa == "شبدر سیاه"


def test_user_sample_8_one_piece_typo_and_alias():
    p = parse_media_name("One Peice[وان پیس=لوفی]", is_file=False)
    assert p.title_en == "One Peice"
    assert p.title_fa == "وان پیس"
    assert "لوفی" in p.extra_aliases


def test_persian_digits_and_chapter_zip():
    p = parse_media_name("Solo Leveling چپتر ۴۱.zip", is_file=True)
    assert p.title_en == "Solo Leveling"
    assert p.chapter == 41.0
    assert p.extension == ".zip"
