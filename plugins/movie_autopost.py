"""
movie_autopost.py — ExplicitExchange-style auto-posting system for movies.

Three subsystems:
  1. /index <channel_link> [<category>] [skip <n>]
       Any user (or admin) crawls a Telegram channel, saves every video/doc
       to the DB, earns credits per file indexed.

  2. Auto-poster background loop
       Picks up to AUTO_POST_DAILY_LIMIT unposted movies per day, fetches
       their poster/thumbnail, and posts a spoiler-style preview card to
       MOVIE_UPDATE_CHANNEL with a "🎬 Get File" button.
       Multi-part movies: one post per group; later parts just update the button.

  3. /autopost [on|off|status]  (admin)
       Toggle the auto-poster without restarting the bot.

All Pyrogram, fully async.
"""

from __future__ import annotations

import asyncio
import io
import math
import re
import time
from datetime import datetime, timezone, timedelta
from typing import Optional

import aiohttp
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait
from pyrogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    Message,
    CallbackQuery,
)

from info import (
    ADMINS, CHANNELS, LOG_CHANNEL,
    MOVIE_UPDATE_CHANNEL,
    PROTECT_CONTENT, AUTO_DELETE_TIME,
    UPDATE_CHANNEL_LNK,
    MULTIPLE_DB,
    BUTTON_MODE,
)
from utils import temp, clean_filename, get_size
from database.ia_filterdb import save_file, Media, Media2, unpack_new_file_id
from database.users_chats_db import db as users_db
from database.movie_db import (
    upsert_movie_meta, get_movie_meta,
    auto_categorize, add_credits,
    get_part_group, register_part_group,
    CREDITS_PER_INDEX, CATEGORY_LABELS,
)
from logging_helper import LOGGER

# ── Config ────────────────────────────────────────────────────────────────────
AUTO_POST_DAILY_LIMIT  = 12          # max posts per day
AUTO_POST_INTERVAL     = 86400 // AUTO_POST_DAILY_LIMIT   # seconds between posts
INDEX_BATCH_SIZE       = 200         # messages per Telegram API call
INDEX_EDIT_EVERY       = 10          # update progress msg every N batches
DEFAULT_POSTER_URL     = "https://te.legra.ph/file/88d845b4f8a024a71465d.jpg"

# ── Global state ──────────────────────────────────────────────────────────────
_autopost_enabled: bool = True
_autopost_task:    Optional[asyncio.Task] = None
_index_lock        = asyncio.Lock()
_cancel_index      = asyncio.Event()

# Pending /index flows: {user_id: {...}}
_pending: dict = {}
_PENDING_TTL = 300


# ═══════════════════════════════════════════════════════════════════════════════
# Progress bar helper
# ═══════════════════════════════════════════════════════════════════════════════

def _bar(pct: float, n: int = 10) -> str:
    filled = int(n * pct / 100)
    return "█" * filled + "░" * (n - filled)


def _htime(s: float) -> str:
    s = int(s)
    if s < 60:   return f"{s}s"
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}h {m}m {s}s" if h else f"{m}m {s}s"


# ═══════════════════════════════════════════════════════════════════════════════
# /index command
# ═══════════════════════════════════════════════════════════════════════════════

_LINK_RE = re.compile(
    r"(?:https?://)?t\.me/(?:c/)?([a-zA-Z0-9_]+|\d+)(?:/(\d+))?(?:/(\d+))?"
)

VALID_CATS = set(CATEGORY_LABELS.keys())


@Client.on_message(filters.command("index") & filters.incoming)
async def cmd_index(client: Client, message: Message):
    args = message.command[1:]

    if not args:
        cat_list = "  ".join(f"`{c}`" for c in sorted(VALID_CATS))
        return await message.reply_text(
            "<b>📦 /index — Batch-index a Telegram channel</b>\n\n"
            "<b>Usage:</b> <code>/index &lt;channel_link&gt; [category]</code>\n\n"
            "<b>Examples:</b>\n"
            "<code>/index https://t.me/mychannel/500</code>\n"
            "<code>/index https://t.me/c/1234567890/800 bollywood</code>\n\n"
            f"<b>Categories (optional):</b>\n{cat_list}\n\n"
            "🎟️ You earn <b>5 credits</b> per file indexed!\n"
            "⚠️ Bot must be a member of the channel."
        )

    link = args[0]
    category = "other"
    skip_to  = 0

    for a in args[1:]:
        al = a.lower()
        if al in VALID_CATS:
            category = al
        elif al.isdigit():
            skip_to = int(al)

    m = _LINK_RE.search(link)
    if not m:
        return await message.reply_text(
            "❌ Invalid link. Use a t.me link, e.g.:\n"
            "<code>https://t.me/channelname/500</code>"
        )

    raw_chat   = m.group(1)
    second_num = m.group(2)
    third_num  = m.group(3)

    topic_id    = None
    last_msg_id = None
    if third_num:
        topic_id    = int(second_num)
        last_msg_id = int(third_num)
    elif second_num:
        last_msg_id = int(second_num)

    if not last_msg_id:
        return await message.reply_text(
            "❌ Please include a message ID in the link, e.g.:\n"
            "<code>https://t.me/channelname/500</code>"
        )

    if _index_lock.locked():
        return await message.reply_text(
            "⏳ An index job is already running. Please wait for it to finish."
        )

    _pending[message.from_user.id] = {
        "raw_chat":    raw_chat,
        "last_msg_id": last_msg_id,
        "topic_id":    topic_id,
        "category":    category,
        "skip_to":     skip_to,
        "ts":          time.monotonic(),
    }

    topic_str = f" (Topic {topic_id})" if topic_id else ""
    skip_str  = f"\n⏭ Skip first: <code>{skip_to}</code>" if skip_to else ""

    btn = InlineKeyboardMarkup([[
        InlineKeyboardButton("▶️ Start", callback_data=f"idx_go:{message.from_user.id}"),
        InlineKeyboardButton("❌ Cancel", callback_data=f"idx_no:{message.from_user.id}"),
    ]])
    await message.reply_text(
        f"<b>📦 Index Configuration</b>\n\n"
        f"📡 Channel: <code>{raw_chat}</code>{topic_str}\n"
        f"📨 Up to message: <code>{last_msg_id}</code>{skip_str}\n"
        f"📂 Category: <code>{category}</code>\n\n"
        "Ready to start?",
        reply_markup=btn,
    )


