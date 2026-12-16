#(©)CodeFlix_Bots
#rohit_1888 on Tg #Dont remove this line

import base64
import re
import asyncio
import time
import os
import json
import secrets
import string
from urllib.parse import urlparse
import aiohttp
from pyrogram import filters
from pyrogram.enums import ChatMemberStatus
from config import *
from pyrogram.errors.exceptions.bad_request_400 import UserNotParticipant
from pyrogram.errors import FloodWait
from database.database import *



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

#used for cheking if a user is admin ~Owner also treated as admin level
async def check_admin(filter, client, update):
    try:
        user_id = update.from_user.id       
        return any([user_id == OWNER_ID, await db.admin_exist(user_id)])
    except Exception as e:
        print(f"! Exception in check_admin: {e}")
        return False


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

async def is_subscribed(client, user_id):
    channel_ids = await db.show_channels()

    if not channel_ids:
        return True

    if user_id == OWNER_ID:
        return True

    for cid in channel_ids:
        if not await is_sub(client, user_id, cid):
            # Retry once if join request might be processing
            mode = await db.get_channel_mode(cid)
            if mode == "on":
                await asyncio.sleep(2)  # give time for @on_chat_join_request to process
                if await is_sub(client, user_id, cid):
                    continue
            return False

    return True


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

async def is_sub(client, user_id, channel_id):
    try:
        member = await client.get_chat_member(channel_id, user_id)
        status = member.status
        #print(f"[SUB] User {user_id} in {channel_id} with status {status}")
        return status in {
            ChatMemberStatus.OWNER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER
        }

    except UserNotParticipant:
        mode = await db.get_channel_mode(channel_id)
        if mode == "on":
            exists = await db.req_user_exist(channel_id, user_id)
            #print(f"[REQ] User {user_id} join request for {channel_id}: {exists}")
            return exists
        #print(f"[NOT SUB] User {user_id} not in {channel_id} and mode != on")
        return False

    except Exception as e:
        print(f"[!] Error in is_sub(): {e}")
        return False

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


async def encode(string):
    string_bytes = string.encode("ascii")
    base64_bytes = base64.urlsafe_b64encode(string_bytes)
    base64_string = (base64_bytes.decode("ascii")).strip("=")
    return base64_string

async def decode(base64_string):
    base64_string = base64_string.strip("=") # links generated before this commit will be having = sign, hence striping them to handle padding errors.
    base64_bytes = (base64_string + "=" * (-len(base64_string) % 4)).encode("ascii")
    string_bytes = base64.urlsafe_b64decode(base64_bytes) 
    string = string_bytes.decode("ascii")
    return string

async def get_messages(client, message_ids):
    messages = []
    total_messages = 0
    while total_messages != len(message_ids):
        temb_ids = message_ids[total_messages:total_messages+200]
        try:
            msgs = await client.get_messages(
                chat_id=client.db_channel.id,
                message_ids=temb_ids
            )
        except FloodWait as e:
            await asyncio.sleep(e.x)
            msgs = await client.get_messages(
                chat_id=client.db_channel.id,
                message_ids=temb_ids
            )
        except:
            pass
        total_messages += len(temb_ids)
        messages.extend(msgs)
    return messages

async def get_message_id(client, message):
    if message.forward_from_chat:
        if message.forward_from_chat.id == client.db_channel.id:
            return message.forward_from_message_id
        else:
            return 0
    elif message.forward_sender_name:
        return 0
    elif message.text:
        pattern = "https://t.me/(?:c/)?(.*)/(\d+)"
        matches = re.match(pattern,message.text)
        if not matches:
            return 0
        channel_id = matches.group(1)
        msg_id = int(matches.group(2))
        if channel_id.isdigit():
            if f"-100{channel_id}" == str(client.db_channel.id):
                return msg_id
        else:
            if channel_id == client.db_channel.username:
                return msg_id
    else:
        return 0


def get_readable_time(seconds: int) -> str:
    count = 0
    up_time = ""
    time_list = []
    time_suffix_list = ["s", "m", "h", "days"]
    while count < 4:
        count += 1
        remainder, result = divmod(seconds, 60) if count < 3 else divmod(seconds, 24)
        if seconds == 0 and remainder == 0:
            break
        time_list.append(int(result))
        seconds = int(remainder)
    hmm = len(time_list)
    for x in range(hmm):
        time_list[x] = str(time_list[x]) + time_suffix_list[x]
    if len(time_list) == 4:
        up_time += f"{time_list.pop()}, "
    time_list.reverse()
    up_time += ":".join(time_list)
    return up_time


def get_exp_time(seconds):
    periods = [('days', 86400), ('hours', 3600), ('mins', 60), ('secs', 1)]
    result = ''
    for period_name, period_seconds in periods:
        if seconds >= period_seconds:
            period_value, seconds = divmod(seconds, period_seconds)
            result += f'{int(period_value)} {period_name}'
    return result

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


