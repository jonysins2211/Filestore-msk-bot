# Don't Remove Credit @CodeFlix_Bots, @rohit_1888
# Ask Doubt on telegram @CodeflixSupport
#
# Copyright (C) 2025 by Codeflix-Bots@Github, < https://github.com/Codeflix-Bots >.
#
# This file is part of < https://github.com/Codeflix-Bots/FileStore > project,
# and is released under the MIT License.
# Please see < https://github.com/Codeflix-Bots/FileStore/blob/master/LICENSE >
#
# All rights reserved.
#

import asyncio
import re
from pyrogram import filters, Client
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from pyrogram.errors import FloodWait

from bot import Bot
from config import *
from helper_func import encode, admin

def _is_command_like(_, __, message):
    # Any text message starting with "/" is a command (known, typo or
    # unknown) and must never be copied to the DB channel or turned
    # into a link. The old exclusion list missed new commands
    # (/autobatch, /autopost, /addpostchannel, ...) and every typo.
    # Media messages have no .text (caption is separate), so a file
    # with a caption starting with "/" still counts as a file.
    text = getattr(message, "text", None)
    return bool(text and text.lstrip().startswith("/"))


command_like = filters.create(_is_command_like)


@Bot.on_message(filters.private & admin & ~command_like)
async def channel_post(client: Client, message: Message):

    # Answers to /batch, /genlink and /custom_batch prompts arrive as
    # ordinary private admin messages. They are link inputs, not new
    # files: copying them here generated a single-file link (and a
    # junk copy in the DB channel) instead of the batch link.
    if message.from_user and getattr(client, "_link_flow_users", {}).get(message.from_user.id):
        return
    # Same for a DB-channel forward / DB post link sent directly.
    if getattr(message, "forward_from_chat", None) and message.forward_from_chat.id == client.db_channel.id:
        await message.reply_text("Idhi DB Channel post. Single link ki /genlink, batch link ki /batch use cheyyi.", quote=True)
        return
    if message.text and re.match(r"https://t\.me/(?:c/)?[^/\s]+/\d+", message.text.strip()):
        await message.reply_text("Idhi DB Channel post link. Single link ki /genlink, batch link ki /batch use cheyyi.", quote=True)
        return
    reply_text = await message.reply_text("Please Wait...!", quote = True)
    try:
        post_message = await message.copy(chat_id = client.db_channel.id, disable_notification=True)
    except FloodWait as e:
        await asyncio.sleep(e.x)
        post_message = await message.copy(chat_id = client.db_channel.id, disable_notification=True)
    except Exception as e:
        print(e)
        await reply_text.edit_text("Something went Wrong..!")
        return
    converted_id = post_message.id * abs(client.db_channel.id)
    string = f"get-{converted_id}"
    base64_string = await encode(string)
    link = f"https://movieloverz-files.vercel.app?file_id={base64_string}"

    reply_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔁 Share URL", url=f'https://telegram.me/share/url?url={link}')]])

    await reply_text.edit(f"<b>Here is your link</b>\n\n{link}", reply_markup=reply_markup, disable_web_page_preview = True)

    if not DISABLE_CHANNEL_BUTTON:
        await post_message.edit_reply_markup(reply_markup)

# Don't Remove Credit @CodeFlix_Bots, @rohit_1888
# Ask Doubt on telegram @CodeflixSupport
#
# Copyright (C) 2025 by Codeflix-Bots@Github, < https://github.com/Codeflix-Bots >.
#
# This file is part of < https://github.com/Codeflix-Bots/FileStore > project,
# and is released under the MIT License.
# Please see < https://github.com/Codeflix-Bots/FileStore/blob/master/LICENSE >
#
# All rights reserved.
#
