"""
services/imdb_service.py — Unified IMDB/TMDB metadata service.

Fetch chain (fastest → richest):
  1. OMDb  (omdbapi.com)     — fast, covers movies + series, IMDB ratings
  2. TMDB  (themoviedb.org)  — rich posters, cast, genres, backdrops
  3. silentxbotz endpoint    — existing fallback (no key needed)

Results are cached in-memory for 6 hours to avoid hammering APIs.

Usage:
    from services.imdb_service import fetch_media_info, fetch_poster_url

    info = await fetch_media_info("Cobra Kai", year="2018", season=6)
    # info = {
    #   title, year, rating, votes, genres, director, cast,
    #   plot, poster, backdrop, imdb_id, imdb_url, tmdb_id,
    #   runtime, language, country, type, seasons, episodes
    # }
"""

from __future__ import annotations

import asyncio
import time
from typing import Optional, Dict, Any, List

import aiohttp

from info import OMDB_API_KEY, TMDB_API_KEY
from logging_helper import LOGGER

# ── Cache ────────────────────────────────────────────────────────────────────
_CACHE: Dict[str, tuple] = {}   # key → (data, expiry_ts)
_CACHE_TTL = 6 * 3600           # 6 hours

TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/"
TMDB_POSTER_SIZE   = "w500"
TMDB_BACKDROP_SIZE = "w1280"

# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