def verify_masked_enabled():
    """Masked /r/<hash> verify links hide the shortener behind a browser
    redirect, as before tgminiads, so masking is ON by default.
    Set VERIFY_MASKED_ENABLED=False in hosting config for the direct
    tgminiads Mini App link (opens inside Telegram, no /r/ hop)."""
    return os.environ.get("VERIFY_MASKED_ENABLED", "True").strip().lower() in (
        "true", "yes", "1", "enable", "y",
    )


def _shortener_api_url(site):
    """Normalize a configured shortener site to its /api endpoint.
    Accepts 'app.tgminiads.com', 'https://app.tgminiads.com' or the full
    'https://app.tgminiads.com/api' form."""
    site = (site or "").strip().rstrip("/")
    if not site:
        raise ValueError("shortener site not configured")
    if "://" not in site:
        site = "https://" + site
    parsed = urlparse(site)
    path = parsed.path.rstrip("/")
    if not path.endswith("/api"):
        path = path + "/api"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


_SHORTLINK_KEYS = (
    "shortenedUrl", "shortened_url", "short_url", "shortlink",
    "short_link", "url", "link",
)


def parse_shortener_response(text):
    """Extract the short/Mini-App link from a shortener API response.
    Handles Adlinkfly-style JSON ({"status":"success","shortenedUrl":...}),
    other JSON shapes ({url|link|shortlink|data:{...}}) and plain-text
    URL responses. Raises ValueError on an error/unknown response."""
    text = (text or "").strip()
    if not text:
        raise ValueError("empty shortener response")
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        status = str(data.get("status", "")).lower()
        if status in ("error", "failed", "fail"):
            raise ValueError(str(data.get("message") or "shortener error"))
        for key in _SHORTLINK_KEYS:
            value = data.get(key)
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                return value
        nested = data.get("data")
        if isinstance(nested, dict):
            for key in _SHORTLINK_KEYS:
                value = nested.get(key)
                if isinstance(value, str) and value.startswith(("http://", "https://")):
                    return value
        raise ValueError("no short link in shortener response")
    if isinstance(data, str) and data.startswith(("http://", "https://")):
        return data
    match = re.search(r"https?://[^\s\"']+", text)
    if match:
        return match.group(0).rstrip(").,")
    raise ValueError("no short link in shortener response")


async def _fetch_shortlink(api, site, link, alias=""):
    # tgminiads format: GET https://app.tgminiads.com/api?api=<KEY>&url=<dest>&alias=<alias>
    # Other Adlinkfly-style shorteners take the same params plus format=json.
    params = {"api": api, "url": link}
    if alias:
        params["alias"] = alias
    if "tgminiads" not in site:
        params["format"] = "json"
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(_shortener_api_url(site), params=params) as response:
            body = (await response.text())[:8192]
            if response.status >= 400:
                raise ValueError(f"shortener HTTP {response.status}")
            return parse_shortener_response(body)


async def convert_shortlink(api, site, link):
    if not api or not site:
        raise ValueError("shortener api/site not configured")
    # Unique alias per verify token so each Mini App link is distinct.
    alias = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
    try:
        return await _fetch_shortlink(api, site, link, alias=alias)
    except Exception:
        # Alias may be rejected (taken/invalid format): retry once without it.
        return await _fetch_shortlink(api, site, link)


async def get_shortlink(url, api, link):
    """Shorten the verify destination. On any shortener failure, fall back
    to the direct bot deep link (no ad shown, verify still completes) and
    never expose the API key in a user-visible URL."""
    try:
        return await convert_shortlink(api, url, link)
    except Exception as e:
        print(f"[Shortener Error] {type(e).__name__}: using direct verify link")
        return link


async def get_verify_link(url, api, link):
    """Link for the Verify Now button. Masked mode (default): the shortener
    link hidden behind the old /r/<hash> browser redirect.
    VERIFY_MASKED_ENABLED=False returns the tgminiads Mini App link itself,
    opening inside Telegram with no /r/ browser hop."""
    short_link = await get_shortlink(url, api, link)
    if not verify_masked_enabled():
        return short_link
    return await create_masked_link(short_link)


async def create_masked_link(target_url: str) -> str:
    """Generate a hashed masked link hiding the real shortener URL.
    Uses the admin-selected crypto algorithm stored in DB.
    Returns: BASE_URL/r/{hash_id}
    """
    from plugins.crypto_hash import generate_hash_id
    from config import BASE_URL
    try:
        algorithm = await db.get_hash_algorithm()
        hash_id = generate_hash_id(algorithm, target_url)
        await db.store_masked_link(hash_id, target_url, algorithm)
        base = BASE_URL.rstrip('/') if BASE_URL else ""
        if not base:
            return target_url
        if not base.startswith("http"):
            base = f"https://{base}"
        return f"{base}/r/{hash_id}"
    except Exception as e:
        print(f"[Masking Error]: {e}")
        return target_url


subscribed = filters.create(is_subscribed)
admin = filters.create(check_admin)

#rohit_1888 on Tg :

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