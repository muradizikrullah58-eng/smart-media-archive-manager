"""Bilingual (Persian/English/Latin) filename and folder metadata parser.

Handles messy real-world archive names including dots, dashes, underscores,
brackets, parentheses, '&', '=', Persian digits, and common anime/donghua/manhwa patterns.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .config import (
    ARCHIVE_EXTENSIONS,
    AUDIO_EXTENSIONS,
    BOOK_EXTENSIONS,
    GAME_EXTENSIONS,
    IMAGE_EXTENSIONS,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
)

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
ARABIC_CHAR_MAP = str.maketrans(
    {
        "ي": "ی",
        "ى": "ی",
        "ك": "ک",
        "ؤ": "و",
        "إ": "ا",
        "أ": "ا",
        "آ": "ا",
        "ة": "ه",
        "\u200c": " ",  # ZWNJ -> space for matching
        "\u200f": "",   # RLM
        "\u200e": "",   # LRM
        "\ufeff": "",   # BOM
    }
)

PERSIAN_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
QUALITY_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(2160p|4k|uhd|1440p|1080p|1080i|720p|540p|480p|360p|240p)(?![A-Za-z0-9])"
)
CODEC_TAG_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(x264|x265|h\.?264|h\.?265|hevc|av1|10bit|8bit|bluray|bdrip|web-?dl|webrip|hdr10?|aac|flac|dual[-_\s]?audio|multi[-_\s]?sub|hardsub|softsub|sub|farsisub|dub|farsi|persian)(?![A-Za-z0-9])"
)
YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20[0-3]\d)(?!\d)")
SXXEYY_RE = re.compile(r"(?i)(?<![A-Za-z0-9])S(\d{1,2})\s*[.\-_ ]?\s*E(?:P)?(\d{1,4})(?![0-9])")
SEASON_WORD_RE = re.compile(r"(?i)(?:season|فصل)\s*[.\-_ ]?\s*(\d{1,2})(?!\d)")
ORDINAL_SEASON_RE = re.compile(r"(?i)\b(\d{1,2})(?:st|nd|rd|th)\s+season\b")
SEASON_SHORT_RE = re.compile(r"(?i)(?<![A-Za-z0-9])S(\d{1,2})(?![A-Za-z0-9])")
PART_RE = re.compile(r"(?i)(?:part|cour|بخش|پارت)\s*[.\-_ ]?\s*(\d{1,2})(?!\d)")
CHAPTER_RE = re.compile(
    r"(?i)(?:chapter|chap|ch\.?|چپتر|فصل\s*مانهوا)\s*[.\-_ ]?\s*(\d{1,4}(?:\.\d{1,2})?)(?!\d)"
)
EPISODE_WORD_RE = re.compile(
    r"(?i)(?:episode|ep\.?|قسمت)\s*[.\-_ ]?\s*(\d{1,4})(?!\d)"
)
EPISODE_SHORT_RE = re.compile(r"(?i)(?<![A-Za-z0-9])E(\d{1,4})(?!\d)")
BRACKET_NUM_RE = re.compile(r"[\[\(](\d{2,4})[\]\)]")
DASH_EPISODE_RE = re.compile(r"\s[-–—]\s*(\d{1,4})(?=\s|$|\[|\(|\.)")
NOISE_WORD_RE = re.compile(
    r"(?i)\b(?:farsi|persian|sub|dub|end|complete|final|uncensored|remastered|extended|special|ova|ona|batch|collection)\b"
)
RELEASE_GROUP_RE = re.compile(r"^\s*\[[^\]]{1,25}\]\s*(?=[A-Za-z\u0600-\u06FF])")
MULTI_SEP_RE = re.compile(r"[._]+")
SPACE_RE = re.compile(r"\s+")


def normalize_persian(text: str) -> str:
    """Normalize Persian/Arabic letters, digits, and spacing for reliable matching."""
    if not text:
        return ""
    s = text.translate(PERSIAN_DIGITS).translate(ARABIC_CHAR_MAP)
    s = SPACE_RE.sub(" ", s).strip()
    return s


def normalize_for_search(text: str) -> str:
    """Aggressive normalization for fuzzy matching (removes separators, lowercases)."""
    if not text:
        return ""
    s = normalize_persian(text).lower()
    # Replace punctuation/separators with spaces
    s = re.sub(r"[\[\]\(\)\{\}._\-–—&+=:;,/\\|!?\"'~`@#$%^*<>]+", " ", s)
    s = SPACE_RE.sub(" ", s).strip()
    return s


def compact_key(text: str) -> str:
    """Return separator-free lowercase key so 'Black Clover' == 'BlackClover'."""
    return normalize_for_search(text).replace(" ", "")


def detect_language(text: str) -> str:
    """Classify text language as fa, en, mixed, or other."""
    has_fa = bool(PERSIAN_CHAR_RE.search(text))
    has_en = bool(LATIN_CHAR_RE.search(text))
    if has_fa and has_en:
        return "mixed"
    if has_fa:
        return "fa"
    if has_en:
        return "en"
    return "other"


@dataclass
class ParsedMedia:
    """Structured metadata extracted from a media filename or folder name."""

    raw_name: str
    title_en: str = ""
    title_fa: str = ""
    extra_aliases: list[str] = field(default_factory=list)
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    abs_episode: int | None = None
    part: int | None = None
    chapter: float | None = None
    quality: str = ""
    release_info: str = ""
    extension: str = ""
    media_type_hint: str = ""

    @property
    def canonical_title(self) -> str:
        """Primary display/grouping title (prefers English, falls back to Persian)."""
        return self.title_en or self.title_fa or self.raw_name

    def to_dict(self) -> dict:
        return {
            "raw_name": self.raw_name,
            "title_en": self.title_en,
            "title_fa": self.title_fa,
            "extra_aliases": list(self.extra_aliases),
            "year": self.year,
            "season": self.season,
            "episode": self.episode,
            "abs_episode": self.abs_episode,
            "part": self.part,
            "chapter": self.chapter,
            "quality": self.quality,
            "release_info": self.release_info,
            "extension": self.extension,
            "media_type_hint": self.media_type_hint,
        }


def _strip_extension(name: str, is_file: bool) -> tuple[str, str]:
    if not is_file:
        return name, ""
    p = Path(name)
    ext = p.suffix.lower()
    known = VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS | ARCHIVE_EXTENSIONS | BOOK_EXTENSIONS | AUDIO_EXTENSIONS | GAME_EXTENSIONS | IMAGE_EXTENSIONS
    if ext in known or (1 <= len(ext) <= 5 and ext[1:].isalnum()):
        return name[: -len(ext)], ext
    return name, ""


def _clean_title_fragment(text: str) -> str:
    """Clean extracted English or Persian title fragment without losing words."""
    s = text.strip()
    s = s.replace("_", " ")
    # Replace dot between words (e.g. black.clover) with space, preserve abbreviations slightly
    s = re.sub(r"(?<!\d)\.(?!\d)", " ", s)
    s = re.sub(r"^\s*[\-–—&+=:;,|/\\]+\s*", "", s)
    s = re.sub(r"\s*[\-–—&+=:;,|/\\]+\s*$", "", s)
    s = re.sub(r"[\[\]\(\)\{\}]+", " ", s)
    s = SPACE_RE.sub(" ", s).strip()
    return s


def _split_bilingual_parts(text: str) -> tuple[list[str], list[str]]:
    """Split a cleaned text string into English fragments and Persian fragments."""
    en_parts: list[str] = []
    fa_parts: list[str] = []

    # First check bracketed content e.g. [شبدر سیاه] or [وان پیس=لوفی]
    bracket_contents = re.findall(r"[\[\(]([^\[\]\(\)]+)[\]\)]", text)
    outside = re.sub(r"[\[\(][^\[\]\(\)]*[\]\)]", " ", text)

    all_segments: list[str] = []
    for seg in re.split(r"\s*(?:[–—&+=|]|(?:\s-\s))\s*", outside):
        seg = seg.strip()
        if seg:
            all_segments.append(seg)
    for bc in bracket_contents:
        for seg in re.split(r"\s*(?:[–—&+=|]|(?:\s-\s))\s*", bc):
            seg = seg.strip()
            if seg:
                all_segments.append(seg)

    for seg in all_segments:
        has_fa = bool(PERSIAN_CHAR_RE.search(seg))
        has_en = bool(LATIN_CHAR_RE.search(seg))
        if has_fa and not has_en:
            cleaned = _clean_title_fragment(seg)
            if cleaned and not _is_noise_only(cleaned):
                fa_parts.append(cleaned)
        elif has_en and not has_fa:
            cleaned = _clean_title_fragment(seg)
            if cleaned and not _is_noise_only(cleaned):
                en_parts.append(cleaned)
        elif has_fa and has_en:
            # Split mixed tokens cleanly
            en_tokens: list[str] = []
            fa_tokens: list[str] = []
            for tok in re.split(r"[\s._]+", seg):
                if not tok:
                    continue
                if PERSIAN_CHAR_RE.search(tok):
                    fa_tokens.append(tok)
                elif LATIN_CHAR_RE.search(tok):
                    en_tokens.append(tok)
            if en_tokens:
                ce = _clean_title_fragment(" ".join(en_tokens))
                if ce and not _is_noise_only(ce):
                    en_parts.append(ce)
            if fa_tokens:
                cf = _clean_title_fragment(" ".join(fa_tokens))
                if cf and not _is_noise_only(cf):
                    fa_parts.append(cf)

    return _dedupe_preserve(en_parts), _dedupe_preserve(fa_parts)


def _is_noise_only(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if re.fullmatch(r"[\d\s.\-–—xX]+", t):
        return True
    if re.fullmatch(r"(?i)(?:1080p|720p|480p|360p|2160p|4k|x264|x265|hevc|av1|aac|flac|web-?dl|webrip|bluray|bdrip|hdr|sub|dub|farsi|persian|softsub|hardsub|mp4|mkv|avi|zip|rar|pdf|end|ova|ona)", t):
        return True
    return False


def _dedupe_preserve(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = compact_key(item)
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def parse_media_name(raw_name: str, is_file: bool = True, parent_path: str = "") -> ParsedMedia:
    """Parse real-world Persian/English/Latin media filename or folder name."""
    original = raw_name.strip()
    stem, ext = _strip_extension(original, is_file=is_file)
    result = ParsedMedia(raw_name=original, extension=ext)

    # Normalize digits/Arabic letters for regex extraction (keep clean copy for display)
    working = stem.translate(PERSIAN_DIGITS).translate(ARABIC_CHAR_MAP)

    # Remove leading fansub/release group tag ONLY if title follows
    working_no_lead = RELEASE_GROUP_RE.sub("", working)
    if working_no_lead.strip():
        working = working_no_lead

    # Extract quality tags
    q_match = QUALITY_RE.search(working)
    if q_match:
        q_val = q_match.group(1).lower()
        result.quality = "2160p" if q_val in {"4k", "uhd"} else q_val
        working = QUALITY_RE.sub(" ", working)

    # Extract release/codec tags
    codec_hits = [m.group(1) for m in CODEC_TAG_RE.finditer(working)]
    if codec_hits:
        result.release_info = " ".join(_dedupe_preserve(codec_hits))
        working = CODEC_TAG_RE.sub(" ", working)

    # Extract SxxEyy (e.g. [S3E03], S01E02)
    sxe = SXXEYY_RE.search(working)
    if sxe:
        result.season = int(sxe.group(1))
        result.episode = int(sxe.group(2))
        working = SXXEYY_RE.sub(" ", working)

    # Extract bracketed numeric episode/absolute number (e.g. [069] in Azure Legacy[2026][S3E03][069].[1080p])
    # Must run AFTER removing years or skip 1900-2039
    for bm in list(BRACKET_NUM_RE.finditer(working)):
        num = int(bm.group(1))
        if 1900 <= num <= 2039:
            continue
        if result.episode is not None and result.abs_episode is None:
            result.abs_episode = num
            working = working.replace(bm.group(0), " ", 1)
        elif result.episode is None and result.chapter is None:
            if ext in ARCHIVE_EXTENSIONS:
                result.chapter = float(num)
            else:
                result.episode = num
            working = working.replace(bm.group(0), " ", 1)

    # Extract year (1900-2039)
    year_matches = list(YEAR_RE.finditer(working))
    if year_matches:
        # Prefer last valid year (common pattern: Title 2026 or Title (2026))
        last_y = year_matches[-1]
        result.year = int(last_y.group(1))
        working = working[: last_y.start()] + " " + working[last_y.end() :]

    # Extract ordinal season (e.g. "2nd Season")
    ord_s = ORDINAL_SEASON_RE.search(working)
    if ord_s and result.season is None:
        result.season = int(ord_s.group(1))
        working = ORDINAL_SEASON_RE.sub(" ", working)

    # Extract chapter (manhwa/manga/comics)
    ch_m = CHAPTER_RE.search(working)
    if ch_m:
        try:
            result.chapter = float(ch_m.group(1))
        except ValueError:
            pass
        working = CHAPTER_RE.sub(" ", working)

    # Extract season word (Season 2 / فصل 2)
    sw_m = SEASON_WORD_RE.search(working)
    if sw_m and result.season is None:
        result.season = int(sw_m.group(1))
        working = SEASON_WORD_RE.sub(" ", working)

    # Extract Part / Cour
    pt_m = PART_RE.search(working)
    if pt_m:
        result.part = int(pt_m.group(1))
        working = PART_RE.sub(" ", working)

    # Extract episode word (Episode 01 / EP01 / قسمت 05)
    ew_m = EPISODE_WORD_RE.search(working)
    if ew_m and result.episode is None:
        result.episode = int(ew_m.group(1))
        working = EPISODE_WORD_RE.sub(" ", working)

    # Extract short E01 or S02 only if clearly isolated
    if result.episode is None:
        es_m = EPISODE_SHORT_RE.search(working)
        if es_m:
            result.episode = int(es_m.group(1))
            working = EPISODE_SHORT_RE.sub(" ", working)

    if result.season is None:
        ss_m = SEASON_SHORT_RE.search(working)
        if ss_m:
            result.season = int(ss_m.group(1))
            working = SEASON_SHORT_RE.sub(" ", working)

    # Extract trailing dash episode (e.g. "One Piece - 045")
    if result.episode is None and result.chapter is None:
        de_m = DASH_EPISODE_RE.search(working)
        if de_m:
            num = int(de_m.group(1))
            if num < 1900:
                if ext in ARCHIVE_EXTENSIONS:
                    result.chapter = float(num)
                else:
                    result.episode = num
                working = working[: de_m.start()] + " " + working[de_m.end() :]

    # If still no title clue because it's a pure episode file like "S01E02.mkv", leave titles empty
    en_parts, fa_parts = _split_bilingual_parts(working)

    if en_parts:
        # Strip lingering pure numeric tokens at ends
        primary_en = re.sub(r"\s+\d{1,3}$", "", en_parts[0]).strip() if (result.episode is not None or result.chapter is not None) else en_parts[0]
        result.title_en = primary_en or en_parts[0]
        result.extra_aliases.extend(en_parts[1:])

    if fa_parts:
        result.title_fa = fa_parts[0]
        result.extra_aliases.extend(fa_parts[1:])

    # Clean empty/noise-only titles
    if result.title_en and _is_noise_only(result.title_en):
        result.title_en = ""
    if result.title_fa and _is_noise_only(result.title_fa):
        result.title_fa = ""

    result.extra_aliases = _dedupe_preserve(
        a for a in result.extra_aliases
        if compact_key(a) not in {compact_key(result.title_en), compact_key(result.title_fa)}
    )

    result.media_type_hint = infer_media_type(original, ext, parent_path, result.chapter is not None)
    return result


def infer_media_type(filename: str, ext: str, parent_path: str = "", has_chapter: bool = False) -> str:
    """Infer media category from file extension and Persian/English folder keywords."""
    ctx = normalize_for_search(f"{parent_path} {filename}")
    ext_l = ext.lower()

    # Keyword hints in folder/file path take priority for ambiguous containers (.mkv/.mp4/.zip)
    keyword_rules = [
        ("donghua", ("donghua", "دونگهوا", "دانگهوا", "chinese anime", "انیمیشن چینی")),
        ("manhwa", ("manhwa", "مانهوا", "webtoon", "وبتون")),
        ("manga", ("manga", "مانگا")),
        ("comics", ("comic", "comics", "کمیک", "کامیک")),
        ("anime", ("anime", "انیمه", "انیمیشن ژاپنی")),
        ("cartoon", ("cartoon", "کارتون")),
        ("animation", ("animation", "انیمیشن")),
        ("tv_series", ("tv series", "series", "سریال")),
        ("movie", ("movie", "movies", "film", "فیلم", "سینمایی")),
        ("music", ("music", "audio", "ost", "soundtrack", "موزیک", "آهنگ", "موسیقی")),
        ("game", ("game", "games", "بازی", "setup")),
        ("pdf", ("book", "books", "ebook", "novel", "کتاب", "رمان")),
    ]
    for mtype, keywords in keyword_rules:
        if any(kw in ctx for kw in keywords):
            # Don't label a .srt or .jpg inside an anime folder as pdf/etc.
            if mtype == "pdf" and ext_l in VIDEO_EXTENSIONS:
                continue
            return mtype

    if ext_l in BOOK_EXTENSIONS:
        return "pdf"
    if ext_l in AUDIO_EXTENSIONS:
        return "music"
    if ext_l in GAME_EXTENSIONS:
        return "game"
    if ext_l in ARCHIVE_EXTENSIONS:
        return "manhwa" if has_chapter else "comics"
    if ext_l in VIDEO_EXTENSIONS:
        return "anime" if has_chapter else "other"
    return "other"


def is_pure_episode_name(name: str) -> bool:
    """Return True if filename contains only season/episode/chapter info with no series title."""
    p = parse_media_name(name, is_file=True)
    return not p.title_en and not p.title_fa and (
        p.episode is not None or p.season is not None or p.chapter is not None
    )
