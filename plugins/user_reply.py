# Auto-reply note for normal users who message the bot directly.
# USER_REPLY_TEXT existed in config.py but no handler ever sent it,
# so non-admin PM messages matched no handler and got silence.

import time

from pyrogram import filters, Client
from pyrogram.types import Message

from bot import Bot
from config import USER_REPLY_TEXT
from helper_func import admin

# One note per user per minute, so a user sending many messages
# does not get spammed (and the bot does not flood).
COOLDOWN_SECONDS = 60
_last_reply = {}

_COMMANDS = [
    'start', 'commands', 'users', 'broadcast', 'batch', 'custom_batch',
    'genlink', 'stats', 'dlt_time', 'check_dlt_time', 'dbroadcast',
    'ban', 'unban', 'banlist', 'addchnl', 'delchnl', 'listchnl',
    'fsub_mode', 'pbroadcast', 'add_admin', 'deladmin', 'admins',
    'addpremium', 'premium_users', 'remove_premium', 'myplan',
    'count', 'delreq', 'autobatch', 'hash',
    'autopost', 'addpostchannel', 'autopostchannel',
    'addpostchannell', 'delpostchannel', 'postchannels', 'postchannel',
]


def _should_reply(user_id, now=None):
    if not USER_REPLY_TEXT:
        return False
    now = time.monotonic() if now is None else now
    if now - _last_reply.get(user_id, -COOLDOWN_SECONDS) < COOLDOWN_SECONDS:
        return False
    _last_reply[user_id] = now
    return True


@Bot.on_message(
    filters.private & filters.incoming & ~admin
    & ~filters.command(_COMMANDS)
)
async def user_reply_note(client: Client, message: Message):
    if not message.from_user:
        return
    if not _should_reply(message.from_user.id):
        return
    await message.reply_text(USER_REPLY_TEXT, quote=True)
