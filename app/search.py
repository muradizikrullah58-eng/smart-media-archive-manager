"""Smart multi-name fuzzy search engine powered by RapidFuzz and AliasManager."""

from __future__ import annotations

import json
from typing import Any

from rapidfuzz import fuzz

from .aliases import AliasManager
from .database import Database
from .metadata import compact_key, normalize_for_search


def _score_candidate(term: str, candidate: str) -> float:
    """Compute a disciplined similarity score (0..100) avoiding false merges."""
    if not term or not candidate:
        return 0.0
    t_norm = normalize_for_search(term)
    c_norm = normalize_for_search(candidate)
    if not t_norm or not c_norm:
        return 0.0
    t_comp = t_norm.replace(" ", "")
    c_comp = c_norm.replace(" ", "")

    if t_comp == c_comp:
        return 100.0
    if t_norm == c_norm:
        return 99.0

    # Strong compact substring match (e.g. "BlackClover" in "Black Clover 2nd Season")
    if len(t_comp) >= 4 and (t_comp in c_comp):
        ratio = len(t_comp) / max(len(c_comp), 1)
        return max(84.0, min(96.0, 80.0 + ratio * 18.0))

    token_set = float(fuzz.token_set_ratio(t_norm, c_norm))
    ratio_std = float(fuzz.ratio(t_norm, c_norm))
    compact_ratio = float(fuzz.ratio(t_comp, c_comp))

    # Partial ratio only trusted when query is reasonably long to prevent noisy hits
    partial = float(fuzz.partial_ratio(t_norm, c_norm)) if len(t_comp) >= 5 else 0.0

    best = max(ratio_std, compact_ratio, token_set * 0.96, partial * 0.90)
    return round(best, 1)


