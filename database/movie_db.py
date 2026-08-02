"""
movie_db.py — Extended movie metadata & access-credit system.

Inspired by ExplicitExchange's access model, adapted for a movies/series
filter bot running on Pyrogram.

Collections:
  movie_meta     — per-file enriched metadata (tags, genres, director, cast, etc.)
  movie_credits  — per-user credit/access ledger
  part_groups    — multi-part movie group registry
"""

from __future__ import annotations

import re
import hashlib
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Tuple, Any

from motor.motor_asyncio import AsyncIOMotorClient
from info import DATABASE_URI, DATABASE_NAME
from logging_helper import LOGGER

# ── DB connection (reuses the same Atlas cluster) ────────────────────────────
_client = AsyncIOMotorClient(DATABASE_URI)
_db = _client[DATABASE_NAME]

movie_meta_col   = _db["movie_meta"]
credits_col      = _db["movie_credits"]
part_groups_col  = _db["movie_part_groups"]

# ── Index setup ──────────────────────────────────────────────────────────────
async def ensure_indexes():
    try:
        await movie_meta_col.create_index([("file_id", 1)], unique=True)
        await movie_meta_col.create_index([("tags", 1)])
        await movie_meta_col.create_index([("genres", 1)])
        await movie_meta_col.create_index([("director", 1)])
        await movie_meta_col.create_index([("cast", 1)])
        await movie_meta_col.create_index([("category", 1)])
        await movie_meta_col.create_index([("part_group_id", 1)])
        await movie_meta_col.create_index([("series_id", 1)])
        await part_groups_col.create_index([("group_id", 1)], unique=True)
        await credits_col.create_index([("user_id", 1)], unique=True)
        await ensure_series_indexes()
        LOGGER.info("movie_db indexes ensured.")
    except Exception as e:
        LOGGER.error(f"movie_db index error: {e}")


# ═══════════════════════════════════════════════════════════════════════════════
# MOVIE META
# ═══════════════════════════════════════════════════════════════════════════════

