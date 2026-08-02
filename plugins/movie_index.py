"""
movie_index.py — Auto-enrichment of indexed media files.

When a file is saved into the database (via channel.py), this module:
  1. Auto-categorizes it using movie keyword map.
  2. Extracts tags from filename/caption.
  3. Fetches TMDB metadata (director, cast, genres) if available.
  4. Detects multi-part movies and registers part groups.
  5. Awards the bot owner / indexing user with credits.

This runs as a background post-processing task, not blocking the index flow.
"""

from __future__ import annotations

import re
import asyncio
from typing import Optional, List

from pyrogram import Client, filters
from pyrogram.types import Message

from info import ADMINS, CHANNELS, LOG_CHANNEL, MOVIE_UPDATE_CHANNEL
from utils import clean_filename, fetch_tmdb_data, temp
from database.movie_db import (
    upsert_movie_meta,
    register_part_group,
    auto_categorize,
    add_credits,
    CREDITS_PER_INDEX,
)
from logging_helper import LOGGER

# ── Part-detection regex ──────────────────────────────────────────────────────
_PART_RE = re.compile(
    r'(?i)(?:part|pt|cd|disc|disk)[.\s_-]*(\d{1,2})\b'
    r'|(?:\bpart\b|\bpt\b|\bcd\b)(\d{1,2})\b',
    re.IGNORECASE,
)
_YEAR_RE  = re.compile(r'\b(19|20)\d{2}\b')


def _extract_tags_from_text(text: str) -> List[str]:
    """Heuristically extract tags from a movie filename or caption."""
    text_lower = text.lower()
    tag_keywords = {
        # quality
        "4k", "2160p", "1080p", "720p", "480p", "hdrip", "webrip", "bluray",
        "blu-ray", "bdrip", "dvdrip", "web-dl", "hdts", "camrip", "predvd",
        # audio
        "dual audio", "multi audio", "hindi dubbed", "tamil dubbed",
        "english dubbed", "dolby", "dts", "aac",
        # extras
        "extended", "director's cut", "uncut", "theatrical",
        "remastered", "restored",
    }
    found = []
    for kw in tag_keywords:
        if kw in text_lower:
            found.append(kw.replace(" ", "_"))
    return found[:8]


def _extract_part_number(filename: str) -> Optional[int]:
    m = _PART_RE.search(filename)
    if m:
        return int(m.group(1) or m.group(2))
    return None


def _extract_base_title(filename: str) -> str:
    """Strip year, quality, part info and return cleaned title."""
    name = clean_filename(filename)
    # remove year
    name = _YEAR_RE.sub("", name)
    # remove part indicator
    name = _PART_RE.sub("", name)
    # remove quality labels
    name = re.sub(r'\b(4k|2160p|1080p|720p|480p|hdrip|webrip|bluray|web-dl|dvdrip|bdrip|hdts|camrip)\b', "", name, flags=re.IGNORECASE)
    return re.sub(r'\s{2,}', ' ', name).strip()


