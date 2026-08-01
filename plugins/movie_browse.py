"""
movie_browse.py — ExplicitExchange-style movie browsing for Auto-Filter-Bot.

Features ported from ExplicitExchange (adapted for movies, Pyrogram):
  • Category browse menu (Bollywood, Hollywood, South Indian, Anime, …)
  • Tag-based discovery
  • Genre / Director / Actor browsing
  • Part-group support (multi-part movies)
  • Credit system: /credits, /refer, earn by indexing files
  • Referral rewards → premium

All handlers use Pyrogram Client decorators.
"""

from __future__ import annotations

import math
import asyncio
import re
from typing import Optional

from pyrogram import Client, filters, enums
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from pyrogram.errors import MessageNotModified

from info import ADMINS, GRP_LNK, OWNER_LNK
from utils import temp, get_size, clean_filename, delete_after_delay
from database.ia_filterdb import get_search_results, get_file_details
from database.users_chats_db import db as users_db
from database.movie_db import (
    get_credits, add_credits, spend_credits, get_credits_doc,
    get_referral_code, process_referral,
    search_by_tag, search_by_genre, search_by_director, search_by_cast,
    search_by_category, get_popular_tags, get_popular_genres,
    get_part_group, get_files_in_group,
    CATEGORY_LABELS, CREDITS_PER_INDEX,
)
from logging_helper import LOGGER

PAGE_SIZE = 8   # results per browse page


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _encode(value: str) -> str:
    """URL-safe encoding for callback data values."""
    return value.replace(":", "%3A").replace("#", "%23").replace(" ", "+")


def _decode(value: str) -> str:
    return value.replace("%3A", ":").replace("%23", "#").replace("+", " ")


async def _build_browse_menu() -> InlineKeyboardMarkup:
    """Build the category browse inline keyboard."""
    popular_tags = await get_popular_tags(6)
    popular_genres = await get_popular_genres(6)

    rows = []

    # ── Static categories ─────────────────────────────────────────────────────
    cats = list(CATEGORY_LABELS.items())
    for i in range(0, len(cats) - 1, 2):
        k1, lbl1 = cats[i]
        k2, lbl2 = cats[i + 1] if i + 1 < len(cats) else (None, None)
        row = [InlineKeyboardButton(lbl1, callback_data=f"brcat:{k1}:0")]
        if k2:
            row.append(InlineKeyboardButton(lbl2, callback_data=f"brcat:{k2}:0"))
        rows.append(row)

    # ── Popular genres ─────────────────────────────────────────────────────────
    if popular_genres:
        rows.append([InlineKeyboardButton("── Popular Genres ──", callback_data="noop")])
        genre_row = [
            InlineKeyboardButton(f"#{g}", callback_data=f"brgenre:{_encode(g)}:0")
            for g in popular_genres[:6]
        ]
        for i in range(0, len(genre_row), 3):
            rows.append(genre_row[i:i+3])

    # ── Trending tags ──────────────────────────────────────────────────────────
    if popular_tags:
        rows.append([InlineKeyboardButton("── Trending Tags ──", callback_data="noop")])
        tag_row = [
            InlineKeyboardButton(f"#{t}", callback_data=f"brtag:{_encode(t)}:0")
            for t in popular_tags[:6]
        ]
        for i in range(0, len(tag_row), 3):
            rows.append(tag_row[i:i+3])

    rows.append([InlineKeyboardButton("🔍 Search Instead", switch_inline_query_current_chat="")])
    return InlineKeyboardMarkup(rows)


def _build_result_text(items: list, page: int, total: int, header: str) -> str:
    total_pages = max(1, math.ceil(total / PAGE_SIZE))
    lines = [f"<b>{header}</b>", f"<i>Page {page+1}/{total_pages} — {total} result(s)</i>", ""]
    for i, item in enumerate(items, start=page * PAGE_SIZE + 1):
        fname = clean_filename(item.get("file_name", "Unknown"))[:50] or "Unknown"
        size  = get_size(item.get("file_size", 0))
        fid   = item.get("file_id") or (item.get("_id") and str(item["_id"]))
        # part-group indicator
        part_count = item.get("_part_count", 0)
        suffix = f" 📦 {part_count}pts" if part_count > 1 else ""
        lines.append(f"<b>{i}. {fname}</b> | <code>{size}</code>{suffix}")
        if fid:
            lines.append(f"   ↳ /start=file_{fid}")
    return "\n".join(lines)