class SmartSearchEngine:
    """Searches scanned archives across Persian, English, Latin, aliases, and fuzzy typos."""

    def __init__(self, db: Database, alias_mgr: AliasManager) -> None:
        self.db = db
        self.alias_mgr = alias_mgr

    def search(
        self,
        query: str,
        media_type: str = "",
        drive_id: int | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        raw_q = query.strip()
        threshold = float(self.db.get_setting("fuzzy_threshold", "62") or 62)

        with self.db.connect() as conn:
            drives = [dict(r) for r in conn.execute("SELECT * FROM drives ORDER BY label").fetchall()]
            scanned_drives = [d for d in drives if d["last_scan_at"] is not None]
            unscanned_drives = [d for d in drives if d["last_scan_at"] is None]

        if not raw_q:
            return {
                "query": raw_q,
                "expanded_terms": [],
                "results": [],
                "total_results": 0,
                "scanned_drives_count": len(scanned_drives),
                "unscanned_drives": [
                    {"id": d["id"], "label": d["label"], "path": d["path"], "display_name": d["display_name"]}
                    for d in unscanned_drives
                ],
                "message": "لطفاً نام فارسی، انگلیسی یا لاتین اثر را وارد کنید.",
            }

        expanded_terms = self.alias_mgr.expand_query_terms(raw_q)

        with self.db.connect() as conn:
            # Build alias lookup by media_item_id and group_key
            alias_rows = conn.execute(
                "SELECT media_item_id, group_key, alias_text FROM aliases"
            ).fetchall()
            aliases_by_item: dict[int, list[str]] = {}
            aliases_by_group: dict[str, list[str]] = {}
            for ar in alias_rows:
                txt = str(ar["alias_text"])
                if ar["media_item_id"] is not None:
                    aliases_by_item.setdefault(int(ar["media_item_id"]), []).append(txt)
                aliases_by_group.setdefault(str(ar["group_key"]), []).append(txt)

            # Query active media items
            sql = "SELECT * FROM media_items WHERE 1=1"
            params: list[Any] = []
            if media_type:
                sql += " AND media_type = ?"
                params.append(media_type)
            items = conn.execute(sql, params).fetchall()

            # Load active files (grouped by media_item_id) so we can show every folder/drive hit accurately
            f_sql = """
                SELECT f.*, d.label AS drive_label, d.path AS drive_path
                FROM files f
                JOIN drives d ON d.id = f.drive_id
                WHERE f.is_missing = 0
            """
            f_params: list[Any] = []
            if drive_id is not None:
                f_sql += " AND f.drive_id = ?"
                f_params.append(drive_id)
            file_rows = conn.execute(f_sql, f_params).fetchall()

        files_by_item: dict[int, list[dict[str, Any]]] = {}
        for fr in file_rows:
            if fr["media_item_id"] is not None:
                files_by_item.setdefault(int(fr["media_item_id"]), []).append(dict(fr))

        ranked: list[dict[str, Any]] = []
        for item in items:
            mid = int(item["id"])
            item_files = files_by_item.get(mid, [])
            if not item_files:
                continue

            ckey = str(item["canonical_key"])
            candidates: list[str] = []
            if item["title_en"]:
                candidates.append(str(item["title_en"]))
            if item["title_fa"]:
                candidates.append(str(item["title_fa"]))
            if item["title_latin"]:
                candidates.append(str(item["title_latin"]))
            candidates.extend(aliases_by_item.get(mid, []))
            candidates.extend(aliases_by_group.get(ckey, []))
            # Also check actual filenames inside unrelated folders!
            for f in item_files[:12]:
                candidates.append(str(f["filename"]))
                if f["parsed_title_en"]:
                    candidates.append(str(f["parsed_title_en"]))
                if f["parsed_title_fa"]:
                    candidates.append(str(f["parsed_title_fa"]))

            # Deduplicate candidates while keeping readability
            seen_c: set[str] = set()
            unique_candidates: list[str] = []
            for c in candidates:
                ck = compact_key(c)
                if ck and ck not in seen_c:
                    seen_c.add(ck)
                    unique_candidates.append(c)

            best_score = 0.0
            matched_via = ""
            matched_term = ""
            for term in expanded_terms:
                for cand in unique_candidates:
                    sc = _score_candidate(term, cand)
                    if sc > best_score:
                        best_score = sc
                        matched_via = cand
                        matched_term = term
                    if best_score >= 100.0:
                        break
                if best_score >= 100.0:
                    break

            if best_score < threshold:
                continue

            # Group files by (drive_id, folder_path) so multi-drive/multi-folder hits are ALL shown
            locations_map: dict[tuple[int, str], dict[str, Any]] = {}
            for f in item_files:
                key = (int(f["drive_id"]), str(f["folder_path"]))
                loc = locations_map.setdefault(
                    key,
                    {
                        "drive_id": int(f["drive_id"]),
                        "drive_label": str(f["drive_label"]),
                        "folder_path": str(f["folder_path"]),
                        "file_count": 0,
                        "episodes": set(),
                        "chapters": set(),
                        "seasons": set(),
                        "qualities": set(),
                        "sample_files": [],
                    },
                )
                loc["file_count"] += 1
                if f["parsed_episode"] is not None:
                    loc["episodes"].add(int(f["parsed_episode"]))
                if f["parsed_chapter"] is not None:
                    loc["chapters"].add(float(f["parsed_chapter"]))
                if f["parsed_season"] is not None:
                    loc["seasons"].add(int(f["parsed_season"]))
                if f["parsed_quality"]:
                    loc["qualities"].add(str(f["parsed_quality"]))
                if len(loc["sample_files"]) < 5:
                    loc["sample_files"].append(str(f["filename"]))

            locations = []
            for loc in locations_map.values():
                locations.append(
                    {
                        "drive_id": loc["drive_id"],
                        "drive_label": loc["drive_label"],
                        "folder_path": loc["folder_path"],
                        "file_count": loc["file_count"],
                        "episode_count": len(loc["episodes"]) if loc["episodes"] else len(loc["chapters"]),
                        "seasons": sorted(loc["seasons"]),
                        "qualities": sorted(loc["qualities"]),
                        "sample_files": loc["sample_files"],
                    }
                )

            all_qualities = sorted({str(f["parsed_quality"]) for f in item_files if f["parsed_quality"]})
            all_seasons = sorted({int(f["parsed_season"]) for f in item_files if f["parsed_season"] is not None})
            all_eps = {
                (int(f["parsed_season"] or 1), int(f["parsed_episode"]))
                for f in item_files
                if f["parsed_episode"] is not None
            }
            all_chs = {float(f["parsed_chapter"]) for f in item_files if f["parsed_chapter"] is not None}

            ranked.append(
                {
                    "id": mid,
                    "canonical_key": ckey,
                    "title_en": str(item["title_en"] or ""),
                    "title_fa": str(item["title_fa"] or ""),
                    "year": item["year"],
                    "media_type": str(item["media_type"]),
                    "poster_path": str(item["poster_path"] or ""),
                    "file_count": len(item_files),
                    "episode_count": len(all_eps) if all_eps else len(all_chs),
                    "seasons": all_seasons,
                    "qualities": all_qualities,
                    "has_duplicates": bool(item["has_duplicates"]),
                    "completeness_status": str(item["completeness_status"]),
                    "folder_count": len(locations),
                    "locations": locations,
                    "score": best_score,
                    "matched_term": matched_term,
                    "matched_via": matched_via,
                    "aliases": sorted(set(aliases_by_item.get(mid, []) + aliases_by_group.get(ckey, []))),
                }
            )

        ranked.sort(key=lambda x: (-x["score"], -x["file_count"], x["title_en"] or x["title_fa"]))
        ranked = ranked[:limit]

        if ranked:
            msg = f"{len(ranked)} اثر مرتبط با «{raw_q}» پیدا شد."
        elif not scanned_drives:
            msg = "هنوز هیچ درایوی اسکن نشده است. لطفاً از بخش مدیریت درایوها یک درایو را انتخاب و اسکن کنید."
        else:
            msg = "این اثر در درایوهای اسکن‌شده پیدا نشد."
            if unscanned_drives:
                labels = "، ".join(str(d["label"]) for d in unscanned_drives)
                msg += f" (توجه: درایوهای {labels} هنوز اسکن نشده‌اند.)"

        return {
            "query": raw_q,
            "expanded_terms": expanded_terms,
            "results": ranked,
            "total_results": len(ranked),
            "scanned_drives_count": len(scanned_drives),
            "unscanned_drives": [
                {"id": d["id"], "label": d["label"], "path": d["path"], "display_name": d["display_name"]}
                for d in unscanned_drives
            ],
            "message": msg,
        }