@Client.on_callback_query(filters.regex(r"^idx_no:(\d+)$"))
async def cb_idx_cancel_confirm(client: Client, query: CallbackQuery):
    uid = int(query.data.split(":")[1])
    if query.from_user.id != uid:
        return await query.answer("Not yours.", show_alert=True)
    _pending.pop(uid, None)
    await query.edit_message_text("❌ Index cancelled.")
    await query.answer()


@Client.on_callback_query(filters.regex(r"^idx_go:(\d+)$"))
async def cb_idx_go(client: Client, query: CallbackQuery):
    uid = int(query.data.split(":")[1])
    if query.from_user.id != uid:
        return await query.answer("Not yours.", show_alert=True)

    data = _pending.pop(uid, None)
    if not data:
        return await query.answer("Session expired. Run /index again.", show_alert=True)

    if _index_lock.locked():
        return await query.edit_message_text("⏳ Another index job is already running.")

    await query.answer("Starting…")
    status_msg = await query.edit_message_text(
        "⏳ <b>Index starting…</b>\n\nResolving channel…",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("🛑 Cancel", callback_data=f"idx_cancel:{uid}")
        ]]),
    )

    asyncio.create_task(_run_index(
        client     = client,
        raw_chat   = data["raw_chat"],
        last_msg_id= data["last_msg_id"],
        topic_id   = data.get("topic_id"),
        category   = data["category"],
        skip_to    = data.get("skip_to", 0),
        indexer_id = uid,
        status_msg = status_msg,
    ))


@Client.on_callback_query(filters.regex(r"^idx_cancel:(\d+)$"))
async def cb_idx_cancel(client: Client, query: CallbackQuery):
    uid = int(query.data.split(":")[1])
    if query.from_user.id != uid and query.from_user.id not in ADMINS:
        return await query.answer("Not yours.", show_alert=True)
    _cancel_index.set()
    await query.answer("🛑 Cancellation requested.", show_alert=True)


# ═══════════════════════════════════════════════════════════════════════════════
# Core batch indexer (Pyrogram)
# ═══════════════════════════════════════════════════════════════════════════════

async def _run_index(
    client:      Client,
    raw_chat:    str,
    last_msg_id: int,
    topic_id:    Optional[int],
    category:    str,
    skip_to:     int,
    indexer_id:  int,
    status_msg:  Message,
) -> None:
    saved = dup = no_media = errors = 0
    start = time.time()
    _cancel_index.clear()

    async def _edit(text: str, with_cancel: bool = True):
        try:
            btn = InlineKeyboardMarkup([[
                InlineKeyboardButton("🛑 Cancel", callback_data=f"idx_cancel:{indexer_id}")
            ]]) if with_cancel else None
            await status_msg.edit_text(text, reply_markup=btn)
        except Exception:
            pass

    # Resolve channel
    try:
        if raw_chat.isdigit():
            chat = await client.get_chat(int(f"-100{raw_chat}"))
        else:
            chat = await client.get_chat(raw_chat)
    except Exception as e:
        return await _edit(
            f"❌ <b>Cannot access channel</b> <code>{raw_chat}</code>\n\n{e}\n\n"
            "Make sure the bot is a member.", with_cancel=False
        )

    total_fetch = last_msg_id - skip_to
    batches     = math.ceil(total_fetch / INDEX_BATCH_SIZE)
    current     = skip_to
    batch_times = []

    await _edit(
        f"📊 <b>Index starting…</b>\n\n"
        f"📡 Channel: <code>{chat.title or raw_chat}</code>\n"
        f"📨 IDs: <code>{skip_to+1}</code> → <code>{last_msg_id}</code>\n"
        f"📦 Batches: <code>{batches}</code>"
    )

    async with _index_lock:
        for batch_num in range(batches):
            if _cancel_index.is_set():
                break

            b_start  = time.time()
            start_id = current + 1
            end_id   = min(current + INDEX_BATCH_SIZE, last_msg_id)
            ids      = list(range(start_id, end_id + 1))
            current += len(ids)

            try:
                messages = await client.get_messages(chat.id, ids)
            except FloodWait as fw:
                await asyncio.sleep(fw.value)
                try:
                    messages = await client.get_messages(chat.id, ids)
                except Exception as e2:
                    errors += len(ids)
                    LOGGER.error(f"index batch fetch retry error: {e2}")
                    continue
            except Exception as e:
                errors += len(ids)
                LOGGER.error(f"index batch fetch error: {e}")
                continue

            if not isinstance(messages, list):
                messages = [messages] if messages else []

            for msg in messages:
                if msg is None or not msg.media:
                    no_media += 1
                    continue

                # topic filter
                if topic_id:
                    rt = getattr(msg, "reply_to_message_id", None)
                    if msg.id != topic_id and rt != topic_id:
                        no_media += 1
                        continue

                for ftype in ("document", "video", "audio"):
                    media_obj = getattr(msg, ftype, None)
                    if media_obj:
                        break
                else:
                    no_media += 1
                    continue

                media_obj.file_type = ftype
                media_obj.caption   = msg.caption

                try:
                    ok, code = await save_file(media_obj)
                    if ok and code == 1:
                        saved += 1
                        # background enrichment + credits
                        try:
                            fid, _ = unpack_new_file_id(media_obj.file_id)
                            from plugins.movie_index import enrich_file
                            asyncio.create_task(enrich_file(
                                file_id       = fid,
                                file_name     = media_obj.file_name or "",
                                file_size     = media_obj.file_size or 0,
                                caption       = (msg.caption.html if msg.caption else "") or "",
                                indexer_user_id = indexer_id,
                            ))
                        except Exception as ee:
                            LOGGER.warning(f"enrich task error: {ee}")
                    elif code == 0:
                        dup += 1
                    else:
                        errors += 1
                except Exception as se:
                    errors += 1
                    LOGGER.error(f"save_file error: {se}")

            batch_times.append(time.time() - b_start)
            if len(batch_times) > 20:
                batch_times.pop(0)

            if (batch_num + 1) % INDEX_EDIT_EVERY == 0 or batch_num == batches - 1:
                elapsed  = time.time() - start
                progress = current - skip_to
                pct      = progress / total_fetch * 100 if total_fetch else 0
                avg      = sum(batch_times) / len(batch_times)
                eta      = ((total_fetch - progress) / INDEX_BATCH_SIZE) * avg

                await _edit(
                    f"📊 <b>Indexing…</b>\n\n"
                    f"{_bar(pct)} <code>{pct:.1f}%</code>\n\n"
                    f"✅ Saved: <code>{saved}</code>\n"
                    f"🔁 Duplicates: <code>{dup}</code>\n"
                    f"📭 No-media: <code>{no_media}</code>\n"
                    f"❌ Errors: <code>{errors}</code>\n"
                    f"⏱ Elapsed: <code>{_htime(elapsed)}</code>\n"
                    f"⏳ ETA: <code>{_htime(eta)}</code>"
                )

            await asyncio.sleep(0.4)

    # Done
    elapsed = time.time() - start
    note    = "  <i>(cancelled)</i>" if _cancel_index.is_set() else ""
    await _edit(
        f"✅ <b>Index complete!{note}</b>\n\n"
        f"✅ Saved: <code>{saved}</code>\n"
        f"🔁 Duplicates: <code>{dup}</code>\n"
        f"📭 No-media: <code>{no_media}</code>\n"
        f"❌ Errors: <code>{errors}</code>\n"
        f"⏱ Time: <code>{_htime(elapsed)}</code>\n\n"
        f"🎟️ Earned <b>{saved * CREDITS_PER_INDEX} credits</b>!",
        with_cancel=False,
    )

    # Notify user in PM if ran from group
    if status_msg.chat.type.name != "PRIVATE":
        try:
            await client.send_message(
                indexer_id,
                f"🎉 <b>Indexing done!</b>\n"
                f"✅ {saved} files saved  •  🎟️ +{saved * CREDITS_PER_INDEX} credits\n"
                f"Time: {_htime(elapsed)}",
            )
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════════════
# Auto-poster loop
# ═══════════════════════════════════════════════════════════════════════════════