def _build_result_buttons(
    items: list,
    page: int,
    total: int,
    nav_prefix: str,       # e.g. "brcat:bollywood"
    chat_id: int,
) -> InlineKeyboardMarkup:
    rows = []
    for item in items:
        fid  = item.get("file_id") or str(item.get("_id", ""))
        fname = clean_filename(item.get("file_name", "Unknown"))[:30] or "Unknown"
        part_count = item.get("_part_count", 0)
        if part_count > 1:
            grp_id = item.get("part_group_id", fid)
            rows.append([InlineKeyboardButton(
                f"📦 Get All ({part_count} parts) — {fname}",
                callback_data=f"getgrp:{grp_id}",
            )])
        else:
            rows.append([InlineKeyboardButton(
                f"🎬 {fname}",
                url=f"https://t.me/{temp.U_NAME}?start=file_{chat_id}_{fid}",
            )])

    # Tags from first item
    first_tags = (items[0].get("tags") or [])[:3] if items else []
    if first_tags:
        rows.append([
            InlineKeyboardButton(f"#{t}", callback_data=f"brtag:{_encode(t)}:0")
            for t in first_tags
        ])

    # Pagination
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Prev", callback_data=f"{nav_prefix}:{page-1}"))
    if (page + 1) * PAGE_SIZE < total:
        nav.append(InlineKeyboardButton("➡️ Next", callback_data=f"{nav_prefix}:{page+1}"))
    if nav:
        rows.append(nav)

    rows.append([
        InlineKeyboardButton("📂 Browse", callback_data="movie_browse"),
        InlineKeyboardButton("🔍 Search", switch_inline_query_current_chat=""),
    ])
    return InlineKeyboardMarkup(rows)


async def _collapse_part_groups(items: list) -> list:
    """Collapse multi-part entries so a group shows as one item."""
    seen: dict = {}
    output = []
    for item in items:
        grp = item.get("part_group_id")
        if not grp:
            item.setdefault("_part_count", 0)
            output.append(item)
            continue
        if grp in seen:
            output[seen[grp]]["_part_count"] = output[seen[grp]].get("_part_count", 1) + 1
        else:
            item["_part_count"] = 1
            seen[grp] = len(output)
            output.append(item)
    return output


async def _do_category_search(category: str, page: int):
    """Search existing Media DB + movie_meta for a category."""
    skip = page * PAGE_SIZE
    # First try movie_meta (enriched docs)
    docs, total = await search_by_category(category, skip=skip, limit=PAGE_SIZE)
    if docs:
        return docs, total
    # Fallback: text search on media files using category keywords
    from database.movie_db import MOVIE_CATEGORY_MAP
    kw_list = MOVIE_CATEGORY_MAP.get(category, [category])
    query = kw_list[0] if kw_list else category
    files, _, total = await get_search_results(chat_id=None, query=query, offset=skip)
    return files, total


