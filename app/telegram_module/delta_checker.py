"""Delta checker comparing external Telegram/site releases against local SQLite archive.

Example: if local archive has manhwa chapters 1..40 and a Telegram source lists
chapters 1..45, this returns ONLY chapters 41..45 as new downloads.
Prefers 1080p, falling back to 720p when 1080p is unavailable.
"""

from __future__ import annotations

from typing import Iterable

from .models import DeltaReport, SourceReleaseItem


def select_best_quality_releases(
    items: Iterable[SourceReleaseItem],
    preferred_quality: str = "1080p",
    fallback_quality: str = "720p",
) -> list[SourceReleaseItem]:
    """Deduplicate releases for the same episode/chapter choosing preferred quality."""
    grouped: dict[tuple, list[SourceReleaseItem]] = {}
    for item in items:
        key = (item.title.lower().strip(), item.season, item.episode, item.chapter)
        grouped.setdefault(key, []).append(item)

    def quality_rank(q: str) -> int:
        ql = q.lower().strip()
        if ql == preferred_quality.lower():
            return 0
        if ql == fallback_quality.lower():
            return 1
        if ql == "2160p":
            return 2
        if ql == "480p":
            return 3
        return 4

    picked: list[SourceReleaseItem] = []
    for candidates in grouped.values():
        candidates.sort(key=lambda c: (quality_rank(c.quality), -c.file_size_bytes))
        picked.append(candidates[0])
    return picked


def compute_chapter_delta(
    title: str,
    archived_highest_chapter: float,
    source_releases: list[SourceReleaseItem],
    preferred_quality: str = "1080p",
    fallback_quality: str = "720p",
) -> DeltaReport:
    """Return ONLY chapters strictly newer than archived_highest_chapter."""
    report = DeltaReport(
        title=title,
        existing_highest_chapter=archived_highest_chapter,
        preferred_quality=preferred_quality,
        fallback_quality=fallback_quality,
    )
    filtered = select_best_quality_releases(source_releases, preferred_quality, fallback_quality)
    for item in sorted(filtered, key=lambda x: (x.chapter or 0.0, x.episode or 0)):
        if item.chapter is not None:
            if item.chapter > archived_highest_chapter:
                report.new_items.append(item)
            else:
                report.skipped_duplicates.append(item)
    return report


def compute_episode_delta(
    title: str,
    archived_episodes: set[int],
    source_releases: list[SourceReleaseItem],
    preferred_quality: str = "1080p",
    fallback_quality: str = "720p",
) -> DeltaReport:
    """Return ONLY missing/new episodes not present in archived_episodes."""
    report = DeltaReport(
        title=title,
        existing_episodes=sorted(archived_episodes),
        preferred_quality=preferred_quality,
        fallback_quality=fallback_quality,
    )
    filtered = select_best_quality_releases(source_releases, preferred_quality, fallback_quality)
    for item in sorted(filtered, key=lambda x: (x.season or 1, x.episode or 0)):
        if item.episode is not None:
            if item.episode not in archived_episodes:
                report.new_items.append(item)
            else:
                report.skipped_duplicates.append(item)
    return report
