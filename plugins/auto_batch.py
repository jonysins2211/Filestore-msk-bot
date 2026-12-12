# Auto batch: files forwarded/posted directly in the DB (file store)
# channel are grouped; AUTO_BATCH_TIMEOUT seconds after the last file,
# one batch link is posted in the same channel.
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


class AutoBatcher:
    """Groups message IDs per channel; closes a group after `timeout`
    seconds with no new file, then calls on_batch(chat_id, ids)."""

    def __init__(self, timeout, on_batch):
        self.timeout = timeout
        self.on_batch = on_batch
        self._pending = {}  # chat_id -> [message_id, ...]
        self._timers = {}   # chat_id -> asyncio.Task

    def add(self, chat_id, message_id):
        self._pending.setdefault(chat_id, []).append(message_id)
        old = self._timers.get(chat_id)
        if old and not old.done():
            old.cancel()
        self._timers[chat_id] = asyncio.ensure_future(self._close_later(chat_id))

    async def _close_later(self, chat_id):
        try:
            await asyncio.sleep(self.timeout)
        except asyncio.CancelledError:
            return
        ids = self._pending.pop(chat_id, [])
        self._timers.pop(chat_id, None)
        if ids:
            await self.on_batch(chat_id, ids)


async def _post_batch_link(client, chat_id, ids):
    first, last = min(ids), max(ids)
    if len(ids) == 1:
        string = f"get-{first * abs(chat_id)}"
        text = "<b>📦 File Link (1 File)</b>"
    else:
        string = f"get-{first * abs(chat_id)}-{last * abs(chat_id)}"
        text = f"<b>📦 Batch Link ({len(ids)} Files)</b>"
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


_batchers = {}  # id(client) -> AutoBatcher (one bot client in practice)


def _batcher_for(client):
    key = id(client)
    if key not in _batchers:
        _batchers[key] = AutoBatcher(
            AUTO_BATCH_TIMEOUT,
            lambda chat_id, ids: _post_batch_link(client, chat_id, ids),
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
    filters.channel & (filters.document | filters.video | filters.audio)
)
async def auto_batch_channel_post(client: Client, message: Message):
    if not _state["enabled"]:
        return
    db_channel = getattr(client, "db_channel", None)
    if db_channel is None or message.chat.id != db_channel.id:
        return
    if _is_bot_post(message):
        return
    _batcher_for(client).add(message.chat.id, message.id)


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
            f"(timeout: {AUTO_BATCH_TIMEOUT}s)."
        )
    else:
        await message.reply_text(
            f"Auto batch is <b>{'ON' if _state['enabled'] else 'OFF'}</b> "
            f"(timeout: {AUTO_BATCH_TIMEOUT}s).\n"
            "Usage: <code>/autobatch on</code> | <code>/autobatch off</code>"
        )