# ─────────────────────────────────────────────────────────────────────────────
# /browse command — opens the category menu
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("browse") & filters.incoming)
async def cmd_browse(client: Client, message: Message):
    menu = await _build_browse_menu()
    await message.reply_text(
        "<b>📂 Browse Movies & Series</b>\n\nChoose a category, genre or tag:",
        reply_markup=menu,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Callback: movie_browse — re-open the main menu
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^movie_browse$"))
async def cb_movie_browse(client: Client, query: CallbackQuery):
    menu = await _build_browse_menu()
    try:
        await query.edit_message_text(
            "<b>📂 Browse Movies & Series</b>\n\nChoose a category, genre or tag:",
            reply_markup=menu,
        )
    except MessageNotModified:
        pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^noop$"))
async def cb_noop(client: Client, query: CallbackQuery):
    await query.answer()


# ─────────────────────────────────────────────────────────────────────────────
# Callback: brcat:<category>:<page>
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^brcat:(\w+):(\d+)$"))
async def cb_browse_category(client: Client, query: CallbackQuery):
    match = re.match(r"^brcat:(\w+):(\d+)$", query.data)
    if not match:
        return await query.answer()
    category = match.group(1)
    page     = int(match.group(2))
    chat_id  = query.message.chat.id

    try:
        await query.answer("Loading…")
    except Exception:
        pass

    items, total = await _do_category_search(category, page)
    if not items:
        try:
            await query.edit_message_text(
                f"<b>🔍 No results found for {CATEGORY_LABELS.get(category, category)}.</b>\n\nTry another category.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("◀️ Back", callback_data="movie_browse")
                ]]),
            )
        except MessageNotModified:
            pass
        return

    items = await _collapse_part_groups(items)
    label = CATEGORY_LABELS.get(category, category)
    text  = _build_result_text(items, page, total, f"📂 {label}")
    btns  = _build_result_buttons(items, page, total, f"brcat:{category}", chat_id)
    try:
        await query.edit_message_text(text, reply_markup=btns, disable_web_page_preview=True)
    except MessageNotModified:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Callback: brtag:<tag>:<page>
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^brtag:(.+):(\d+)$"))
async def cb_browse_tag(client: Client, query: CallbackQuery):
    match = re.match(r"^brtag:(.+):(\d+)$", query.data)
    if not match:
        return await query.answer()
    tag  = _decode(match.group(1))
    page = int(match.group(2))
    chat_id = query.message.chat.id

    try:
        await query.answer("Loading…")
    except Exception:
        pass

    items, total = await search_by_tag(tag, skip=page * PAGE_SIZE, limit=PAGE_SIZE)
    if not items:
        # fallback to regex search in main DB
        files, _, total = await get_search_results(chat_id=None, query=tag, offset=page * PAGE_SIZE)
        items = files

    if not items:
        try:
            await query.edit_message_text(
                f"<b>🏷️ #{tag}</b> — No results found.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("◀️ Back", callback_data="movie_browse")
                ]]),
            )
        except MessageNotModified:
            pass
        return

    items = await _collapse_part_groups(items)
    text  = _build_result_text(items, page, total, f"🏷️ #{tag}")
    enc   = _encode(tag)
    btns  = _build_result_buttons(items, page, total, f"brtag:{enc}", chat_id)
    try:
        await query.edit_message_text(text, reply_markup=btns, disable_web_page_preview=True)
    except MessageNotModified:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Callback: brgenre:<genre>:<page>
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^brgenre:(.+):(\d+)$"))
async def cb_browse_genre(client: Client, query: CallbackQuery):
    match = re.match(r"^brgenre:(.+):(\d+)$", query.data)
    if not match:
        return await query.answer()
    genre = _decode(match.group(1))
    page  = int(match.group(2))
    chat_id = query.message.chat.id

    try:
        await query.answer("Loading…")
    except Exception:
        pass

    items, total = await search_by_genre(genre, skip=page * PAGE_SIZE, limit=PAGE_SIZE)
    if not items:
        files, _, total = await get_search_results(chat_id=None, query=genre, offset=page * PAGE_SIZE)
        items = files

    if not items:
        try:
            await query.edit_message_text(
                f"<b>🎭 {genre}</b> — No results found.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("◀️ Back", callback_data="movie_browse")
                ]]),
            )
        except MessageNotModified:
            pass
        return

    items = await _collapse_part_groups(items)
    text  = _build_result_text(items, page, total, f"🎭 {genre}")
    enc   = _encode(genre)
    btns  = _build_result_buttons(items, page, total, f"brgenre:{enc}", chat_id)
    try:
        await query.edit_message_text(text, reply_markup=btns, disable_web_page_preview=True)
    except MessageNotModified:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Callback: brdirector:<director>:<page>  /  /director <name>
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("director") & filters.incoming)
async def cmd_director(client: Client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("<b>Usage:</b> /director <name>")
    name = " ".join(message.command[1:])
    items, total = await search_by_director(name, skip=0, limit=PAGE_SIZE)
    if not items:
        return await message.reply_text(f"<b>No movies found for director:</b> {name}")
    items = await _collapse_part_groups(items)
    enc  = _encode(name)
    text = _build_result_text(items, 0, total, f"🎬 Director: {name}")
    btns = _build_result_buttons(items, 0, total, f"brdirector:{enc}", message.chat.id)
    await message.reply_text(text, reply_markup=btns, disable_web_page_preview=True)


@Client.on_callback_query(filters.regex(r"^brdirector:(.+):(\d+)$"))
async def cb_browse_director(client: Client, query: CallbackQuery):
    match = re.match(r"^brdirector:(.+):(\d+)$", query.data)
    if not match:
        return await query.answer()
    director = _decode(match.group(1))
    page     = int(match.group(2))
    chat_id  = query.message.chat.id
    await query.answer("Loading…")
    items, total = await search_by_director(director, skip=page * PAGE_SIZE, limit=PAGE_SIZE)
    if not items:
        try:
            await query.edit_message_text(
                f"<b>🎬 Director: {director}</b> — No results found.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="movie_browse")]]),
            )
        except MessageNotModified:
            pass
        return
    items = await _collapse_part_groups(items)
    enc  = _encode(director)
    text = _build_result_text(items, page, total, f"🎬 Director: {director}")
    btns = _build_result_buttons(items, page, total, f"brdirector:{enc}", chat_id)
    try:
        await query.edit_message_text(text, reply_markup=btns, disable_web_page_preview=True)
    except MessageNotModified:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# Callback: getgrp:<group_id>  — deliver all parts of a multi-part movie
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_callback_query(filters.regex(r"^getgrp:(.+)$"))
async def cb_get_group(client: Client, query: CallbackQuery):
    match = re.match(r"^getgrp:(.+)$", query.data)
    if not match:
        return await query.answer()
    group_id = match.group(1)
    user_id  = query.from_user.id
    chat_id  = query.message.chat.id

    await query.answer("⏳ Fetching all parts…")

    file_ids = await get_files_in_group(group_id)
    if not file_ids:
        return await query.answer("❌ No parts found for this group.", show_alert=True)

    grp_doc = await get_part_group(group_id)
    title   = grp_doc.get("title", "Movie") if grp_doc else "Movie"

    from info import PROTECT_CONTENT, AUTO_DELETE, AUTO_DELETE_TIME, UPDATE_CHANNEL_LNK, STREAM_MODE
    from utils import get_settings

    settings = await get_settings(chat_id)
    DELETE_TIME = settings.get("auto_del_time", AUTO_DELETE_TIME)

    sent_msgs = []
    for fid in file_ids:
        files_ = await get_file_details(fid)
        if not files_:
            continue
        file = files_[0]
        fname = clean_filename(file.file_name)
        size  = get_size(file.file_size)
        caption = f"<b>{fname}</b>\n<code>{size}</code>"

        if STREAM_MODE:
            btn = [[InlineKeyboardButton("🖥 Stream", callback_data=f"streamfile:{fid}")],
                   [InlineKeyboardButton("📢 Updates", url=UPDATE_CHANNEL_LNK)]]
        else:
            btn = [[InlineKeyboardButton("📢 Updates", url=UPDATE_CHANNEL_LNK)]]

        try:
            msg = await client.send_cached_media(
                chat_id=user_id,
                file_id=fid,
                caption=caption,
                protect_content=settings.get("file_secure", PROTECT_CONTENT),
                reply_markup=InlineKeyboardMarkup(btn),
            )
            sent_msgs.append(msg)
        except Exception as e:
            LOGGER.error(f"getgrp send error: {e}")

    if not sent_msgs:
        return await client.send_message(user_id, "❌ Could not deliver parts. Try searching again.")

    del_notice = await client.send_message(
        user_id,
        f"<b>📦 {title}</b>\n<i>{len(sent_msgs)} part(s) sent.</i>\n\n"
        f"⚠️ Files will auto-delete in <b>{DELETE_TIME}s</b> due to copyright."
    )

    async def _del_all(msgs, notice, delay):
        await asyncio.sleep(delay)
        for m in msgs:
            try: await m.delete()
            except Exception: pass
        try: await notice.edit_text("✅ Files deleted.")
        except Exception: pass

    asyncio.create_task(_del_all(sent_msgs, del_notice, DELETE_TIME))


# ─────────────────────────────────────────────────────────────────────────────
# /actor <name>  — browse by cast member
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("actor") & filters.incoming)
async def cmd_actor(client: Client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("<b>Usage:</b> /actor <name>")
    name  = " ".join(message.command[1:])
    items, total = await search_by_cast(name, skip=0, limit=PAGE_SIZE)
    if not items:
        return await message.reply_text(f"<b>No movies found for actor:</b> {name}")
    items = await _collapse_part_groups(items)
    enc   = _encode(name)
    text  = _build_result_text(items, 0, total, f"🎭 Actor: {name}")
    btns  = _build_result_buttons(items, 0, total, f"bractor:{enc}", message.chat.id)
    await message.reply_text(text, reply_markup=btns, disable_web_page_preview=True)


@Client.on_callback_query(filters.regex(r"^bractor:(.+):(\d+)$"))
async def cb_browse_actor(client: Client, query: CallbackQuery):
    match = re.match(r"^bractor:(.+):(\d+)$", query.data)
    if not match:
        return await query.answer()
    actor = _decode(match.group(1))
    page  = int(match.group(2))
    chat_id = query.message.chat.id
    await query.answer("Loading…")
    items, total = await search_by_cast(actor, skip=page * PAGE_SIZE, limit=PAGE_SIZE)
    if not items:
        try:
            await query.edit_message_text(
                f"<b>🎭 Actor: {actor}</b> — No results found.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Back", callback_data="movie_browse")]]),
            )
        except MessageNotModified:
            pass
        return
    items = await _collapse_part_groups(items)
    enc   = _encode(actor)
    text  = _build_result_text(items, page, total, f"🎭 Actor: {actor}")
    btns  = _build_result_buttons(items, page, total, f"bractor:{enc}", chat_id)
    try:
        await query.edit_message_text(text, reply_markup=btns, disable_web_page_preview=True)
    except MessageNotModified:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# /tag <tag>  — browse by tag
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("tag") & filters.incoming)
async def cmd_tag(client: Client, message: Message):
    if len(message.command) < 2:
        return await message.reply_text("<b>Usage:</b> /tag <tag>")
    tag   = " ".join(message.command[1:]).lower()
    items, total = await search_by_tag(tag, skip=0, limit=PAGE_SIZE)
    if not items:
        files, _, total = await get_search_results(chat_id=None, query=tag, offset=0)
        items = files
    if not items:
        return await message.reply_text(f"<b>No movies found for tag:</b> #{tag}")
    items = await _collapse_part_groups(items)
    enc   = _encode(tag)
    text  = _build_result_text(items, 0, total, f"🏷️ #{tag}")
    btns  = _build_result_buttons(items, 0, total, f"brtag:{enc}", message.chat.id)
    await message.reply_text(text, reply_markup=btns, disable_web_page_preview=True)


