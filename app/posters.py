"""Online metadata & poster fetcher (AniList, Kitsu, Open Library, TMDB) + manual upload.

Safety guarantees:
- NEVER picks a random poster automatically; always returns scored candidates for confirmation.
- Offline-safe: network errors never crash the app.
- Supports both English and Persian queries and manual local image overrides.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import httpx
from rapidfuzz import fuzz

from .config import POSTERS_DIR
from .database import Database, utc_now_iso
from .metadata import compact_key, normalize_for_search

ANILIST_URL = "https://graphql.anilist.co"
KITSU_URL = "https://kitsu.io/api/edge/anime"
OPENLIBRARY_URL = "https://openlibrary.org/search.json"
TMDB_SEARCH_URL = "https://api.themoviedb.org/3/search/multi"
TMDB_IMG_BASE = "https://image.tmdb.org/t/p/w500"

ANILIST_QUERY = """
query ($search: String, $type: MediaType) {
  Page(page: 1, perPage: 6) {
    media(search: $search, type: $type) {
      id
      title { romaji english native }
      startDate { year }
      format
      episodes
      chapters
      description(asHtml: false)
      coverImage { extraLarge large }
      synonyms
    }
  }
}
"""


def _match_score(queries: list[str], titles: list[str]) -> float:
    best = 0.0
    for q in queries:
        qn = normalize_for_search(q)
        if not qn:
            continue
        for t in titles:
            tn = normalize_for_search(t)
            if not tn:
                continue
            if qn.replace(" ", "") == tn.replace(" ", ""):
                return 100.0
            sc = max(float(fuzz.ratio(qn, tn)), float(fuzz.token_set_ratio(qn, tn)) * 0.96)
            if sc > best:
                best = sc
    return round(best, 1)


class PosterManager:
    """Finds verified metadata & poster candidates online and saves user-approved posters locally."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def search_candidates(
        self,
        title_en: str = "",
        title_fa: str = "",
        media_type: str = "anime",
        year: int | None = None,
    ) -> dict[str, Any]:
        """Search online metadata providers and return ranked candidates for user confirmation."""
        if not self.db.get_bool_setting("online_lookup_enabled", True):
            return {
                "candidates": [],
                "offline": True,
                "message": "جست‌وجوی آنلاین در تنظیمات غیرفعال است. می‌توانید پوستر را به‌صورت دستی انتخاب کنید.",
            }

        queries = [q.strip() for q in (title_en, title_fa) if q and q.strip()]
        if not queries:
            return {"candidates": [], "offline": False, "message": "نام اثر برای جست‌وجوی پوستر وارد نشده است."}

        primary_q = title_en.strip() or title_fa.strip()
        candidates: list[dict[str, Any]] = []
        provider_errors: list[str] = []

        # Pick appropriate providers based on media type
        if media_type in {"anime", "donghua", "manga", "manhwa"}:
            al_type = "MANGA" if media_type in {"manga", "manhwa"} else "ANIME"
            try:
                candidates.extend(self._search_anilist(primary_q, al_type, queries))
            except Exception as exc:
                provider_errors.append(f"AniList: {exc}")
            if al_type == "ANIME":
                try:
                    candidates.extend(self._search_kitsu(primary_q, queries))
                except Exception as exc:
                    provider_errors.append(f"Kitsu: {exc}")
        elif media_type in {"pdf", "comics"}:
            try:
                candidates.extend(self._search_openlibrary(primary_q, queries))
            except Exception as exc:
                provider_errors.append(f"Open Library: {exc}")
        else:
            tmdb_key = self.db.get_setting("tmdb_api_key", "").strip()
            if tmdb_key:
                try:
                    candidates.extend(self._search_tmdb(primary_q, tmdb_key, queries))
                except Exception as exc:
                    provider_errors.append(f"TMDB: {exc}")
            try:
                candidates.extend(self._search_anilist(primary_q, "ANIME", queries))
            except Exception as exc:
                provider_errors.append(f"AniList: {exc}")

        # Adjust slightly if year matches
        if year is not None:
            for c in candidates:
                if c.get("year") == year:
                    c["confidence"] = min(100.0, round(c["confidence"] + 4.0, 1))

        candidates.sort(key=lambda c: -float(c.get("confidence", 0.0)))
        if candidates:
            msg = f"{len(candidates)} گزینه پوستر پیدا شد. لطفاً نتیجه درست را انتخاب و تأیید کنید."
        elif provider_errors:
            msg = "امکان ارتباط با سرویس آنلاین پوستر وجود نداشت (آفلاین یا محدودیت شبکه). می‌توانید پوستر دستی بارگذاری کنید."
        else:
            msg = "پوستر مطمئنی پیدا نشد؛ از انتخاب تصادفی خودداری شد. می‌توانید نام دیگری جست‌وجو یا پوستر دستی آپلود کنید."

        return {
            "queries": queries,
            "candidates": candidates[:12],
            "provider_errors": provider_errors,
            "message": msg,
        }

    def _search_anilist(self, query: str, al_type: str, all_queries: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(ANILIST_URL, json={"query": ANILIST_QUERY, "variables": {"search": query, "type": al_type}})
            resp.raise_for_status()
            data = resp.json()
        media_list = (data.get("data") or {}).get("Page", {}).get("media", []) or []
        for m in media_list:
            t = m.get("title") or {}
            titles = [x for x in [t.get("english"), t.get("romaji"), t.get("native"), *(m.get("synonyms") or [])] if x]
            cover = (m.get("coverImage") or {}).get("extraLarge") or (m.get("coverImage") or {}).get("large") or ""
            if not cover:
                continue
            out.append(
                {
                    "provider": "AniList",
                    "external_id": f"anilist:{m.get('id')}",
                    "title": t.get("english") or t.get("romaji") or "",
                    "title_romaji": t.get("romaji") or "",
                    "title_native": t.get("native") or "",
                    "year": (m.get("startDate") or {}).get("year"),
                    "format": m.get("format") or "",
                    "episodes": m.get("episodes") or m.get("chapters"),
                    "poster_url": cover,
                    "overview": (m.get("description") or "")[:300],
                    "confidence": _match_score(all_queries, titles),
                }
            )
        return out

    def _search_kitsu(self, query: str, all_queries: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(KITSU_URL, params={"filter[text]": query, "page[limit]": 5})
            resp.raise_for_status()
            data = resp.json()
        for item in data.get("data", []) or []:
            attrs = item.get("attributes") or {}
            t_dict = attrs.get("titles") or {}
            titles = [x for x in [t_dict.get("en"), t_dict.get("en_jp"), attrs.get("canonicalTitle"), t_dict.get("ja_jp")] if x]
            poster = (attrs.get("posterImage") or {}).get("large") or (attrs.get("posterImage") or {}).get("medium") or ""
            if not poster:
                continue
            start_date = str(attrs.get("startDate") or "")
            yr = int(start_date[:4]) if len(start_date) >= 4 and start_date[:4].isdigit() else None
            out.append(
                {
                    "provider": "Kitsu",
                    "external_id": f"kitsu:{item.get('id')}",
                    "title": t_dict.get("en") or attrs.get("canonicalTitle") or "",
                    "title_romaji": t_dict.get("en_jp") or "",
                    "title_native": t_dict.get("ja_jp") or "",
                    "year": yr,
                    "format": attrs.get("showType") or "",
                    "episodes": attrs.get("episodeCount"),
                    "poster_url": poster,
                    "overview": str(attrs.get("synopsis") or "")[:300],
                    "confidence": _match_score(all_queries, titles),
                }
            )
        return out

    def _search_openlibrary(self, query: str, all_queries: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(OPENLIBRARY_URL, params={"q": query, "limit": 5})
            resp.raise_for_status()
            data = resp.json()
        for doc in data.get("docs", []) or []:
            cover_id = doc.get("cover_i")
            if not cover_id:
                continue
            title = str(doc.get("title") or "")
            out.append(
                {
                    "provider": "Open Library",
                    "external_id": f"openlib:{doc.get('key')}",
                    "title": title,
                    "title_romaji": "",
                    "title_native": "",
                    "year": doc.get("first_publish_year"),
                    "format": "Book",
                    "episodes": None,
                    "poster_url": f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg",
                    "overview": ", ".join(doc.get("author_name") or [])[:200],
                    "confidence": _match_score(all_queries, [title]),
                }
            )
        return out

    def _search_tmdb(self, query: str, api_key: str, all_queries: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(TMDB_SEARCH_URL, params={"api_key": api_key, "query": query, "language": "en-US"})
            resp.raise_for_status()
            data = resp.json()
        for item in (data.get("results") or [])[:6]:
            pp = item.get("poster_path")
            if not pp:
                continue
            title = item.get("title") or item.get("name") or ""
            orig = item.get("original_title") or item.get("original_name") or ""
            dt = str(item.get("release_date") or item.get("first_air_date") or "")
            yr = int(dt[:4]) if len(dt) >= 4 and dt[:4].isdigit() else None
            out.append(
                {
                    "provider": "TMDB",
                    "external_id": f"tmdb:{item.get('media_type')}:{item.get('id')}",
                    "title": title,
                    "title_romaji": orig,
                    "title_native": "",
                    "year": yr,
                    "format": item.get("media_type") or "",
                    "episodes": None,
                    "poster_url": f"{TMDB_IMG_BASE}{pp}",
                    "overview": str(item.get("overview") or "")[:300],
                    "confidence": _match_score(all_queries, [title, orig]),
                }
            )
        return out

    def download_and_attach_poster(
        self,
        media_item_id: int,
        poster_url: str,
        provider: str = "online",
        external_id: str = "",
        overview: str = "",
        save_to_media_folder: bool = True,
    ) -> dict[str, Any]:
        """Download user-approved poster image into local cache and optionally media folder."""
        with self.db.connect() as conn:
            item = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_item_id,)).fetchone()
            if not item:
                raise ValueError("اثر مورد نظر یافت نشد.")

        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            resp = client.get(poster_url)
            resp.raise_for_status()
            img_bytes = resp.content
        if len(img_bytes) < 512:
            raise ValueError("فایل پوستر دریافت‌شده معتبر نیست.")

        cache_name = f"{media_item_id}_{compact_key(item['canonical_key'])[:24]}.jpg"
        cache_path = POSTERS_DIR / cache_name
        cache_path.write_bytes(img_bytes)

        saved_paths = [str(cache_path)]
        primary_folder = str(item["primary_folder_path"] or "")
        poster_filename = self.db.get_setting("poster_filename", "poster.jpg").strip() or "poster.jpg"
        save_secondary = self.db.get_bool_setting("save_secondary_poster", False)

        if save_to_media_folder and primary_folder and os.path.isdir(primary_folder):
            folder_poster = Path(primary_folder) / poster_filename
            folder_poster.write_bytes(img_bytes)
            saved_paths.append(str(folder_poster))
            if save_secondary:
                sec_name = self.db.get_setting("secondary_poster_filename", "folder.jpg").strip() or "folder.jpg"
                sec_path = Path(primary_folder) / sec_name
                sec_path.write_bytes(img_bytes)
                saved_paths.append(str(sec_path))

        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE media_items
                SET poster_path = ?, poster_source = ?, external_id = ?,
                    overview = CASE WHEN ? != '' THEN ? ELSE overview END,
                    user_verified = 1, updated_at = ?
                WHERE id = ?
                """,
                (str(cache_path), provider, external_id, overview, overview, utc_now_iso(), media_item_id),
            )
        self.db.log_activity(f"پوستر تأییدشده ذخیره شد برای «{item['title_en'] or item['title_fa']}» ({provider}).", level="action", category="posters")
        return {"media_item_id": media_item_id, "poster_path": str(cache_path), "saved_paths": saved_paths}

    def save_manual_poster(self, media_item_id: int, raw_bytes: bytes, filename: str = "poster.jpg", save_to_media_folder: bool = True) -> dict[str, Any]:
        """Save manually uploaded poster image for a media item."""
        if not raw_bytes:
            raise ValueError("فایل تصویر خالی است.")
        with self.db.connect() as conn:
            item = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_item_id,)).fetchone()
            if not item:
                raise ValueError("اثر مورد نظر یافت نشد.")

        ext = os.path.splitext(filename)[1].lower()
        if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
            ext = ".jpg"
        cache_path = POSTERS_DIR / f"{media_item_id}_manual{ext}"
        cache_path.write_bytes(raw_bytes)
        saved_paths = [str(cache_path)]

        primary_folder = str(item["primary_folder_path"] or "")
        poster_filename = self.db.get_setting("poster_filename", "poster.jpg").strip() or "poster.jpg"
        if save_to_media_folder and primary_folder and os.path.isdir(primary_folder):
            dst = Path(primary_folder) / poster_filename
            shutil.copy2(cache_path, dst)
            saved_paths.append(str(dst))

        with self.db.connect() as conn:
            conn.execute(
                "UPDATE media_items SET poster_path = ?, poster_source = 'manual', user_verified = 1, updated_at = ? WHERE id = ?",
                (str(cache_path), utc_now_iso(), media_item_id),
            )
        self.db.log_activity(f"پوستر دستی ثبت شد برای «{item['title_en'] or item['title_fa']}».", level="action", category="posters")
        return {"media_item_id": media_item_id, "poster_path": str(cache_path), "saved_paths": saved_paths}