async def _fetch_poster_bytes(url: str) -> Optional[bytes]:
    try:
        async with aiohttp.ClientSession() as sess:
            async with sess.get(url, timeout=aiohttp.ClientTimeout(total=15)) as r:
                if r.status == 200:
                    return await r.read()
    except Exception as e:
        LOGGER.warning(f"poster fetch error for {url}: {e}")
    return None


async def _fetch_series_poster(meta: Optional[dict], title: str) -> Optional[bytes]:
    """Try to get a poster: stored URL → imdb_service → None."""
    img_bytes = None
    # 1. Stored poster/backdrop from enrichment
    if meta:
        for url_key in ("poster", "backdrop"):
            url = meta.get(url_key)
            if url:
                img_bytes = await _fetch_poster_bytes(url)
                if img_bytes:
                    return img_bytes
    # 2. Live fetch via imdb_service (OMDb → TMDB → silentxbotz)
    try:
        from services.imdb_service import fetch_poster_url
        year = (meta or {}).get("year")
        url  = await fetch_poster_url(title, year=year, prefer_backdrop=True)
        if url:
            img_bytes = await _fetch_poster_bytes(url)
            if img_bytes:
                return img_bytes
    except Exception as e:
        LOGGER.warning(f"imdb_service poster fetch failed for '{title}': {e}")
    return img_bytes


async def _send_preview(
    client: Client,
    caption: str,
    buttons: InlineKeyboardMarkup,
    img_bytes: Optional[bytes],
):
    """Send a preview photo to MOVIE_UPDATE_CHANNEL. Returns sent message."""
    try:
        if img_bytes:
            buf = io.BytesIO(img_bytes)
            buf.name = "poster.jpg"
            return await client.send_photo(
                chat_id=MOVIE_UPDATE_CHANNEL,
                photo=buf,
                caption=caption,
                reply_markup=buttons,
                parse_mode=ParseMode.HTML,
            )
        return await client.send_photo(
            chat_id=MOVIE_UPDATE_CHANNEL,
            photo=DEFAULT_POSTER_URL,
            caption=caption,
            reply_markup=buttons,
            parse_mode=ParseMode.HTML,
        )
    except Exception as e:
        LOGGER.error(f"_send_preview error: {e}")
        return None


