"""Season, Episode, Chapter, Manhwa ZIP/RAR completeness and duplicate analyzer."""

from __future__ import annotations

from typing import Any

from .database import Database


def _compress_ranges(nums: list[int]) -> list[str]:
    """Compress [1,2,3,5,7,8] -> ['1-3', '5', '7-8']."""
    if not nums:
        return []
    ordered = sorted(set(nums))
    ranges: list[str] = []
    start = prev = ordered[0]
    for n in ordered[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = n
    ranges.append(f"{start}" if start == prev else f"{start}-{prev}")
    return ranges


class EpisodeAnalyzer:
    """Analyzes actual episode/chapter numbers (not just file counts) for gaps and duplicates."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def analyze_media_item(self, media_item_id: int) -> dict[str, Any]:
        with self.db.connect() as conn:
            item = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_item_id,)).fetchone()
            if not item:
                raise ValueError("اثر مورد نظر یافت نشد.")
            files = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT f.*, d.label AS drive_label
                    FROM files f
                    JOIN drives d ON d.id = f.drive_id
                    WHERE f.media_item_id = ? AND f.is_missing = 0
                    ORDER BY COALESCE(f.parsed_season, 1), COALESCE(f.parsed_episode, 0), COALESCE(f.parsed_chapter, 0), f.filename
                    """,
                    (media_item_id,),
                ).fetchall()
            ]

        seasons: dict[int, dict[int, list[dict[str, Any]]]] = {}
        chapters: dict[float, list[dict[str, Any]]] = {}
        qualities: set[str] = set()
        folders: set[str] = set()
        exact_hash_dups: dict[str, list[dict[str, Any]]] = {}

        for f in files:
            folders.add(str(f["folder_path"]))
            if f["parsed_quality"]:
                qualities.add(str(f["parsed_quality"]))
            if f["is_duplicate"] and f["duplicate_group"]:
                exact_hash_dups.setdefault(str(f["duplicate_group"]), []).append(f)

            if f["parsed_episode"] is not None:
                s = int(f["parsed_season"] or 1)
                e = int(f["parsed_episode"])
                seasons.setdefault(s, {}).setdefault(e, []).append(f)
            elif f["parsed_chapter"] is not None:
                ch = float(f["parsed_chapter"])
                chapters.setdefault(ch, []).append(f)

        season_reports = []
        total_missing_eps = 0
        total_dup_eps = 0
        for s_num in sorted(seasons.keys()):
            ep_map = seasons[s_num]
            present = sorted(ep_map.keys())
            max_ep = max(present) if present else 0
            expected = list(range(1, max_ep + 1)) if max_ep else []
            missing = [e for e in expected if e not in ep_map]
            duplicates = []
            quality_variants = []
            for e_num in present:
                efiles = ep_map[e_num]
                if len(efiles) > 1:
                    q_set = sorted({str(x["parsed_quality"] or "نامشخص") for x in efiles})
                    dup_entry = {
                        "episode": e_num,
                        "count": len(efiles),
                        "qualities": q_set,
                        "files": [
                            {
                                "id": x["id"],
                                "filename": x["filename"],
                                "path": x["path"],
                                "quality": x["parsed_quality"],
                                "size_bytes": x["size_bytes"],
                                "drive_label": x["drive_label"],
                            }
                            for x in efiles
                        ],
                    }
                    duplicates.append(dup_entry)
                    if len(q_set) > 1:
                        quality_variants.append(dup_entry)

            total_missing_eps += len(missing)
            total_dup_eps += len(duplicates)
            season_reports.append(
                {
                    "season": s_num,
                    "present_count": len(present),
                    "highest_episode": max_ep,
                    "present_episodes": present,
                    "present_ranges": _compress_ranges(present),
                    "missing_episodes": missing,
                    "missing_ranges": _compress_ranges(missing),
                    "duplicate_episodes": duplicates,
                    "quality_variants": quality_variants,
                    "is_complete_so_far": len(missing) == 0,
                }
            )

        chapter_report = None
        if chapters:
            ch_sorted = sorted(chapters.keys())
            int_chs = sorted({int(c) for c in ch_sorted if c == int(c)})
            max_ch = max(int_chs) if int_chs else 0
            missing_ch = [c for c in range(1, max_ch + 1) if c not in set(int_chs)] if max_ch else []
            dup_ch = [
                {
                    "chapter": ch,
                    "count": len(cfiles),
                    "files": [
                        {"id": x["id"], "filename": x["filename"], "path": x["path"], "size_bytes": x["size_bytes"]}
                        for x in cfiles
                    ],
                }
                for ch, cfiles in sorted(chapters.items())
                if len(cfiles) > 1
            ]
            chapter_report = {
                "present_count": len(ch_sorted),
                "highest_chapter": max(ch_sorted),
                "present_chapters": ch_sorted,
                "present_ranges": _compress_ranges(int_chs),
                "missing_chapters": missing_ch,
                "missing_ranges": _compress_ranges(missing_ch),
                "duplicate_chapters": dup_ch,
                "archive_files_count": sum(1 for f in files if f["is_archive"]),
            }

        return {
            "media_item": {
                "id": item["id"],
                "title_en": item["title_en"],
                "title_fa": item["title_fa"],
                "year": item["year"],
                "media_type": item["media_type"],
                "completeness_status": item["completeness_status"],
            },
            "total_files": len(files),
            "folders": sorted(folders),
            "is_split_across_folders": len(folders) > 1,
            "qualities": sorted(qualities),
            "seasons": season_reports,
            "chapters": chapter_report,
            "total_missing_episodes": total_missing_eps,
            "total_duplicate_episodes": total_dup_eps,
            "duplicate_groups": [
                {
                    "group": g,
                    "count": len(gfiles),
                    "files": [
                        {"filename": x["filename"], "path": x["path"], "drive_label": x["drive_label"], "size_bytes": x["size_bytes"]}
                        for x in gfiles
                    ],
                }
                for g, gfiles in exact_hash_dups.items()
            ],
        }

    def get_completeness_overview(self, only_issues: bool = False) -> list[dict[str, Any]]:
        """Return completeness/missing/duplicate report across all scanned media items."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT id FROM media_items
                WHERE file_count > 0
                ORDER BY
                    CASE completeness_status WHEN 'incomplete' THEN 0 ELSE 1 END,
                    has_duplicates DESC,
                    title_en ASC, title_fa ASC
                """
            ).fetchall()

        reports = []
        for r in rows:
            rep = self.analyze_media_item(int(r["id"]))
            has_missing_ch = bool(rep["chapters"] and rep["chapters"]["missing_chapters"])
            has_dup_ch = bool(rep["chapters"] and rep["chapters"]["duplicate_chapters"])
            has_issue = (
                rep["total_missing_episodes"] > 0
                or rep["total_duplicate_episodes"] > 0
                or has_missing_ch
                or has_dup_ch
                or rep["is_split_across_folders"]
            )
            if only_issues and not has_issue:
                continue
            reports.append(rep)
        return reports

    def get_highest_chapter_for_title(self, title_hint: str) -> float:
        """Helper used by Telegram Delta Checker to determine highest archived chapter."""
        from .metadata import compact_key

        target = compact_key(title_hint)
        if not target:
            return 0.0
        with self.db.connect() as conn:
            items = conn.execute("SELECT id, canonical_key, title_en, title_fa FROM media_items").fetchall()
            matched_ids = [
                int(i["id"])
                for i in items
                if target in {compact_key(str(i["canonical_key"])), compact_key(str(i["title_en"] or "")), compact_key(str(i["title_fa"] or ""))}
            ]
            if not matched_ids:
                return 0.0
            placeholders = ",".join("?" for _ in matched_ids)
            row = conn.execute(
                f"SELECT MAX(parsed_chapter) AS max_ch FROM files WHERE media_item_id IN ({placeholders}) AND is_missing = 0",
                matched_ids,
            ).fetchone()
            return float(row["max_ch"] or 0.0) if row else 0.0