async def enrich_file(file_id: str, file_name: str, file_size: int,
                      caption: str = "", indexer_user_id: Optional[int] = None):
    """
    Background task: enrich a newly indexed file with metadata.
    Called from channel.py after save_file() succeeds.
    """
    try:
        from file_parser import parse_file

        text  = f"{file_name} {caption or ''}"
        meta  = parse_file(text)

        title    = meta.clean_title or _extract_base_title(file_name)
        year     = meta.year
        category = auto_categorize(text)

        # Build tags from parser + our heuristic extractor
        tags = _extract_tags_from_text(text)
        if meta.quality:
            tags.append(meta.quality.lower())
        if meta.hdr:
            tags.append(meta.hdr.lower().replace(" ", "_"))
        if meta.codec:
            tags.append(meta.codec.lower().split()[0])
        if meta.source:
            tags.append(meta.source.lower().replace("-", ""))
        for lang in meta.languages:
            tags.append(lang.lower())
        tags = list(dict.fromkeys(tags))[:10]  # dedupe, max 10

        # ── Metadata fetch (OMDb → TMDB → silentxbotz fallback) ─────────────
        info = None
        if title:
            try:
                from services.imdb_service import fetch_media_info
                info = await fetch_media_info(title, year=year, season=meta.season)
            except Exception as e:
                LOGGER.warning(f"imdb_service fetch error for '{title}': {e}")
            # legacy fallback
            if not info:
                try:
                    info = await fetch_tmdb_data(title, year)
                except Exception:
                    pass

        # Build the DB document (rename to avoid shadowing FileMeta `meta`)
        doc: dict = {
            "file_id":    file_id,
            "file_name":  file_name,
            "file_size":  file_size,
            "category":   category,
            "tags":       tags,
            "title":      title,
            # parsed fields from file_parser
            "quality":    meta.quality,
            "hdr":        meta.hdr,
            "codec":      meta.codec,
            "source":     meta.source,
            "platform":   meta.platform,
            "languages":  meta.languages,
            "is_multi":   meta.is_multi,
            "season":     meta.season,
            "ep_start":   meta.ep_start,
            "ep_end":     meta.ep_end,
            "is_combined":meta.is_combined,
            "has_esub":   meta.has_esub,
            "year":       meta.year,
        }

        if info:
            raw_genres = info.get("genres", [])
            genres = [g if isinstance(g, str) else g.get("name", "") for g in raw_genres]
            doc.update({
                "director": info.get("director", ""),
                "cast":     [a if isinstance(a, str) else a.get("name", "") for a in (info.get("cast") or [])[:5]],
                "genres":   genres,
                "year":     info.get("year") or year,
                "rating":   info.get("rating", ""),
                "votes":    info.get("votes", ""),
                "imdb_id":  info.get("imdb_id", ""),
                "imdb_url": info.get("imdb_url", ""),
                "tmdb_id":  info.get("tmdb_id"),
                "poster":   info.get("poster", ""),
                "backdrop": info.get("backdrop", ""),
                "overview": (info.get("plot") or "")[:300],
                "runtime":  info.get("runtime", ""),
                "type":     info.get("type", "movie"),
                "seasons":  info.get("seasons"),
                "rated":    info.get("rated", ""),
                "meta_source": info.get("source", ""),
            })
            for g in genres[:3]:
                slug = g.lower().replace(" ", "_")
                if slug not in doc["tags"]:
                    doc["tags"].append(slug)

        await upsert_movie_meta(file_id, doc)

        # ── Series group registration (episodes of same show+season) ─────────
        if meta.season is not None or meta.ep_start is not None:
            from database.movie_db import register_episode
            await register_episode(
                file_id    = file_id,
                show_title = title,
                season     = meta.season,
                ep_num     = meta.ep_start,
                ep_end     = meta.ep_end,
                is_combined= meta.is_combined,
                quality    = meta.quality or "",
                source     = meta.source  or "",
                platform   = meta.platform or "",
                languages  = meta.languages or [],
            )
            LOGGER.info(f"Episode registered in series group for '{title}' S{meta.season}.")

        # ── Part-group detection (multi-part movies) ──────────────────────────
        part_num = _extract_part_number(file_name)
        if part_num is not None and title:
            await register_part_group(title, [file_id])
            LOGGER.info(f"Part {part_num} of '{title}' registered in group.")

        # ── Credit the indexer ────────────────────────────────────────────────
        if indexer_user_id:
            await add_credits(indexer_user_id, CREDITS_PER_INDEX, reason="file_indexed")
            LOGGER.info(f"Credited {CREDITS_PER_INDEX} credits to user {indexer_user_id} for indexing.")

        LOGGER.info(f"Enriched file {file_id} | cat={category} | tags={tags[:3]}")

    except Exception as e:
        LOGGER.error(f"enrich_file error for {file_id}: {e}")