async def _build_series_caption_buttons(
    series_grp: dict,
    meta: Optional[dict],
    client: Client,
) -> tuple:
    """
    Build caption + inline buttons (or text links) for a series group post.

    Button mode  (BUTTON_MODE=True):
        Caption = show title + tech info + IMDB data
        Buttons = one per episode: [▶️ Episode 1 · 720p]

    Text mode  (BUTTON_MODE=False):
        Caption = show title + tech info + IMDB data +
                  numbered list of clickable episode links
        Buttons = empty (just a single "📥 Get All" button)
    """
    from info import BUTTON_MODE
    from services.imdb_service import fetch_media_info

    show_title = series_grp.get("show_title", "Unknown")
    season     = series_grp.get("season")
    episodes   = sorted(
        series_grp.get("episodes", []),
        key=lambda e: (e.get("ep_num") or 0)
    )

    # ── Live IMDB fetch ───────────────────────────────────────────────────────
    live = meta
    if not live or not live.get("rating"):
        try:
            live = await fetch_media_info(show_title, year=None) or meta
        except Exception:
            live = meta

    # ── Caption header ────────────────────────────────────────────────────────
    title_line = f"<b>📺 {show_title}</b>"
    if season:
        title_line += f"  —  Season {season}"

    qualities = list(dict.fromkeys(e.get("quality") or "" for e in episodes if e.get("quality")))
    platforms = list(dict.fromkeys(
        " ".join(filter(None, [e.get("platform"), e.get("source")])).strip()
        for e in episodes
    ))
    langs_list = list(dict.fromkeys(
        " + ".join(e.get("languages") or []) for e in episodes if e.get("languages")
    ))

    tech = []
    if qualities:    tech.append(" / ".join(qualities[:3]))
    if platforms and platforms[0]: tech.append(platforms[0])
    if langs_list and langs_list[0]: tech.append(langs_list[0])

    ep_nums  = [e.get("ep_num") for e in episodes if e.get("ep_num") is not None]
    ep_range = ""
    if ep_nums:
        mn, mx = min(ep_nums), max(ep_nums)
        ep_range = f"Episodes {mn}–{mx}" if mn != mx else f"Episode {mn}"
        ep_range += f"  ({len(episodes)} file{'s' if len(episodes)>1 else ''})"

    caption_lines = [title_line]
    if ep_range:
        caption_lines.append(f"📺 {ep_range}")
    if tech:
        caption_lines.append("🎞 " + " | ".join(tech))

    # IMDB metadata
    if live:
        rating = live.get("rating", "")
        votes  = live.get("votes",  "")
        genres = live.get("genres", [])
        if genres and isinstance(genres[0], dict):
            genres = [g.get("name", "") for g in genres]
        director = live.get("director", "")
        imdb_url = live.get("imdb_url", "")
        overview = (live.get("plot") or live.get("overview") or "")[:180]

        if rating and rating not in ("N/A", "0.0", "0"):
            r_line = f"⭐ IMDb: <b>{rating}</b>/10"
            if votes and votes not in ("N/A", "0"):
                r_line += f"  <i>({votes} votes)</i>"
            if imdb_url:
                r_line += f'  <a href="{imdb_url}">↗</a>'
            caption_lines.append(r_line)
        if genres:
            caption_lines.append("🎭 " + ", ".join(str(g) for g in genres[:4]))
        if director and director != "N/A":
            caption_lines.append(f"🎬 Director: {director}")
        if overview:
            caption_lines.append(f"\n<i>{overview}…</i>")

    # ── TEXT MODE: append numbered episode links to caption ───────────────────
    if not BUTTON_MODE:
        caption_lines.append("")   # blank line before list
        for i, ep in enumerate(episodes, start=1):
            fid      = ep.get("file_id", "")
            ep_num   = ep.get("ep_num")
            ep_end   = ep.get("ep_end")
            combined = ep.get("is_combined", False)
            quality  = ep.get("quality", "")

            if combined:
                if ep_num and ep_end and ep_end != ep_num:
                    ep_label = f"E{ep_num:02d}–E{ep_end:02d} [All]"
                else:
                    ep_label = "All Episodes"
            elif ep_num is not None:
                ep_label = f"Episode {ep_num}"
                if ep_end and ep_end != ep_num:
                    ep_label = f"Episode {ep_num}–{ep_end}"
            else:
                ep_label = f"File {i}"

            size_label = f"{quality}" if quality else ""
            line = (
                f"<b>{i}. <a href='https://t.me/{temp.U_NAME}?start=file_0_{fid}'>"
                f"{ep_label}{' · ' + size_label if size_label else ''}"
                f"</a></b>"
            )
            caption_lines.append(line)

        caption  = "\n".join(caption_lines)
        # single utility button in text mode
        buttons  = InlineKeyboardMarkup([[
            InlineKeyboardButton("📥 Get All Episodes", callback_data=f"getgrp:{series_grp.get('series_id','')}")
        ]])
        return caption, buttons

    # ── BUTTON MODE: one inline button per episode ────────────────────────────
    caption = "\n".join(caption_lines)
    rows = []
    for ep in episodes:
        fid      = ep.get("file_id", "")
        ep_num   = ep.get("ep_num")
        ep_end   = ep.get("ep_end")
        combined = ep.get("is_combined", False)
        quality  = ep.get("quality", "")

        if combined:
            if ep_num and ep_end and ep_end != ep_num:
                label = f"📦 E{ep_num:02d}–E{ep_end:02d} All · {quality}"
            else:
                label = f"📦 Combined · {quality}"
        elif ep_num is not None:
            label = f"▶️ Episode {ep_num}"
            if ep_end and ep_end != ep_num:
                label = f"▶️ Episode {ep_num}–{ep_end}"
            if quality:
                label += f" · {quality}"
        else:
            label = f"▶️ Get · {quality}" if quality else "▶️ Get File"

        rows.append([InlineKeyboardButton(
            label[:60],
            url=f"https://t.me/{temp.U_NAME}?start=file_0_{fid}",
        )])

    buttons = InlineKeyboardMarkup(rows) if rows else InlineKeyboardMarkup([[
        InlineKeyboardButton("▶️ Get Files", url=f"https://t.me/{temp.U_NAME}")
    ]])
    return caption, buttons


async def _build_movie_caption_buttons(
    meta: Optional[dict],
    file_id: str,
    file_name: str,
) -> tuple:
    """
    Caption + button(s) for a standalone movie.

    Button mode: single [🎬 Get File] inline button
    Text mode:   file link embedded in caption, no get-file button
    """
    from info import BUTTON_MODE

    caption = await _build_preview_caption(meta, file_name)
    grp_id  = (meta or {}).get("part_group_id")

    if not BUTTON_MODE:
        # Append a clickable text link in the caption itself
        link = f"https://t.me/{temp.U_NAME}?start=file_0_{file_id}"
        if grp_id:
            # part groups use callback, not URL deep link
            pass
        else:
            title = (meta or {}).get("title") or clean_filename(file_name)
            caption += f"\n\n<b>📥 <a href='{link}'>{title}</a></b>"

        if grp_id:
            btn = InlineKeyboardMarkup([[
                InlineKeyboardButton("📦 Get All Parts", callback_data=f"getgrp:{grp_id}")
            ]])
        else:
            btn = InlineKeyboardMarkup([[
                InlineKeyboardButton("📥 Get File", url=link)
            ]])
    else:
        if grp_id:
            btn = InlineKeyboardMarkup([[
                InlineKeyboardButton("📦 Get All Parts", callback_data=f"getgrp:{grp_id}")
            ]])
        else:
            btn = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "🎬 Get File",
                    url=f"https://t.me/{temp.U_NAME}?start=file_0_{file_id}",
                )
            ]])
    return caption, btn