# ─────────────────────────────────────────────────────────────────────────────
# /credits — show credit balance & referral link
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("credits") & filters.incoming)
async def cmd_credits(client: Client, message: Message):
    user_id = message.from_user.id
    doc     = await get_credits_doc(user_id)
    balance = doc.get("credits", 0)
    earned  = doc.get("total_earned", 0)
    spent   = doc.get("total_spent", 0)
    refs    = doc.get("referral_count", 0)
    code    = doc.get("referral_code", "")
    me      = await client.get_me()
    ref_link = f"https://t.me/{me.username}?start=movieref_{code}"

    text = (
        f"<b>🎟️ Your Movie Credits</b>\n\n"
        f"💰 Balance: <code>{balance}</code>\n"
        f"📈 Total Earned: <code>{earned}</code>\n"
        f"📉 Total Spent: <code>{spent}</code>\n"
        f"👥 Referrals: <code>{refs}</code>\n\n"
        f"<b>💡 How to earn credits:</b>\n"
        f"• Index movies in your channel → +{CREDITS_PER_INDEX} credits/file\n"
        f"• Refer friends → +20 credits/referral\n\n"
        f"<b>🔗 Your referral link:</b>\n<code>{ref_link}</code>"
    )
    btn = [[
        InlineKeyboardButton("🔗 Share Referral", url=f"https://t.me/share/url?url={ref_link}&text=Join+and+get+free+movie+credits!"),
        InlineKeyboardButton("📂 Browse Movies", callback_data="movie_browse"),
    ]]
    await message.reply_text(text, reply_markup=InlineKeyboardMarkup(btn), disable_web_page_preview=True)


