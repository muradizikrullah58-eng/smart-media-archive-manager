"""Tests for isolated Phase 6 Telegram delta checker and offline-safe poster manager."""

from app.posters import PosterManager
from app.telegram_module.delta_checker import compute_chapter_delta, compute_episode_delta
from app.telegram_module.models import SourceReleaseItem


def test_telegram_manhwa_chapter_delta_41_to_45():
    # Archive has chapters 1..40; Telegram source lists chapters 38..45
    releases = [SourceReleaseItem(title="Solo Leveling", chapter=float(c)) for c in range(38, 46)]
    delta = compute_chapter_delta("Solo Leveling", archived_highest_chapter=40.0, source_releases=releases)
    assert [int(x.chapter) for x in delta.new_items] == [41, 42, 43, 44, 45]
    assert [int(x.chapter) for x in delta.skipped_duplicates] == [38, 39, 40]


def test_telegram_episode_delta_prefers_1080p_then_720p():
    releases = [
        SourceReleaseItem(title="Black Clover", season=2, episode=1, quality="1080p"),
        SourceReleaseItem(title="Black Clover", season=2, episode=2, quality="720p"),
        SourceReleaseItem(title="Black Clover", season=2, episode=2, quality="1080p"),
        SourceReleaseItem(title="Black Clover", season=2, episode=3, quality="720p"),
    ]
    delta = compute_episode_delta("Black Clover", archived_episodes={1}, source_releases=releases)
    assert len(delta.new_items) == 2
    assert delta.new_items[0].episode == 2 and delta.new_items[0].quality == "1080p"
    assert delta.new_items[1].episode == 3 and delta.new_items[1].quality == "720p"


def test_poster_manager_offline_mode(temp_env):
    temp_env["db"].set_setting("online_lookup_enabled", "false")
    pm = PosterManager(temp_env["db"])
    res = pm.search_candidates(title_en="Black Clover", title_fa="شبدر سیاه", media_type="anime")
    assert res["offline"] is True
    assert res["candidates"] == []