async def _build_preview_caption(meta: Optional[dict], file_name: str) -> str:
    from file_parser import parse_file

    parsed = parse_file(f"{file_name} "
                        f"{meta.get('quality','') or ''} "
                        f"{meta.get('source','') or ''}" if meta else file_name)

    # Prefer stored fields, fall back to freshly parsed
    title    = (meta or {}).get("title") or parsed.clean_title or clean_filename(file_name)
    year     = (meta or {}).get("year")  or parsed.year or ""
    quality  = (meta or {}).get("quality")  or parsed.quality  or ""
    source   = (meta or {}).get("source")   or parsed.source   or ""
    platform = (meta or {}).get("platform") or parsed.platform or ""
    codec    = (meta or {}).get("codec")    or parsed.codec    or ""
    hdr      = (meta or {}).get("hdr")      or parsed.hdr      or ""
    langs    = (meta or {}).get("languages") or parsed.languages or []
    is_multi = (meta or {}).get("is_multi",   parsed.is_multi)
    has_esub = (meta or {}).get("has_esub",   parsed.has_esub)
    season   = (meta or {}).get("season")   or parsed.season
    ep_start = (meta or {}).get("ep_start") or parsed.ep_start
    ep_end   = (meta or {}).get("ep_end")   or parsed.ep_end
    combined = (meta or {}).get("is_combined", parsed.is_combined)

    rating   = (meta or {}).get("rating", "")
    genres   = ", ".join(((meta or {}).get("genres") or [])[:3])
    director = (meta or {}).get("director", "")
    overview = ((meta or {}).get("overview") or "")[:200]

    # ── Build lines ──────────────────────────────────────────────────────────
    title_line = f"<b>🎬 {title}</b>"
    if year:
        title_line += f"  <code>({year})</code>"

    lines = [title_line]

    # Series info line
    series_parts = []
    if season:
        series_parts.append(f"Season {season}")
    if combined:
        if ep_start and ep_end and ep_end != ep_start:
            series_parts.append(f"Combined (E{int(ep_start):02d}–E{int(ep_end):02d})")
        else:
            series_parts.append("Combined")
    elif ep_start:
        ep_str = f"Episode {ep_start}"
        if ep_end and ep_end != ep_start:
            ep_str = f"Episode {ep_start}–{ep_end}"
        series_parts.append(ep_str)
    if series_parts:
        lines.append("📺 " + " | ".join(series_parts))

    # Tech info line
    tech_parts = []
    if quality:
        tech_parts.append(quality)
    plat_src = " ".join(filter(None, [platform, source]))
    if plat_src:
        tech_parts.append(plat_src)
    if is_multi:
        tech_parts.append("Multi Audio")
    elif langs:
        tech_parts.append(" + ".join(langs[:3]))
    extras = " ".join(filter(None, [hdr, codec]))
async def _build_preview_caption(meta: Optional[dict], file_name: str) -> str:
    from file_parser import parse_file
    from services.imdb_service import fetch_media_info

    parsed   = parse_file(file_name)
    title    = (meta or {}).get("title") or parsed.clean_title or clean_filename(file_name)
    year     = (meta or {}).get("year")  or parsed.year or ""
    quality  = (meta or {}).get("quality")  or parsed.quality  or ""
    source   = (meta or {}).get("source")   or parsed.source   or ""
    platform = (meta or {}).get("platform") or parsed.platform or ""
    codec    = (meta or {}).get("codec")    or parsed.codec    or ""
    hdr      = (meta or {}).get("hdr")      or parsed.hdr      or ""
    langs    = (meta or {}).get("languages") or parsed.languages or []
    is_multi = (meta or {}).get("is_multi",   parsed.is_multi)
    has_esub = (meta or {}).get("has_esub",   parsed.has_esub)
    season   = (meta or {}).get("season")   or parsed.season
    ep_start = (meta or {}).get("ep_start") or parsed.ep_start
    ep_end   = (meta or {}).get("ep_end")   or parsed.ep_end
    combined = (meta or {}).get("is_combined", parsed.is_combined)

    # Live fetch via imdb_service if cached metadata is missing/stale
    info = meta
    if not info or not info.get("rating"):
        try:
            info = await fetch_media_info(title, year=year or None) or meta
        except Exception:
            info = meta

    rating   = (info or {}).get("rating",   "")
    votes    = (info or {}).get("votes",    "")
    genres   = (info or {}).get("genres",   [])
    if genres and isinstance(genres[0], dict):
        genres = [g.get("name", "") for g in genres]
    director = (info or {}).get("director", "")
    overview = ((info or {}).get("plot") or (info or {}).get("overview") or "")[:220]
    imdb_id  = (info or {}).get("imdb_id",  "")
    imdb_url = (info or {}).get("imdb_url") or (f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else "")
    media_type = (info or {}).get("type",   "")

    icon = "📺" if (media_type == "series" or season) else "🎬"
    title_line = f"<b>{icon} {title}</b>"
    if year:
        title_line += f"  <code>({year})</code>"
    lines = [title_line]

    # Series line
    series_parts = []
    if season:
        series_parts.append(f"Season {season}")
    if combined:
        if ep_start and ep_end and ep_end != ep_start:
            series_parts.append(f"Combined (E{int(ep_start):02d}–E{int(ep_end):02d})")
        else:
            series_parts.append("Combined")
    elif ep_start:
        ep_str = f"Episode {ep_start}"
        if ep_end and ep_end != ep_start:
            ep_str = f"Episode {ep_start}–{ep_end}"
        series_parts.append(ep_str)
    if series_parts:
        lines.append("📺 " + " | ".join(series_parts))

    # Tech line
    tech = []
    if quality:
        tech.append(quality)
    plat_src = " ".join(filter(None, [platform, source]))
    if plat_src:
        tech.append(plat_src)
    if is_multi:
        tech.append("Multi Audio")
    elif langs:
        tech.append(" + ".join(langs[:3]))
    extras = " ".join(filter(None, [hdr, codec]))
    if extras:
        tech.append(extras)
    if has_esub:
        tech.append("ESub")
    if tech:
        lines.append("🎞 " + " | ".join(tech))

    # Metadata
    if rating and rating not in ("N/A", "0.0", "0"):
        r_line = f"⭐ IMDb: <b>{rating}</b>/10"
        if votes and votes not in ("N/A", "0"):
            r_line += f"  <i>({votes} votes)</i>"
        if imdb_url:
            r_line += f'  <a href="{imdb_url}">↗</a>'
        lines.append(r_line)
    if genres:
        lines.append("🎭 " + ", ".join(str(g) for g in genres[:4]))
    if director and director != "N/A":
        lines.append(f"🎬 Director: {director}")
    if overview:
        lines.append(f"\n<i>{overview}…</i>")

    return "\n".join(lines)