async def fetch_media_info(
    title: str,
    year:   Optional[str] = None,
    season: Optional[int] = None,
    imdb_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Fetch rich metadata for a movie or series.
    Returns a normalised dict or None if all sources fail.
    """
    cache_key = f"{(imdb_id or title).lower()}:{year}:{season}"
    cached = _cache_get(cache_key)
    if cached:
        return cached

    result = None

    # 1. OMDb ─────────────────────────────────────────────────────────────────
    if OMDB_API_KEY:
        result = await _omdb_fetch(title=title, year=year, imdb_id=imdb_id)

    # 2. TMDB ─────────────────────────────────────────────────────────────────
    if not result and TMDB_API_KEY:
        result = await _tmdb_fetch(title=title, year=year, season=season, imdb_id=imdb_id)

    # 3. silentxbotz fallback ─────────────────────────────────────────────────
    if not result:
        result = await _silentxbotz_fetch(title=title, year=year)

    if result:
        _cache_set(cache_key, result)

    return result


async def fetch_poster_url(
    title: str,
    year: Optional[str] = None,
    prefer_backdrop: bool = False,
) -> Optional[str]:
    """Return just the best available image URL."""
    info = await fetch_media_info(title, year=year)
    if not info:
        return None
    if prefer_backdrop and info.get("backdrop"):
        return info["backdrop"]
    return info.get("poster") or info.get("backdrop")


# ─────────────────────────────────────────────────────────────────────────────
# OMDb source
# ─────────────────────────────────────────────────────────────────────────────

async def _omdb_fetch(
    title: Optional[str] = None,
    year:  Optional[str] = None,
    imdb_id: Optional[str] = None,
) -> Optional[Dict]:
    params: Dict[str, str] = {"apikey": OMDB_API_KEY, "r": "json", "plot": "full"}
    if imdb_id:
        params["i"] = imdb_id
    elif title:
        params["t"] = title
        if year:
            params["y"] = year
    else:
        return None

    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(
                "https://www.omdbapi.com/",
                params=params,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as r:
                if r.status != 200:
                    return None
                data = await r.json()

        if data.get("Response") != "True":
            LOGGER.debug(f"OMDb no result for {title!r}: {data.get('Error')}")
            return None

        # Enrich: fetch TMDB poster if we have an imdb_id
        tmdb_poster = tmdb_backdrop = tmdb_id = None
        if TMDB_API_KEY and data.get("imdbID"):
            tmdb_extra = await _tmdb_by_imdb_id(data["imdbID"])
            if tmdb_extra:
                tmdb_poster   = tmdb_extra.get("poster")
                tmdb_backdrop = tmdb_extra.get("backdrop")
                tmdb_id       = tmdb_extra.get("tmdb_id")

        genres = [g.strip() for g in (data.get("Genre") or "").split(",") if g.strip()]
        cast   = [a.strip() for a in (data.get("Actors") or "").split(",") if a.strip()]

        poster = tmdb_poster or (data.get("Poster") if data.get("Poster") != "N/A" else None)

        return {
            "source":    "omdb",
            "title":     data.get("Title") or title,
            "year":      data.get("Year", year),
            "rating":    data.get("imdbRating", "N/A"),
            "votes":     data.get("imdbVotes", "N/A"),
            "genres":    genres,
            "director":  data.get("Director", "N/A"),
            "cast":      cast[:5],
            "plot":      (data.get("Plot") or "")[:400],
            "poster":    poster,
            "backdrop":  tmdb_backdrop,
            "imdb_id":   data.get("imdbID", ""),
            "imdb_url":  f"https://www.imdb.com/title/{data.get('imdbID')}/" if data.get("imdbID") else "",
            "tmdb_id":   tmdb_id,
            "runtime":   data.get("Runtime", "N/A"),
            "language":  data.get("Language", "N/A"),
            "country":   data.get("Country", "N/A"),
            "type":      data.get("Type", "movie"),   # "movie" / "series"
            "seasons":   data.get("totalSeasons"),
            "rated":     data.get("Rated", ""),
            "awards":    data.get("Awards", ""),
        }

    except Exception as e:
        LOGGER.warning(f"OMDb fetch error for {title!r}: {e}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# TMDB source
# ─────────────────────────────────────────────────────────────────────────────

async def _tmdb_fetch(
    title: Optional[str] = None,
    year:  Optional[str] = None,
    season: Optional[int] = None,
    imdb_id: Optional[str] = None,
) -> Optional[Dict]:
    """Search TMDB for a movie or TV series."""
    if not TMDB_API_KEY:
        return None

    headers = {"Authorization": f"Bearer {TMDB_API_KEY}", "accept": "application/json"}

    try:
        async with aiohttp.ClientSession(headers=headers) as sess:

            # If we have an imdb_id, use find endpoint for exact match
            if imdb_id:
                result = await _tmdb_find_by_imdb(sess, imdb_id)
                if result:
                    return result

            # Otherwise search by title
            for media_type in ("movie", "tv"):
                params: Dict[str, Any] = {"query": title, "include_adult": False}
                if year:
                    key = "primary_release_year" if media_type == "movie" else "first_air_date_year"
                    params[key] = year

                async with sess.get(
                    f"https://api.themoviedb.org/3/search/{media_type}",
                    params=params,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as r:
                    if r.status != 200:
                        continue
                    data = await r.json()

                results = data.get("results", [])
                if not results:
                    continue

                item = results[0]
                tmdb_id = item["id"]

                # Fetch full details
                detail_url = f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}"
                detail_params = {"append_to_response": "credits,external_ids,images"}
                async with sess.get(
                    detail_url,
                    params=detail_params,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as r:
                    if r.status != 200:
                        continue
                    detail = await r.json()

                return _parse_tmdb_detail(detail, media_type, season)

    except Exception as e:
        LOGGER.warning(f"TMDB fetch error for {title!r}: {e}")

    return None


async def _tmdb_by_imdb_id(imdb_id: str) -> Optional[Dict]:
    """Get TMDB poster/backdrop given an IMDB ID."""
    if not TMDB_API_KEY:
        return None
    headers = {"Authorization": f"Bearer {TMDB_API_KEY}", "accept": "application/json"}
    try:
        async with aiohttp.ClientSession(headers=headers) as sess:
            return await _tmdb_find_by_imdb(sess, imdb_id)
    except Exception:
        return None


async def _tmdb_find_by_imdb(sess: aiohttp.ClientSession, imdb_id: str) -> Optional[Dict]:
    try:
        async with sess.get(
            f"https://api.themoviedb.org/3/find/{imdb_id}",
            params={"external_source": "imdb_id"},
            timeout=aiohttp.ClientTimeout(total=8),
        ) as r:
            if r.status != 200:
                return None
            data = await r.json()

        for key, mtype in [("movie_results", "movie"), ("tv_results", "tv")]:
            items = data.get(key, [])
            if items:
                item = items[0]
                poster   = f"{TMDB_IMAGE_BASE}{TMDB_POSTER_SIZE}{item['poster_path']}"   if item.get("poster_path")   else None
                backdrop = f"{TMDB_IMAGE_BASE}{TMDB_BACKDROP_SIZE}{item['backdrop_path']}" if item.get("backdrop_path") else None
                return {"tmdb_id": item["id"], "poster": poster, "backdrop": backdrop}
    except Exception:
        pass
    return None


def _parse_tmdb_detail(detail: dict, media_type: str, season: Optional[int]) -> Dict:
    """Normalise a TMDB detail response into our standard dict."""
    poster   = f"{TMDB_IMAGE_BASE}{TMDB_POSTER_SIZE}{detail['poster_path']}"   if detail.get("poster_path")   else None
    backdrop = f"{TMDB_IMAGE_BASE}{TMDB_BACKDROP_SIZE}{detail['backdrop_path']}" if detail.get("backdrop_path") else None

    # Prefer landscape backdrop for series posters
    images   = detail.get("images", {})
    backdrops = images.get("backdrops", [])
    if backdrops:
        best_backdrop = f"{TMDB_IMAGE_BASE}{TMDB_BACKDROP_SIZE}{backdrops[0]['file_path']}"
        backdrop = backdrop or best_backdrop

    credits  = detail.get("credits", {})
    cast_raw = credits.get("cast", [])[:5]
    cast     = [c["name"] for c in cast_raw]

    crew     = credits.get("crew", [])
    directors= [c["name"] for c in crew if c.get("job") == "Director"][:2]

    genres   = [g["name"] for g in detail.get("genres", [])]

    ext_ids  = detail.get("external_ids", {})
    imdb_id  = ext_ids.get("imdb_id", "")

    if media_type == "movie":
        title    = detail.get("title") or detail.get("original_title", "")
        year     = (detail.get("release_date") or "")[:4]
        runtime  = f"{detail.get('runtime', 0)} min"
        type_str = "movie"
        seasons  = None
    else:
        title    = detail.get("name") or detail.get("original_name", "")
        year     = (detail.get("first_air_date") or "")[:4]
        runtime  = f"{detail.get('episode_run_time', [0])[0] if detail.get('episode_run_time') else 0} min"
        type_str = "series"
        seasons  = detail.get("number_of_seasons")

    rating = str(round(detail.get("vote_average", 0), 1))
    votes  = str(detail.get("vote_count", 0))
    langs  = [l.get("english_name", "") for l in detail.get("spoken_languages", [])]

    return {
        "source":   "tmdb",
        "title":    title,
        "year":     year,
        "rating":   rating,
        "votes":    votes,
        "genres":   genres,
        "director": ", ".join(directors) if directors else "N/A",
        "cast":     cast,
        "plot":     (detail.get("overview") or "")[:400],
        "poster":   poster,
        "backdrop": backdrop,
        "imdb_id":  imdb_id,
        "imdb_url": f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else "",
        "tmdb_id":  detail.get("id"),
        "runtime":  runtime,
        "language": ", ".join(langs[:3]),
        "country":  ", ".join(c.get("name","") for c in detail.get("production_countries",[]))[:60],
        "type":     type_str,
        "seasons":  seasons,
        "rated":    "",
        "awards":   "",
    }


# ─────────────────────────────────────────────────────────────────────────────
# silentxbotz fallback (existing endpoint, no key)
# ─────────────────────────────────────────────────────────────────────────────

async def _silentxbotz_fetch(title: str, year: Optional[str] = None) -> Optional[Dict]:
    base_url = "https://image.silentxbotz.tech/api/v2/poster"
    params: Dict[str, str] = {"title": title.strip()}
    if year:
        params["year"] = year
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(
                base_url, params=params,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                if r.status != 200:
                    return None
                data = await r.json()

        raw_dir = data.get("director")
        director = ", ".join(raw_dir) if isinstance(raw_dir, list) else (raw_dir or "N/A")

        poster_url   = data.get("poster_url",   "")
        backdrop_url = data.get("backdrop_url", "")
        imdb_id      = data.get("imdb_id", "")

        return {
            "source":   "silentxbotz",
            "title":    data.get("title", title),
            "year":     (data.get("release_date") or "")[:4],
            "rating":   f"{data['vote_average']:.1f}" if data.get("vote_average") else "N/A",
            "votes":    f"{data['vote_count']:,}" if data.get("vote_count") else "0",
            "genres":   data.get("genres", []),
            "director": director,
            "cast":     [a if isinstance(a, str) else a.get("name","") for a in (data.get("cast") or [])[:5]],
            "plot":     (data.get("overview") or "")[:400],
            "poster":   poster_url or None,
            "backdrop": backdrop_url or None,
            "imdb_id":  imdb_id,
            "imdb_url": f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else "",
            "tmdb_id":  data.get("id"),
            "runtime":  "N/A",
            "language": data.get("original_language", ""),
            "country":  "",
            "type":     (data.get("type") or "movie").lower(),
            "seasons":  None,
            "rated":    "",
            "awards":   "",
        }

    except Exception as e:
        LOGGER.warning(f"silentxbotz fetch error for {title!r}: {e}")
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Cache helpers
# ─────────────────────────────────────────────────────────────────────────────

def _cache_get(key: str) -> Optional[Dict]:
    entry = _CACHE.get(key)
    if entry and time.time() < entry[1]:
        return entry[0]
    _CACHE.pop(key, None)
    return None


def _cache_set(key: str, data: Dict) -> None:
    # Keep cache from growing unbounded
    if len(_CACHE) > 500:
        oldest = sorted(_CACHE.items(), key=lambda x: x[1][1])[:100]
        for k, _ in oldest:
            _CACHE.pop(k, None)
    _CACHE[key] = (data, time.time() + _CACHE_TTL)
