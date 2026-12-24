# Auto batch: files forwarded/posted directly in the DB (file store)
# channel are grouped; AUTO_BATCH_TIMEOUT seconds after the last item,
# one batch link is posted in the same channel. A sticker/animation/
# photo banner posted right after the files joins the pending group
# (extends the range, resets the timer) so delivery includes it, but
# never starts a batch on its own. Plain text messages also join the
# group (title text before the files, notes between/after them) and
# are delivered in order with the files; text alone never posts a
# link. Only groups with 2+ files post a
# link; a single file (even with a banner) posts nothing -- Joe
# creates single-file links manually in the bot.
# Bot-copied files (from PM /batch, /custom_batch, channel_post) are
# excluded via outgoing/self/silent checks, so existing flows are
# untouched. Delivery, verify and force-sub reuse plugins/start.py.

import asyncio
import logging

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot import Bot
from config import AUTO_BATCH_ENABLED, AUTO_BATCH_TIMEOUT, DISABLE_CHANNEL_BUTTON
from helper_func import admin, encode

logger = logging.getLogger(__name__)

# Runtime switch, toggled with /autobatch on|off (starts from config).
_state = {"enabled": bool(AUTO_BATCH_ENABLED)}

# Minimum files for an auto batch link. Banners don't count.
MIN_FILES = 2


class AutoBatcher:
    """Groups message IDs per channel; closes a group after `timeout`
    seconds with no new item, then calls
    on_batch(chat_id, ids, file_count). Files (document/video/audio)
    and text start a group; banners (sticker/animation/photo) only
    join a group that is already pending. Only files count towards
    MIN_FILES, so text/banner-only groups post nothing."""

    def __init__(self, timeout, on_batch):
        self.timeout = timeout
        self.on_batch = on_batch
        self._pending = {}  # chat_id -> [(message_id, is_file), ...]
        self._timers = {}   # chat_id -> asyncio.Task

    def add(self, chat_id, message_id, is_file=True, starts_group=None):
        if starts_group is None:
            starts_group = is_file
        if not starts_group and chat_id not in self._pending:
            return False  # banner alone never starts a batch
        self._pending.setdefault(chat_id, []).append((message_id, is_file))
        old = self._timers.get(chat_id)
        if old and not old.done():
            old.cancel()
        self._timers[chat_id] = asyncio.ensure_future(self._close_later(chat_id))
        return True

    async def _close_later(self, chat_id):
        try:
            await asyncio.sleep(self.timeout)
        except asyncio.CancelledError:
            return
        items = self._pending.pop(chat_id, [])
        self._timers.pop(chat_id, None)
        if items:
            ids = [mid for mid, _ in items]
            file_count = sum(1 for _, is_file in items if is_file)
            if file_count >= MIN_FILES:
                await self.on_batch(chat_id, ids, file_count)
            # else: single file (+ banner) -> no auto link, discard.


async def _post_batch_link(client, chat_id, ids, file_count):
    first, last = min(ids), max(ids)
    # Range covers files + any banner; label counts files only.
    string = f"get-{first * abs(chat_id)}-{last * abs(chat_id)}"
    text = f"<b>📦 Batch Link ({file_count} Files)</b>"
    link = f"https://movieloverz-files.vercel.app?file_id={await encode(string)}"
    reply_markup = None
    if not DISABLE_CHANNEL_BUTTON:
        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔁 Share URL",
                                   url=f"https://telegram.me/share/url?url={link}")]]
        )
    try:
        await client.send_message(
            chat_id, f"{text}\n\n{link}",
            reply_markup=reply_markup, disable_web_page_preview=True,
        )
    except Exception as e:
        logger.exception("auto_batch: failed to post batch link: %s", e)
        return
    # Auto post to main channel (Filterbot-style). Best-effort:
    # failure here never affects the batch link posted above.
    try:
        from plugins.auto_post import auto_post
        await auto_post(client, chat_id, ids, file_count, link)
    except Exception as e:
        logger.exception("auto_batch: auto_post failed: %s", e)


_batchers = {}  # id(client) -> AutoBatcher (one bot client in practice)


def _batcher_for(client):
    key = id(client)
    if key not in _batchers:
        _batchers[key] = AutoBatcher(
            AUTO_BATCH_TIMEOUT,
            lambda chat_id, ids, n: _post_batch_link(client, chat_id, ids, n),
        )
    return _batchers[key]


def _is_bot_post(message):
    if getattr(message, "outgoing", None):
        return True
    from_user = getattr(message, "from_user", None)
    if from_user is not None and getattr(from_user, "is_self", False):
        return True
    # Files the bot copies into the channel (PM add, /custom_batch) are
    # sent with disable_notification=True; manual forwards are not.
    if getattr(message, "silent", None):
        return True
    return False


@Bot.on_message(
    filters.channel & (
        filters.document | filters.video | filters.audio
        | filters.sticker | filters.animation | filters.photo
    )
)
async def auto_batch_channel_post(client: Client, message: Message):
    if not _state["enabled"]:
        return
    db_channel = getattr(client, "db_channel", None)
    if db_channel is None or message.chat.id != db_channel.id:
        return
    if _is_bot_post(message):
        return
    # Files start/extend a group; sticker/animation/photo banners
    # only join a pending group (see AutoBatcher.add). Plain text
    # (title before files, notes between/after) starts/joins too,
    # so the range covers it and delivery sends it in order; text
    # never counts as a file for the 2+ minimum.
    is_file = bool(
        getattr(message, "document", None)
        or getattr(message, "video", None)
        or getattr(message, "audio", None)
    )
    is_text = bool(getattr(message, "text", None)) and not is_file
    _batcher_for(client).add(
        message.chat.id, message.id, is_file=is_file,
        starts_group=is_file or is_text,
    )


@Bot.on_message(
    filters.private & admin & filters.command("autobatch"), group=-1
)
async def autobatch_toggle(client: Client, message: Message):
    parts = (message.text or "").split()
    arg = parts[1].lower() if len(parts) > 1 else ""
    if arg in ("on", "off"):
        _state["enabled"] = arg == "on"
        await message.reply_text(
            f"✅ Auto batch is now <b>{'ON' if _state['enabled'] else 'OFF'}</b> "
            f"(timeout: {AUTO_BATCH_TIMEOUT}s, min {MIN_FILES} files)."
        )
    else:
        await message.reply_text(
            f"Auto batch is <b>{'ON' if _state['enabled'] else 'OFF'}</b> "
            f"(timeout: {AUTO_BATCH_TIMEOUT}s, min {MIN_FILES} files).\n"
            "Usage: <code>/autobatch on</code> | <code>/autobatch off</code>"
        )