async def _post_one_preview(client: Client, file_id: str, file_name: str, chat_id: int) -> bool:
    """
    Post a preview card for a file.
    - Series files (has season/episode): group ALL known episodes into ONE post.
      If a post already exists for that series+season, EDIT it to add the new episode.
    - Movies / combined packs: single post as before.
    Returns True on success.
    """
    try:
        from database.movie_db import (
            get_series_by_file, mark_series_posted,
            series_groups_col, movie_meta_col,
        )

        meta = await get_movie_meta(file_id)
        series_grp = await get_series_by_file(file_id)

        # ── SERIES: group all episodes ────────────────────────────────────────
        if series_grp:
            series_id = series_grp["series_id"]
            episodes  = sorted(
                series_grp.get("episodes", []),
                key=lambda e: (e.get("ep_num") or 0)
            )
            if not episodes:
                return False

            show_title = series_grp.get("show_title", clean_filename(file_name))
            season     = series_grp.get("season")
            prev_msg_id  = series_grp.get("preview_msg_id")
            prev_chat_id = series_grp.get("preview_chat_id")

            caption, buttons = await _build_series_caption_buttons(
                series_grp, meta, client
            )

            # ── Already posted → EDIT the existing message ───────────────────
            if series_grp.get("preview_posted") and prev_msg_id and prev_chat_id:
                try:
                    await client.edit_message_caption(
                        chat_id    = prev_chat_id,
                        message_id = prev_msg_id,
                        caption    = caption,
                        reply_markup = buttons,
                        parse_mode = ParseMode.HTML,
                    )
                    LOGGER.info(f"Edited series post {prev_msg_id} for {show_title}")
                    # Mark this specific episode as posted
                    await movie_meta_col.update_one(
                        {"file_id": file_id},
                        {"$set": {"preview_posted": True}},
                    )
                    return True
                except Exception as e:
                    LOGGER.warning(f"Series post edit failed: {e} — will repost")

            # ── First post for this series ────────────────────────────────────
            img_bytes = await _fetch_series_poster(meta, show_title)
            sent = await _send_preview(client, caption, buttons, img_bytes)
            if sent:
                await mark_series_posted(series_id, sent.id, MOVIE_UPDATE_CHANNEL)
                LOGGER.info(f"Series post created for {show_title} S{season} (msg {sent.id})")
                return True
            return False

        # ── MOVIE / COMBINED: single post ─────────────────────────────────────
        if meta and meta.get("preview_posted"):
            return True  # already posted, skip

        caption, buttons = await _build_movie_caption_buttons(meta, file_id, file_name)
        img_bytes = await _fetch_series_poster(meta, clean_filename(file_name))
        sent = await _send_preview(client, caption, buttons, img_bytes)
        if sent:
            await upsert_movie_meta(file_id, {"preview_posted": True})
            return True
        return False

    except FloodWait as fw:
        LOGGER.warning(f"auto-poster FloodWait {fw.value}s")
        await asyncio.sleep(fw.value)
        return False
    except Exception as e:
        LOGGER.error(f"_post_one_preview error: {e}")
        return False


async def _auto_poster_loop(client: Client) -> None:
    """
    Daily auto-poster:
    - Spreads AUTO_POST_DAILY_LIMIT posts evenly through the day.
    - Resets counter at UTC midnight.
    - Picks oldest un-posted videos from the Media DB.
    - Skips files that have no movie_meta or where preview_posted=True.
    """
    LOGGER.info("Auto-poster loop started.")
    posts_today  = 0
    current_day  = datetime.now(timezone.utc).day
    interval     = AUTO_POST_INTERVAL

    while True:
        try:
            if not _autopost_enabled:
                await asyncio.sleep(30)
                continue

            # Reset counter at midnight UTC
            now = datetime.now(timezone.utc)
            if now.day != current_day:
                LOGGER.info(f"Auto-poster: new day, reset ({posts_today} posted yesterday)")
                posts_today  = 0
                current_day  = now.day

            if posts_today >= AUTO_POST_DAILY_LIMIT:
                secs_left = 86400 - now.hour * 3600 - now.minute * 60 - now.second
                LOGGER.info(f"Auto-poster: daily limit hit ({posts_today}), sleeping {secs_left}s")
                await asyncio.sleep(max(60, secs_left))
                continue

            # Find next unposted video from movie_meta
            from database.movie_db import movie_meta_col, series_groups_col

            unposted_series = None  # track for failure handling below

            # Prefer: series groups with unposted episodes first, then standalone movies
            # Try an unposted series group first
            unposted_series = await series_groups_col.find_one(
                {"preview_posted": {"$ne": True}},
                sort=[("created_at", 1)],
            )
            if unposted_series:
                # pick the first episode file_id from this series group
                eps = unposted_series.get("episodes", [])
                if eps:
                    file_id   = eps[0]["file_id"]
                    file_name = (await movie_meta_col.find_one({"file_id": file_id}) or {}).get("file_name", "")
                else:
                    # empty group — mark posted and skip
                    await series_groups_col.update_one(
                        {"series_id": unposted_series["series_id"]},
                        {"$set": {"preview_posted": True}},
                    )
                    await asyncio.sleep(2)
                    continue
            else:
                # No unposted series — look for standalone (non-series) movies
                doc = await movie_meta_col.find_one(
                    {
                        "preview_posted": {"$ne": True},
                        "series_id": {"$exists": False},
                    },
                    sort=[("updated_at", 1)],
                )
                if not doc:
                    # Absolute fallback: any unposted file
                    doc = await movie_meta_col.find_one(
                        {"preview_posted": {"$ne": True}},
                        sort=[("updated_at", 1)],
                    )
                if not doc:
                    await asyncio.sleep(600)
                    continue
                file_id   = doc["file_id"]
                file_name = doc.get("file_name", "")

            LOGGER.info(f"Auto-poster: posting {file_id} ({file_name[:40]})")

            # Use any chat_id from settings as deep-link context
            # (users click "Get File" which opens the bot PM)
            success = await _post_one_preview(client, file_id, file_name, chat_id=0)

            if success:
                posts_today += 1
                LOGGER.info(f"Auto-poster: posted {posts_today}/{AUTO_POST_DAILY_LIMIT} today")
                await asyncio.sleep(interval)
            else:
                # Mark as posted to avoid looping on failures
                await upsert_movie_meta(file_id, {"preview_posted": True})
                # If it was a series, mark the whole group
                if unposted_series:
                    await series_groups_col.update_one(
                        {"series_id": unposted_series["series_id"]},
                        {"$set": {"preview_posted": True}},
                    )
                await asyncio.sleep(5)

        except asyncio.CancelledError:
            LOGGER.info("Auto-poster loop cancelled.")
            break
        except Exception as e:
            LOGGER.error(f"auto-poster loop error: {e}")
            await asyncio.sleep(60)