# ─────────────────────────────────────────────────────────────────────────────
# /refer — shortcut to referral info
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("refer") & filters.incoming)
async def cmd_refer(client: Client, message: Message):
    user_id = message.from_user.id
    code    = await get_referral_code(user_id)
    me      = await client.get_me()
    link    = f"https://t.me/{me.username}?start=movieref_{code}"
    doc     = await get_credits_doc(user_id)
    refs    = doc.get("referral_count", 0)

    text = (
        f"<b>🔗 Your Referral Link</b>\n\n"
        f"<code>{link}</code>\n\n"
        f"📊 Referrals so far: <b>{refs}</b>\n"
        f"🎁 Each referral earns you <b>20 credits</b>\n\n"
        f"<i>Share this link and earn free movie credits!</i>"
    )
    btn = [[
        InlineKeyboardButton("🔗 Share Now", url=f"https://t.me/share/url?url={link}&text=Join+and+get+movie+credits!"),
    ]]
    await message.reply_text(text, reply_markup=InlineKeyboardMarkup(btn), disable_web_page_preview=True)


# ─────────────────────────────────────────────────────────────────────────────
# /addcredits <user_id> <amount>  (admin only)
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("addcredits") & filters.user(ADMINS))
async def cmd_add_credits_admin(client: Client, message: Message):
    if len(message.command) < 3:
        return await message.reply_text("Usage: /addcredits <user_id> <amount>")
    try:
        uid    = int(message.command[1])
        amount = int(message.command[2])
        new_bal = await add_credits(uid, amount, reason="admin_grant")
        await message.reply_text(
            f"✅ Added <code>{amount}</code> credits to user <code>{uid}</code>.\n"
            f"New balance: <code>{new_bal}</code>"
        )
    except Exception as e:
        await message.reply_text(f"❌ Error: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# /genre <name>  — browse by genre
# ─────────────────────────────────────────────────────────────────────────────

@Client.on_message(filters.command("genre") & filters.incoming)
async def cmd_genre(client: Client, message: Message):
    if len(message.command) < 2:
        popular = await get_popular_genres(10)
        btns = [
            [InlineKeyboardButton(f"🎭 {g}", callback_data=f"brgenre:{_encode(g)}:0")]
            for g in popular
        ]
        btns.append([InlineKeyboardButton("◀️ Browse Menu", callback_data="movie_browse")])
        return await message.reply_text(
            "<b>🎭 Browse by Genre</b>\nSelect a genre or type /genre <name>:",
            reply_markup=InlineKeyboardMarkup(btns),
        )
    genre  = " ".join(message.command[1:])
    items, total = await search_by_genre(genre, skip=0, limit=PAGE_SIZE)
    if not items:
        files, _, total = await get_search_results(chat_id=None, query=genre, offset=0)
        items = files
    if not items:
        return await message.reply_text(f"<b>No movies found for genre:</b> {genre}")
    items = await _collapse_part_groups(items)
    enc   = _encode(genre)
    text  = _build_result_text(items, 0, total, f"🎭 {genre}")
    btns  = _build_result_buttons(items, 0, total, f"brgenre:{enc}", message.chat.id)
    await message.reply_text(text, reply_markup=btns, disable_web_page_preview=True)