async def upsert_movie_meta(file_id: str, meta: Dict) -> None:
    """Store / update enriched metadata for a file_id."""
    try:
        await movie_meta_col.update_one(
            {"file_id": file_id},
            {"$set": {**meta, "updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
    except Exception as e:
        LOGGER.error(f"upsert_movie_meta: {e}")


async def get_movie_meta(file_id: str) -> Optional[Dict]:
    try:
        return await movie_meta_col.find_one({"file_id": file_id})
    except Exception as e:
        LOGGER.error(f"get_movie_meta: {e}")
        return None


async def search_by_tag(tag: str, skip: int = 0, limit: int = 10) -> Tuple[List, int]:
    tag = tag.lower().strip()
    flt = {"tags": {"$in": [tag]}}
    try:
        total = await movie_meta_col.count_documents(flt)
        docs = await movie_meta_col.find(flt).sort("updated_at", -1).skip(skip).limit(limit).to_list(length=limit)
        return docs, total
    except Exception as e:
        LOGGER.error(f"search_by_tag: {e}")
        return [], 0


async def search_by_genre(genre: str, skip: int = 0, limit: int = 10) -> Tuple[List, int]:
    genre = genre.lower().strip()
    flt = {"genres": {"$regex": genre, "$options": "i"}}
    try:
        total = await movie_meta_col.count_documents(flt)
        docs = await movie_meta_col.find(flt).sort("updated_at", -1).skip(skip).limit(limit).to_list(length=limit)
        return docs, total
    except Exception as e:
        LOGGER.error(f"search_by_genre: {e}")
        return [], 0


async def search_by_director(director: str, skip: int = 0, limit: int = 10) -> Tuple[List, int]:
    flt = {"director": {"$regex": director, "$options": "i"}}
    try:
        total = await movie_meta_col.count_documents(flt)
        docs = await movie_meta_col.find(flt).sort("updated_at", -1).skip(skip).limit(limit).to_list(length=limit)
        return docs, total
    except Exception as e:
        LOGGER.error(f"search_by_director: {e}")
        return [], 0


async def search_by_cast(actor: str, skip: int = 0, limit: int = 10) -> Tuple[List, int]:
    flt = {"cast": {"$regex": actor, "$options": "i"}}
    try:
        total = await movie_meta_col.count_documents(flt)
        docs = await movie_meta_col.find(flt).sort("updated_at", -1).skip(skip).limit(limit).to_list(length=limit)
        return docs, total
    except Exception as e:
        LOGGER.error(f"search_by_cast: {e}")
        return [], 0


async def search_by_category(category: str, skip: int = 0, limit: int = 10) -> Tuple[List, int]:
    flt = {"category": category}
    try:
        total = await movie_meta_col.count_documents(flt)
        docs = await movie_meta_col.find(flt).sort("updated_at", -1).skip(skip).limit(limit).to_list(length=limit)
        return docs, total
    except Exception as e:
        LOGGER.error(f"search_by_category: {e}")
        return [], 0


async def get_popular_tags(limit: int = 20) -> List[str]:
    """Return tags sorted by frequency."""
    try:
        pipeline = [
            {"$unwind": "$tags"},
            {"$group": {"_id": "$tags", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": limit},
        ]
        cursor = movie_meta_col.aggregate(pipeline)
        return [doc["_id"] async for doc in cursor]
    except Exception as e:
        LOGGER.error(f"get_popular_tags: {e}")
        return []


async def get_popular_genres(limit: int = 20) -> List[str]:
    try:
        pipeline = [
            {"$unwind": "$genres"},
            {"$group": {"_id": "$genres", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": limit},
        ]
        cursor = movie_meta_col.aggregate(pipeline)
        return [doc["_id"] async for doc in cursor]
    except Exception as e:
        LOGGER.error(f"get_popular_genres: {e}")
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# PART GROUPS  (multi-part movies)
# ═══════════════════════════════════════════════════════════════════════════════

def _make_group_id(title: str) -> str:
    """Deterministic group ID from cleaned movie title."""
    clean = re.sub(r'[^a-z0-9]', '', title.lower())
    return hashlib.md5(clean.encode()).hexdigest()[:12]


async def register_part_group(title: str, file_ids: List[str]) -> str:
    """Register or update a part group. Returns group_id."""
    group_id = _make_group_id(title)
    try:
        await part_groups_col.update_one(
            {"group_id": group_id},
            {
                "$set":  {"title": title, "updated_at": datetime.now(timezone.utc)},
                "$addToSet": {"file_ids": {"$each": file_ids}},
            },
            upsert=True,
        )
        # tag each movie_meta record
        for fid in file_ids:
            await movie_meta_col.update_one(
                {"file_id": fid},
                {"$set": {"part_group_id": group_id}},
            )
    except Exception as e:
        LOGGER.error(f"register_part_group: {e}")
    return group_id


async def get_part_group(group_id: str) -> Optional[Dict]:
    try:
        return await part_groups_col.find_one({"group_id": group_id})
    except Exception as e:
        LOGGER.error(f"get_part_group: {e}")
        return None


async def get_files_in_group(group_id: str) -> List[str]:
    doc = await get_part_group(group_id)
    return doc.get("file_ids", []) if doc else []


# ═══════════════════════════════════════════════════════════════════════════════
# CREDIT / ACCESS SYSTEM
# ═══════════════════════════════════════════════════════════════════════════════

DEFAULT_CREDITS = 0
CREDITS_PER_INDEX = 5       # credits earned when a user indexes a file
CREDITS_PER_REFERRAL = 20   # credits earned for each successful referral

async def _get_or_create_credits_doc(user_id: int) -> Dict:
    doc = await credits_col.find_one({"user_id": user_id})
    if not doc:
        doc = {
            "user_id": user_id,
            "credits": DEFAULT_CREDITS,
            "total_earned": 0,
            "total_spent": 0,
            "referral_code": _make_referral_code(user_id),
            "referral_count": 0,
            "referred_by": None,
            "created_at": datetime.now(timezone.utc),
        }
        try:
            await credits_col.insert_one(doc)
        except Exception:
            doc = await credits_col.find_one({"user_id": user_id}) or doc
    return doc


def _make_referral_code(user_id: int) -> str:
    return hashlib.md5(f"movie_ref_{user_id}".encode()).hexdigest()[:8].upper()


async def get_credits(user_id: int) -> int:
    doc = await _get_or_create_credits_doc(user_id)
    return doc.get("credits", 0)


async def add_credits(user_id: int, amount: int, reason: str = "") -> int:
    """Add credits to user. Returns new balance."""
    try:
        result = await credits_col.find_one_and_update(
            {"user_id": user_id},
            {
                "$inc": {"credits": amount, "total_earned": max(0, amount)},
                "$setOnInsert": {
                    "referral_code": _make_referral_code(user_id),
                    "referral_count": 0,
                    "referred_by": None,
                    "created_at": datetime.now(timezone.utc),
                },
            },
            upsert=True,
            return_document=True,
        )
        if result:
            new_bal = result.get("credits", 0) + amount
            LOGGER.info(f"Credits +{amount} to user {user_id} [{reason}] → {new_bal}")
            return new_bal
    except Exception as e:
        LOGGER.error(f"add_credits: {e}")
    return await get_credits(user_id)


async def spend_credits(user_id: int, amount: int) -> Tuple[bool, int]:
    """
    Deduct credits. Returns (success, remaining_balance).
    Fails if user has fewer credits than `amount`.
    """
    try:
        result = await credits_col.find_one_and_update(
            {"user_id": user_id, "credits": {"$gte": amount}},
            {"$inc": {"credits": -amount, "total_spent": amount}},
            return_document=True,
        )
        if result:
            remaining = result["credits"] - amount
            return True, remaining
        current = await get_credits(user_id)
        return False, current
    except Exception as e:
        LOGGER.error(f"spend_credits: {e}")
        return False, 0


async def get_credits_doc(user_id: int) -> Dict:
    return await _get_or_create_credits_doc(user_id)


async def process_referral(new_user_id: int, referral_code: str) -> Optional[int]:
    """
    Credit the referrer when a new user joins via their link.
    Returns referrer_user_id or None.
    """
    try:
        referrer = await credits_col.find_one({"referral_code": referral_code})
        if not referrer:
            return None
        referrer_id = referrer["user_id"]
        if referrer_id == new_user_id:
            return None
        # Check new user hasn't been referred before
        new_doc = await _get_or_create_credits_doc(new_user_id)
        if new_doc.get("referred_by"):
            return None
        # Update new user
        await credits_col.update_one(
            {"user_id": new_user_id},
            {"$set": {"referred_by": referrer_id}},
        )
        # Credit referrer
        await credits_col.update_one(
            {"user_id": referrer_id},
            {"$inc": {"referral_count": 1, "credits": CREDITS_PER_REFERRAL,
                      "total_earned": CREDITS_PER_REFERRAL}},
        )
        return referrer_id
    except Exception as e:
        LOGGER.error(f"process_referral: {e}")
        return None


async def get_referral_code(user_id: int) -> str:
    doc = await _get_or_create_credits_doc(user_id)
    return doc.get("referral_code", _make_referral_code(user_id))


# ═══════════════════════════════════════════════════════════════════════════════
# AUTO-CATEGORIZE helper
# ═══════════════════════════════════════════════════════════════════════════════

# Movie-focused keyword → category map
MOVIE_CATEGORY_MAP: Dict[str, List[str]] = {
    "bollywood": [
        "bollywood", "hindi movie", "hindi film", "hindi cinema",
        "yash raj", "dharma", "red chillies", "eros",
        "t-series films", "zee studios",
    ],
    "hollywood": [
        "hollywood", "english movie", "english film", "english cinema",
        "marvel", "dc comics", "pixar", "dreamworks", "universal pictures",
        "warner bros", "paramount", "sony pictures", "a24", "lionsgate",
    ],
    "south_indian": [
        "kollywood", "tollywood", "mollywood", "sandalwood",
        "tamil movie", "telugu movie", "malayalam movie", "kannada movie",
        "tamil film", "telugu film", "malayalam film",
        "sun pictures", "lyca productions",
    ],
    "web_series": [
        "web series", "webseries", "ott series", "netflix series",
        "amazon prime series", "hotstar series", "sonyliv series",
        "mx player series", "zee5 series", "jio cinema series",
        "season 1", "season 2", "season 3", "episode",
    ],
    "anime": [
        "anime", "manga", "dubbed anime", "subbed anime", "japanese animation",
        "shonen", "seinen", "isekai",
    ],
    "documentary": [
        "documentary", "docu", "docuseries", "real story", "based on true events",
        "national geographic", "discovery channel", "history channel",
    ],
    "thriller": ["thriller", "suspense", "mystery", "crime thriller", "psychological thriller"],
    "horror":   ["horror", "scary", "terror", "supernatural horror", "slasher"],
    "action":   ["action", "action movie", "action film", "war film", "military"],
    "comedy":   ["comedy", "funny", "humor", "sitcom", "romcom"],
    "romance":  ["romance", "romantic", "love story", "drama romance"],
    "sci_fi":   ["sci-fi", "science fiction", "space opera", "cyberpunk", "dystopian"],
    "fantasy":  ["fantasy", "magic", "sword and sorcery", "epic fantasy"],
    "animation":["animation", "animated", "cartoon", "pixar", "dreamworks animation"],
}

CATEGORY_PRIORITY: List[str] = [
    "web_series", "anime", "south_indian", "bollywood", "hollywood",
    "documentary", "horror", "sci_fi", "fantasy", "thriller",
    "action", "comedy", "romance", "animation",
]

CATEGORY_LABELS: Dict[str, str] = {
    "bollywood":    "🎬 Bollywood",
    "hollywood":    "🌎 Hollywood",
    "south_indian": "🎭 South Indian",
    "web_series":   "📺 Web Series",
    "anime":        "🇯🇵 Anime",
    "documentary":  "🎥 Documentary",
    "thriller":     "🕵️ Thriller",
    "horror":       "👻 Horror",
    "action":       "💥 Action",
    "comedy":       "😂 Comedy",
    "romance":      "❤️ Romance",
    "sci_fi":       "🚀 Sci-Fi",
    "fantasy":      "🧙 Fantasy",
    "animation":    "🎨 Animation",
    "other":        "🎞️ Other",
}


def auto_categorize(text: str) -> str:
    """Return the best-matching movie category for a filename/caption."""
    text_lower = text.lower()
    for cat in CATEGORY_PRIORITY:
        for kw in MOVIE_CATEGORY_MAP.get(cat, []):
            if kw in text_lower:
                return cat
    return "other"

# ═══════════════════════════════════════════════════════════════════════════════
# SERIES GROUPS  — group all episodes of the same show+season into one post
# ═══════════════════════════════════════════════════════════════════════════════

series_groups_col = _db["movie_series_groups"]


async def ensure_series_indexes():
    try:
        await series_groups_col.create_index([("series_id", 1)], unique=True)
        await series_groups_col.create_index([("show_title", 1), ("season", 1)])
    except Exception as e:
        LOGGER.error(f"series_groups index error: {e}")


def _make_series_id(show_title: str, season: Optional[int]) -> str:
    """Stable key for a show+season combination."""
    clean = re.sub(r'[^a-z0-9]', '', show_title.lower())
    s = str(season) if season else "0"
    return hashlib.md5(f"{clean}_s{s}".encode()).hexdigest()[:14]


async def register_episode(
    file_id: str,
    show_title: str,
    season: Optional[int],
    ep_num: Optional[int],
    ep_end: Optional[int],
    is_combined: bool,
    quality: str,
    source: str,
    platform: str,
    languages: List[str],
) -> str:
    """
    Register one episode into its series group.
    Deduplicates by ep_num — one entry per episode number per series group.
    Returns the series_id.
    """
    series_id = _make_series_id(show_title, season)

    episode_entry = {
        "file_id":    file_id,
        "ep_num":     ep_num,
        "ep_end":     ep_end,
        "is_combined":is_combined,
        "quality":    quality,
        "source":     source,
        "platform":   platform,
        "languages":  languages,
    }

    try:
        # Upsert the group document (create if not exists)
        await series_groups_col.update_one(
            {"series_id": series_id},
            {
                "$setOnInsert": {
                    "series_id":      series_id,
                    "show_title":     show_title,
                    "season":         season,
                    "preview_posted": False,
                    "preview_msg_id": None,
                    "preview_chat_id":None,
                    "created_at":     datetime.now(timezone.utc),
                    "episodes":       [],
                },
                "$set": {"updated_at": datetime.now(timezone.utc)},
            },
            upsert=True,
        )

        # ── Dedup by ep_num: remove any existing entry for the same episode ──
        if ep_num is not None:
            await series_groups_col.update_one(
                {"series_id": series_id},
                {"$pull": {"episodes": {"ep_num": ep_num}}},
            )
        else:
            # For combined/unknown ep, dedup by file_id
            await series_groups_col.update_one(
                {"series_id": series_id},
                {"$pull": {"episodes": {"file_id": file_id}}},
            )

        # Add the new (or updated) entry
        await series_groups_col.update_one(
            {"series_id": series_id},
            {"$push": {"episodes": episode_entry}},
        )

        # Tag the movie_meta doc with this series_id
        await movie_meta_col.update_one(
            {"file_id": file_id},
            {"$set": {"series_id": series_id}},
        )

    except Exception as e:
        LOGGER.error(f"register_episode error: {e}")

    return series_id


async def get_series_group(series_id: str) -> Optional[Dict]:
    try:
        return await series_groups_col.find_one({"series_id": series_id})
    except Exception as e:
        LOGGER.error(f"get_series_group error: {e}")
        return None


async def get_series_by_file(file_id: str) -> Optional[Dict]:
    """Look up a series group given any file_id belonging to it."""
    try:
        meta = await movie_meta_col.find_one({"file_id": file_id}, {"series_id": 1})
        if meta and meta.get("series_id"):
            return await get_series_group(meta["series_id"])
    except Exception as e:
        LOGGER.error(f"get_series_by_file error: {e}")
    return None


async def mark_series_posted(series_id: str, msg_id: int, chat_id: int):
    """Store the channel message ID so later episodes can edit it."""
    try:
        await series_groups_col.update_one(
            {"series_id": series_id},
            {"$set": {
                "preview_posted":  True,
                "preview_msg_id":  msg_id,
                "preview_chat_id": chat_id,
            }},
        )
        # Also mark all episode file_ids as preview_posted
        grp = await get_series_group(series_id)
        if grp:
            fids = [e["file_id"] for e in grp.get("episodes", [])]
            if fids:
                await movie_meta_col.update_many(
                    {"file_id": {"$in": fids}},
                    {"$set": {"preview_posted": True}},
                )
    except Exception as e:
        LOGGER.error(f"mark_series_posted error: {e}")