def start_auto_poster(client: Client) -> asyncio.Task:
    global _autopost_task
    if _autopost_task is None or _autopost_task.done():
        _autopost_task = asyncio.create_task(_auto_poster_loop(client))
        LOGGER.info("Auto-poster background task started.")
    return _autopost_task


def stop_auto_poster() -> None:
    global _autopost_task
    if _autopost_task and not _autopost_task.done():
        _autopost_task.cancel()
        LOGGER.info("Auto-poster background task stopped.")


# ═══════════════════════════════════════════════════════════════════════════════
# /autopost  (admin toggle)
# ═══════════════════════════════════════════════════════════════════════════════

@Client.on_message(filters.command("autopost") & filters.user(ADMINS))
async def cmd_autopost(client: Client, message: Message):
    global _autopost_enabled
    args = message.command[1:]

    if not args:
        state   = "✅ ON" if _autopost_enabled else "❌ OFF"
        running = "running" if (_autopost_task and not _autopost_task.done()) else "not running"
        mode    = "buttons" if BUTTON_MODE else "text"
        return await message.reply_text(
            f"<b>📡 Auto-Poster Status</b>\n\n"
            f"State: <b>{state}</b>\n"
            f"Task: <code>{running}</code>\n"
            f"Mode: <code>{mode}</code>\n"
            f"Daily limit: <code>{AUTO_POST_DAILY_LIMIT}</code> posts/day\n"
            f"Interval: <code>{_htime(AUTO_POST_INTERVAL)}</code> between posts\n\n"
            "<b>Commands:</b>\n"
            "/autopost on — enable\n"
            "/autopost off — disable\n"
            "/autopost mode buttons — inline buttons per episode\n"
            "/autopost mode text — numbered links in caption\n"
            "/autopost dedup — remove duplicate episodes from series groups\n"
            "/autopost reset — clear all preview_posted flags\n"
            "/autopost now — force-post one preview immediately"
        )

    cmd = args[0].lower()

    if cmd == "on":
        _autopost_enabled = True
        start_auto_poster(client)
        await message.reply_text("✅ Auto-poster <b>enabled</b>.")

    elif cmd == "off":
        _autopost_enabled = False
        await message.reply_text("❌ Auto-poster <b>disabled</b>.")

    elif cmd == "reset":
        from database.movie_db import movie_meta_col, series_groups_col
        result = await movie_meta_col.update_many(
            {"preview_posted": True},
            {"$set": {"preview_posted": False}},
        )
        await series_groups_col.update_many(
            {"preview_posted": True},
            {"$set": {"preview_posted": False, "preview_msg_id": None}},
        )
        await message.reply_text(
            f"♻️ Reset <code>{result.modified_count}</code> preview_posted flags.\n"
            "All videos will be re-posted on next auto-poster cycle."
        )

    elif cmd == "dedup":
        # Remove duplicate episode entries from all series groups
        from database.movie_db import series_groups_col
        msg = await message.reply_text("⏳ Deduplicating series groups…")
        fixed = 0
        async for grp in series_groups_col.find({}):
            episodes = grp.get("episodes", [])
            seen_ep: dict = {}
            deduped = []
            for ep in episodes:
                key = ep.get("ep_num") if ep.get("ep_num") is not None else ep.get("file_id")
                if key not in seen_ep:
                    seen_ep[key] = True
                    deduped.append(ep)
            if len(deduped) < len(episodes):
                await series_groups_col.update_one(
                    {"series_id": grp["series_id"]},
                    {"$set": {"episodes": deduped, "preview_posted": False}},
                )
                fixed += 1
        await msg.edit_text(
            f"✅ Dedup complete.\n"
            f"Fixed <code>{fixed}</code> series groups.\n"
            f"Use /autopost reset then /autopost now to repost."
        )

    elif cmd == "now":
        # Force-post one preview right now
        from database.movie_db import movie_meta_col
        doc = await movie_meta_col.find_one({"preview_posted": {"$ne": True}}, sort=[("updated_at", 1)])
        if not doc:
            return await message.reply_text("Nothing left to post.")
        await message.reply_text(f"⏳ Posting <code>{doc['file_id']}</code>…")
        ok = await _post_one_preview(client, doc["file_id"], doc.get("file_name", ""), chat_id=0)
        await message.reply_text("✅ Posted!" if ok else "❌ Failed — check logs.")

    elif cmd == "mode":
        # Toggle or show button/text mode for channel posts
        import info as _info
        sub = args[1].lower() if len(args) > 1 else ""
        if sub == "buttons":
            _info.BUTTON_MODE = True
            await message.reply_text("✅ Channel posts now use <b>button mode</b> (one button per episode).")
        elif sub == "text":
            _info.BUTTON_MODE = False
            await message.reply_text("✅ Channel posts now use <b>text mode</b> (numbered links in caption).")
        else:
            import info as _info2
            current = "buttons" if _info2.BUTTON_MODE else "text"
            await message.reply_text(
                f"<b>Current channel post mode: <code>{current}</code></b>\n\n"
                "/autopost mode buttons — inline button per episode\n"
                "/autopost mode text — numbered text links in caption"
            )

    else:
        await message.reply_text("Unknown subcommand. Use: on / off / reset / now")


# ═══════════════════════════════════════════════════════════════════════════════
# /backfill — enrich all existing DB files (one-time admin command)
# ═══════════════════════════════════════════════════════════════════════════════

