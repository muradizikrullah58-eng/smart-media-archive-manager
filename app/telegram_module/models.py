"""Data models for the future Phase 6 Telegram & Website download manager."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SourceReleaseItem:
    """Represents a single release/file advertised by a Telegram channel or website."""

    title: str
    season: int | None = None
    episode: int | None = None
    chapter: float | None = None
    quality: str = ""
    source_id: str = ""
    message_id: str = ""
    file_size_bytes: int = 0


@dataclass
class DeltaReport:
    """Result of comparing available source releases against the scanned local archive."""

    title: str
    existing_highest_chapter: float = 0.0
    existing_episodes: list[int] = field(default_factory=list)
    new_items: list[SourceReleaseItem] = field(default_factory=list)
    skipped_duplicates: list[SourceReleaseItem] = field(default_factory=list)
    preferred_quality: str = "1080p"
    fallback_quality: str = "720p"
