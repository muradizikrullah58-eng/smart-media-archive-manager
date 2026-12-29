"""Alias Management system for multi-name Persian/English/Latin media matching."""

from __future__ import annotations

from typing import Any

from .database import Database, utc_now_iso
from .metadata import compact_key, detect_language, normalize_for_search

# Built-in verified synonym groups (including examples requested by the user)
BUILTIN_ALIAS_GROUPS: list[tuple[str, list[str]]] = [
    ("cangyuantu", ["Cang Yuan Tu", "CangYuanTu", "The Demon Hunter", "شکارچی شیطان"]),
    ("xianni", ["Xian Ni", "Renegade Immortal", "مرتد جاودانه"]),
    ("blackclover", ["Black Clover", "BlackClover", "Black Clover 2nd Season", "شبدر سیاه"]),
    ("onepiece", ["One Piece", "OnePiece", "One Peice", "وان پیس", "لوفی"]),
    ("hexed", ["Hexed", "افسون"]),
]


class AliasManager:
    """Manages verified multi-language alias groups stored in SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.seed_builtin_aliases()

    def seed_builtin_aliases(self) -> None:
        now = utc_now_iso()
        with self.db.connect() as conn:
            for group_key, names in BUILTIN_ALIAS_GROUPS:
                for name in names:
                    norm = normalize_for_search(name)
                    if not norm:
                        continue
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO aliases
                            (media_item_id, group_key, alias_text, normalized_text, language, source, is_verified, created_at)
                        VALUES (NULL, ?, ?, ?, ?, 'builtin', 1, ?)
                        """,
                        (group_key, name, norm, detect_language(name), now),
                    )

    def list_groups(self, query: str = "") -> list[dict[str, Any]]:
        """Return all alias groups with their member names."""
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT a.*, m.title_en AS media_title_en, m.title_fa AS media_title_fa
                FROM aliases a
                LEFT JOIN media_items m ON m.id = a.media_item_id
                ORDER BY a.group_key ASC, a.id ASC
                """
            ).fetchall()

        groups: dict[str, dict[str, Any]] = {}
        for r in rows:
            gk = str(r["group_key"])
            if gk not in groups:
                groups[gk] = {
                    "group_key": gk,
                    "media_item_id": r["media_item_id"],
                    "media_title_en": r["media_title_en"] or "",
                    "media_title_fa": r["media_title_fa"] or "",
                    "aliases": [],
                }
            if r["media_item_id"] and not groups[gk]["media_item_id"]:
                groups[gk]["media_item_id"] = r["media_item_id"]
                groups[gk]["media_title_en"] = r["media_title_en"] or ""
                groups[gk]["media_title_fa"] = r["media_title_fa"] or ""
            groups[gk]["aliases"].append(
                {
                    "id": r["id"],
                    "text": r["alias_text"],
                    "normalized": r["normalized_text"],
                    "language": r["language"],
                    "source": r["source"],
                    "is_verified": bool(r["is_verified"]),
                    "created_at": r["created_at"],
                }
            )

        out = list(groups.values())
        if query.strip():
            qn = normalize_for_search(query)
            qc = compact_key(query)
            out = [
                g for g in out
                if any(qn in a["normalized"] or qc in a["normalized"].replace(" ", "") for a in g["aliases"])
                or qn in normalize_for_search(g["group_key"])
            ]
        return out

    def find_group_key_for_text(self, text: str) -> str | None:
        """Return existing alias group key matching text exactly (normalized/compact)."""
        norm = normalize_for_search(text)
        comp = compact_key(text)
        if not norm:
            return None
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT group_key FROM aliases WHERE normalized_text = ? LIMIT 1",
                (norm,),
            ).fetchone()
            if row:
                return str(row["group_key"])
            rows = conn.execute("SELECT group_key, normalized_text FROM aliases").fetchall()
            for r in rows:
                if str(r["normalized_text"]).replace(" ", "") == comp:
                    return str(r["group_key"])
        return None

    def get_group_aliases(self, group_key: str) -> list[str]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT alias_text FROM aliases WHERE group_key = ? ORDER BY id ASC",
                (group_key,),
            ).fetchall()
            return [str(r["alias_text"]) for r in rows]

    def expand_query_terms(self, query: str) -> list[str]:
        """Expand a query into all verified synonym names sharing its alias group."""
        terms: list[str] = [query.strip()]
        seen: set[str] = {query.strip().lower()}
        norm = normalize_for_search(query)
        comp = compact_key(query)

        with self.db.connect() as conn:
            rows = conn.execute("SELECT group_key, alias_text, normalized_text FROM aliases").fetchall()

        matched_groups: set[str] = set()
        for r in rows:
            a_norm = str(r["normalized_text"])
            a_comp = a_norm.replace(" ", "")
            # Strict match for automatic group expansion so unrelated titles never merge
            if norm == a_norm or comp == a_comp:
                matched_groups.add(str(r["group_key"]))
            elif len(comp) >= 4 and (comp in a_comp or a_comp in comp):
                # Only allow substring expansion when ratio is strong
                shorter, longer = min(len(comp), len(a_comp)), max(len(comp), len(a_comp))
                if shorter / max(longer, 1) >= 0.72:
                    matched_groups.add(str(r["group_key"]))

        for r in rows:
            if str(r["group_key"]) in matched_groups:
                txt = str(r["alias_text"]).strip()
                key = txt.lower()
                if key and key not in seen:
                    seen.add(key)
                    terms.append(txt)

        return terms

    def add_alias_pair(
        self,
        primary_name: str,
        alias_name: str,
        media_item_id: int | None = None,
        source: str = "user",
    ) -> dict[str, Any]:
        """Link primary_name = alias_name in a shared alias group."""
        p_clean = primary_name.strip()
        a_clean = alias_name.strip()
        if not p_clean or not a_clean:
            raise ValueError("هر دو نام اصلی و نام جایگزین باید وارد شوند.")

        gk = (
            self.find_group_key_for_text(p_clean)
            or self.find_group_key_for_text(a_clean)
            or compact_key(p_clean)
            or compact_key(a_clean)
        )
        now = utc_now_iso()
        with self.db.connect() as conn:
            for txt in (p_clean, a_clean):
                norm = normalize_for_search(txt)
                if not norm:
                    continue
                conn.execute(
                    """
                    INSERT INTO aliases
                        (media_item_id, group_key, alias_text, normalized_text, language, source, is_verified, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(group_key, normalized_text) DO UPDATE SET
                        media_item_id = COALESCE(excluded.media_item_id, aliases.media_item_id),
                        is_verified = 1
                    """,
                    (media_item_id, gk, txt, norm, detect_language(txt), source, now),
                )
            if media_item_id is not None:
                conn.execute(
                    "UPDATE aliases SET media_item_id = ? WHERE group_key = ?",
                    (media_item_id, gk),
                )
        self.db.log_activity(f"نام جایگزین ثبت شد: {p_clean} = {a_clean}", category="aliases")
        return {"group_key": gk, "aliases": self.get_group_aliases(gk)}

    def learn_alias(self, media_item_id: int, alias_text: str, group_key: str) -> None:
        """Record an alias learned from scanning files or user corrections."""
        cleaned = alias_text.strip()
        norm = normalize_for_search(cleaned)
        if not cleaned or not norm:
            return
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO aliases
                    (media_item_id, group_key, alias_text, normalized_text, language, source, is_verified, created_at)
                VALUES (?, ?, ?, ?, ?, 'learned', 1, ?)
                """,
                (media_item_id, group_key, cleaned, norm, detect_language(cleaned), utc_now_iso()),
            )

    def delete_alias(self, alias_id: int) -> None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT alias_text FROM aliases WHERE id = ?", (alias_id,)).fetchone()
            if not row:
                raise ValueError("نام جایگزین یافت نشد.")
            conn.execute("DELETE FROM aliases WHERE id = ?", (alias_id,))
        self.db.log_activity(f"نام جایگزین حذف شد: {row['alias_text']}", category="aliases")

    def link_group_to_media(self, group_key: str, media_item_id: int) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE aliases SET media_item_id = ? WHERE group_key = ?",
                (media_item_id, group_key),
            )