@Client.on_message(filters.command("backfill") & filters.user(ADMINS))
async def cmd_backfill(client: Client, message: Message):
    """
    Re-run enrichment on all files already in the Media DB.
    This populates movie_meta, series_groups, and part_groups
    for files indexed before the new pipeline was active.

    Usage:  /backfill          — process all files
            /backfill 500      — process only the first 500
    """
    args   = message.command[1:]
    limit  = int(args[0]) if args and args[0].isdigit() else 0

    status = await message.reply_text("⏳ <b>Backfill starting…</b>\nFetching files from DB…")

    try:
        from database.ia_filterdb import Media, Media2, unpack_new_file_id
        from plugins.movie_index import enrich_file

        processed = skipped = errors = 0

        async def _process_collection(col_class, max_docs):
            nonlocal processed, skipped, errors
            cursor = col_class.find({})
            async for doc in cursor:
                if max_docs and processed >= max_docs:
                    return
                try:
                    fid_raw = doc.file_id if hasattr(doc, 'file_id') else doc.get('_id', '')
                    fname   = doc.file_name if hasattr(doc, 'file_name') else doc.get('file_name', '')
                    fsize   = doc.file_size if hasattr(doc, 'file_size') else doc.get('file_size', 0)
                    cap_raw = doc.caption if hasattr(doc, 'caption') else doc.get('caption', '')
                    caption = cap_raw or ''

                    # unpack to canonical file_id
                    try:
                        file_id, _ = unpack_new_file_id(str(fid_raw))
                    except Exception:
                        file_id = str(fid_raw)

                    await enrich_file(
                        file_id         = file_id,
                        file_name       = fname or '',
                        file_size       = fsize or 0,
                        caption         = caption,
                        indexer_user_id = None,
                    )
                    processed += 1

                    if processed % 50 == 0:
                        await status.edit_text(
                            f"⏳ <b>Backfill running…</b>\n"
                            f"✅ Processed: <code>{processed}</code>\n"
                            f"❌ Errors: <code>{errors}</code>"
                        )
                    await asyncio.sleep(0.05)   # avoid hammering TMDB

                except Exception as e:
                    errors += 1
                    LOGGER.error(f"backfill error on {fid_raw}: {e}")

        await _process_collection(Media, limit)
        if MULTIPLE_DB and (not limit or processed < limit):
            remaining = (limit - processed) if limit else 0
            await _process_collection(Media2, remaining)

        await status.edit_text(
            f"✅ <b>Backfill complete!</b>\n\n"
            f"✅ Enriched: <code>{processed}</code>\n"
            f"❌ Errors: <code>{errors}</code>\n\n"
            f"Series groups and metadata are now populated.\n"
            f"Use /autopost now to post the first preview."
        )

    except Exception as e:
        await status.edit_text(f"❌ Backfill failed: <code>{e}</code>")
        LOGGER.error(f"backfill command error: {e}")


# ═══════════════════════════════════════════════════════════════════════════════
# /dedup_db — scan existing DB and remove duplicate files (admin only)
# ═══════════════════════════════════════════════════════════════════════════════

@Client.on_message(filters.command("dedup_db") & filters.user(ADMINS))
async def cmd_dedup_db(client: Client, message: Message):
    """
    Scan the entire Media DB and remove duplicate files.
    Duplicates are detected by:
      • content_hash (same normalised filename + file_size)
      • sem_key (same show + season + episode + quality)
    The FIRST occurrence of each hash is kept; subsequent ones are deleted.

    Usage:  /dedup_db          — scan all files
            /dedup_db dry      — count only, don't delete
    """
    dry = len(message.command) > 1 and message.command[1].lower() == "dry"
    mode_str = "DRY RUN" if dry else "DELETING"
    status = await message.reply_text(
        f"⏳ <b>Dedup scan starting ({mode_str})…</b>\nThis may take a while for large DBs."
    )

    from database.ia_filterdb import (
        Media, Media2, MULTIPLE_DB,
        _make_content_hash, _make_semantic_key, unpack_new_file_id,
    )

    seen_content: dict = {}   # content_hash → file_id
    seen_sem:     dict = {}   # sem_key      → file_id
    to_delete_primary:   list = []
    to_delete_secondary: list = []
    scanned = 0

    async def _scan(col_class, delete_list):
        nonlocal scanned
        projection = {"_id": 1, "file_name": 1, "file_size": 1, "caption": 1,
                      "content_hash": 1, "sem_key": 1}
        async for doc in col_class.collection.find({}, projection):
            scanned += 1
            fid       = str(doc.get("_id", ""))
            fname     = doc.get("file_name", "")
            fsize     = doc.get("file_size", 0)
            caption   = doc.get("caption", "") or ""

            ch  = doc.get("content_hash") or _make_content_hash(fname, fsize)
            sk  = doc.get("sem_key")      or _make_semantic_key(fname, caption)

            is_dup = False
            if ch and ch in seen_content:
                is_dup = True
            elif ch:
                seen_content[ch] = fid

            if not is_dup and sk and sk in seen_sem:
                is_dup = True
            elif sk and not is_dup:
                seen_sem[sk] = fid

            if is_dup:
                delete_list.append(fid)

            if scanned % 200 == 0:
                await status.edit_text(
                    f"⏳ Scanned: <code>{scanned}</code> | "
                    f"Duplicates found: <code>{len(to_delete_primary)+len(to_delete_secondary)}</code>"
                )

    await _scan(Media, to_delete_primary)
    if MULTIPLE_DB:
        await _scan(Media2, to_delete_secondary)

    total_dups = len(to_delete_primary) + len(to_delete_secondary)

    if dry:
        await status.edit_text(
            f"🔍 <b>Dry run complete</b>\n\n"
            f"Scanned: <code>{scanned}</code> files\n"
            f"Duplicates found: <code>{total_dups}</code>\n\n"
            f"Run <code>/dedup_db</code> (without 'dry') to delete them."
        )
        return

    # Delete
    deleted = 0
    if to_delete_primary:
        result = await Media.collection.delete_many({"_id": {"$in": to_delete_primary}})
        deleted += result.deleted_count
    if to_delete_secondary and MULTIPLE_DB:
        result = await Media2.collection.delete_many({"_id": {"$in": to_delete_secondary}})
        deleted += result.deleted_count

    await status.edit_text(
        f"✅ <b>Dedup complete!</b>\n\n"
        f"Scanned: <code>{scanned}</code> files\n"
        f"Deleted: <code>{deleted}</code> duplicates\n\n"
        f"The DB is now clean. All future indexing uses 3-layer dedup."
    )
