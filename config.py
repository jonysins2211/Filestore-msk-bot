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

import os
from os import environ,getenv
import logging
from logging.handlers import RotatingFileHandler

#rohit_1888 on Tg
#--------------------------------------------
#Bot token @Botfather
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "8154426339:")
APP_ID = int(os.environ.get("APP_ID", "10685201")) #Your API ID from my.telegram.org
API_HASH = os.environ.get("API_HASH", "8e039b83a886a2c2b97309ccc6298c20") #Your API Hash from my.telegram.org
#--------------------------------------------

CHANNEL_ID = int(os.environ.get("CHANNEL_ID", "-1002087146692")) #Your db channel Id
OWNER = os.environ.get("OWNER", "mladminbot") # Owner username without @
OWNER_ID = int(os.environ.get("OWNER_ID", "949657126")) # Owner id
#--------------------------------------------
PORT = os.environ.get("PORT", "8001")
#--------------------------------------------
DB_URI = os.environ.get("DATABASE_URL", "mongodb+srv://johnmawa:2.de5ckkYQVC#8f@cluster0.haayhop.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0")
DB_NAME = os.environ.get("DATABASE_NAME", "johnmawa")
#--------------------------------------------
FSUB_LINK_EXPIRY = int(os.getenv("FSUB_LINK_EXPIRY", "10"))  # 0 means no expiry
BAN_SUPPORT = os.environ.get("BAN_SUPPORT", "https://t.me/mladminbot")
TG_BOT_WORKERS = int(os.environ.get("TG_BOT_WORKERS", "150"))
#--------------------------------------------
START_PIC = os.environ.get("START_PIC", "https://i.ibb.co/hxYHF30b/photo-2026-03-10-13-33-57-7615619723304108064.jpg")
FORCE_PIC = os.environ.get("FORCE_PIC", "https://i.ibb.co/B285sHH0/photo-2026-03-15-18-03-00-7617544491422973988.jpg")

#--------------------------------------------
SHORTLINK_URL = os.environ.get("SHORTLINK_URL", "short-pay.in")
SHORTLINK_API = os.environ.get("SHORTLINK_API", "99c3f2e5158dc41e7d827d44e97085ac43557bc1")
VERIFY_EXPIRE = int(os.environ.get('VERIFY_EXPIRE', 43200)) # Add time in seconds

# Shortener link masking — set to your deployed app URL
BASE_URL = os.environ.get("BASE_URL", "https://frantic-marijo-wickson-2faa9b4a.koyeb.app/")
# Secret key for hash algorithms — keep private
HASH_SECRET_KEY = os.environ.get("HASH_SECRET_KEY", "aX7q2mN9pK4rT8vL3eW6sH1bD5cF0jZ2")
TUT_VID = os.environ.get("TUT_VID","https://t.me/ML_Files/36")

#--------------------------------------------

#--------------------------------------------
HELP_TXT = "<b><blockquote>❏ ʙᴏᴛ ᴄᴏᴍᴍᴀɴᴅs\n├/start : sᴛᴀʀᴛ ᴛʜᴇ ʙᴏᴛ\n├/about : ᴏᴜʀ Iɴғᴏʀᴍᴀᴛɪᴏɴ\n└/help : ʜᴇʟᴘ ʀᴇʟᴀᴛᴇᴅ ʙᴏᴛ\n\n sɪᴍᴘʟʏ ᴄʟɪᴄᴋ ᴏɴ ʟɪɴᴋ ᴀɴᴅ sᴛᴀʀᴛ ᴛʜᴇ ʙᴏᴛ ᴊᴏɪɴ ʙᴏᴛʜ ᴄʜᴀɴɴᴇʟs ᴀɴᴅ ᴛʀʏ ᴀɢᴀɪɴ ᴛʜᴀᴛs ɪᴛ.....!\n\n ᴅᴇᴠᴇʟᴏᴘᴇᴅ ʙʏ <a href=https://t.me/movie_loverzz>Hawkeye</a></blockquote></b>"
ABOUT_TXT = "<b><blockquote>◈ ᴄʀᴇᴀᴛᴏʀ: <a href=https://t.me/movie_loverzz>Movie Loverz</a></b>"
#--------------------------------------------
#--------------------------------------------
START_MSG = os.environ.get("START_MESSAGE", "<b>ʜᴇʟʟᴏ {mention}\n\n<blockquote> ɪ ᴀᴍ ғɪʟᴇ sᴛᴏʀᴇ ʙᴏᴛ, ɪ ᴄᴀɴ sᴛᴏʀᴇ ᴘʀɪᴠᴀᴛᴇ ғɪʟᴇs ɪɴ sᴘᴇᴄɪғɪᴇᴅ ᴄʜᴀɴɴᴇʟ ᴀɴᴅ ᴏᴛʜᴇʀ ᴜsᴇʀs ᴄᴀɴ ᴀᴄᴄᴇss ɪᴛ ғʀᴏᴍ sᴘᴇᴄɪᴀʟ ʟɪɴᴋ.</blockquote></b>")
FORCE_MSG = os.environ.get("FORCE_SUB_MESSAGE", "ʜᴇʟʟᴏ {mention}\n\n<b><blockquote>ᴊᴏɪɴ ᴏᴜʀ ᴄʜᴀɴɴᴇʟs ᴀɴᴅ ᴛʜᴇɴ ᴄʟɪᴄᴋ ᴏɴ ʀᴇʟᴏᴀᴅ button ᴛᴏ ɢᴇᴛ ʏᴏᴜʀ ʀᴇǫᴜᴇꜱᴛᴇᴅ ꜰɪʟᴇ.</b></blockquote>")

CMD_TXT = """<blockquote><b>» ᴀᴅᴍɪɴ ᴄᴏᴍᴍᴀɴᴅs:</b></blockquote>

<b>›› /dlt_time :</b> sᴇᴛ ᴀᴜᴛᴏ ᴅᴇʟᴇᴛᴇ ᴛɪᴍᴇ
<b>›› /check_dlt_time :</b> ᴄʜᴇᴄᴋ ᴄᴜʀʀᴇɴᴛ ᴅᴇʟᴇᴛᴇ ᴛɪᴍ
<b>›› /dbroadcast :</b> ʙʀᴏᴀᴅᴄᴀsᴛ ᴅᴏᴄᴜᴍᴇɴᴛ / ᴠɪᴅᴇᴏ
<b>›› /ban :</b> ʙᴀɴ ᴀ ᴜꜱᴇʀ
<b>›› /unban :</b> ᴜɴʙᴀɴ ᴀ ᴜꜱᴇʀ
<b>›› /banlist :</b> ɢᴇᴛ ʟɪsᴛ ᴏꜰ ʙᴀɴɴᴇᴅ ᴜꜱᴇʀs
<b>›› /addchnl :</b> ᴀᴅᴅ ꜰᴏʀᴄᴇ sᴜʙ ᴄʜᴀɴɴᴇʟ
<b>›› /delchnl :</b> ʀᴇᴍᴏᴠᴇ ꜰᴏʀᴄᴇ sᴜʙ ᴄʜᴀɴɴᴇʟ
<b>›› /listchnl :</b> ᴠɪᴇᴡ ᴀᴅᴅᴇᴅ ᴄʜᴀɴɴᴇʟs
<b>›› /fsub_mode :</b> ᴛᴏɢɢʟᴇ ꜰᴏʀᴄᴇ sᴜʙ ᴍᴏᴅᴇ
<b>›› /pbroadcast :</b> sᴇɴᴅ ᴘʜᴏᴛᴏ ᴛᴏ ᴀʟʟ ᴜꜱᴇʀs
<b>›› /add_admin :</b> ᴀᴅᴅ ᴀɴ ᴀᴅᴍɪɴ
<b>›› /deladmin :</b> ʀᴇᴍᴏᴠᴇ ᴀɴ ᴀᴅᴍɪɴ
<b>›› /admins :</b> ɢᴇᴛ ʟɪsᴛ ᴏꜰ ᴀᴅᴍɪɴs
<b>›› /addpremium :</b> ᴀᴅᴅ ᴀ ᴘʀᴇᴍɪᴜᴍ ᴜꜱᴇʀ
<b>›› /premium_users :</b> ʟɪsᴛ ᴀʟʟ ᴘʀᴇᴍɪᴜᴍ ᴜꜱᴇʀs
<b>›› /remove_premium :</b> ʀᴇᴍᴏᴠᴇ ᴘʀᴇᴍɪᴜᴍ ꜰʀᴏᴍ ᴀ ᴜꜱᴇʀ
<b>›› /myplan :</b> ᴄʜᴇᴄᴋ ʏᴏᴜʀ ᴘʀᴇᴍɪᴜᴍ sᴛᴀᴛᴜs
<b>›› /count :</b> ᴄᴏᴜɴᴛ ᴠᴇʀɪғɪᴄᴀᴛɪᴏɴs
<b>›› /delreq :</b> Rᴇᴍᴏᴠᴇᴅ ʟᴇғᴛᴏᴠᴇʀ ɴᴏɴ-ʀᴇǫᴜᴇsᴛ ᴜsᴇʀs
"""
#--------------------------------------------
CUSTOM_CAPTION = os.environ.get("CUSTOM_CAPTION", None) #set your Custom Caption here, Keep None for Disable Custom Caption
PROTECT_CONTENT = True if os.environ.get('PROTECT_CONTENT', "False") == "True" else False #set True if you want to prevent users from forwarding files from bot
#--------------------------------------------
#Set true if you want Disable your Channel Posts Share button
DISABLE_CHANNEL_BUTTON = os.environ.get("DISABLE_CHANNEL_BUTTON", None) == 'True'
#--------------------------------------------
#Auto batch: files forwarded directly to DB channel get one batch link
#posted in the channel, AUTO_BATCH_TIMEOUT seconds after the last file
AUTO_BATCH_ENABLED = os.environ.get("AUTO_BATCH_ENABLED", "True").lower() in ("true", "1", "yes")
AUTO_BATCH_TIMEOUT = int(os.environ.get("AUTO_BATCH_TIMEOUT", "10"))
#Auto post: batch link also posted to AUTO_POST_CHANNEL (main channel)
#with landscape TMDB backdrop + Get Files button. 0 = disabled.
AUTO_POST_CHANNEL = int(os.environ.get("AUTO_POST_CHANNEL", "0"))
AUTO_POST_ENABLED = os.environ.get("AUTO_POST_ENABLED", "True").lower() in ("true", "1", "yes")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "1ba98a04426a253bc7cb4be687abe2ed")
#--------------------------------------------
BOT_STATS_TEXT = "<b>BOT UPTIME</b>\n{uptime}"
USER_REPLY_TEXT = "Hi bro, This is not Movie search bot, check Our Main chennel For Movie search bots - @Movie_Loverzz"

#==========================(BUY PREMIUM)====================#

OWNER_TAG = os.environ.get("OWNER_TAG", "Mladminbot")
UPI_ID = os.environ.get("UPI_ID", "movieloverz11220@okaxis")
QR_PIC = os.environ.get("QR_PIC", "https://i.ibb.co/WWwXpXCF/photo-2026-03-15-08-31-55-7617397324368576532.jpg")
SCREENSHOT_URL = os.environ.get("SCREENSHOT_URL", f"t.me/mladminbot")
# Pay-bot username (without @). When set, "Buy Premium" opens the Pay-bot
# directly (https://t.me/<username>?start=premium_ml_files) instead of
# showing the QR/admin message below. Empty = old QR/admin flow.
# PAYBOT_USERNAME is accepted as an alias for PAYMENT_BOT_USERNAME.
_payment_bot_username = (
    os.environ.get("PAYMENT_BOT_USERNAME")
    or os.environ.get("PAYBOT_USERNAME")
    or ""
).strip()
if "t.me/" in _payment_bot_username:
    _payment_bot_username = _payment_bot_username.rsplit("t.me/", 1)[-1]
PAYMENT_BOT_USERNAME = (
    _payment_bot_username.strip("/").lstrip("@").split("?")[0].split("/")[0]
)


def premium_buy_url():
    """Direct Pay-bot deep link for buying ML Files premium, or '' if unset."""
    if not PAYMENT_BOT_USERNAME:
        return ""
    return f"https://t.me/{PAYMENT_BOT_USERNAME}?start=premium_ml_files"


#--------------------------------------------
#Time and its price
#7 Days
PRICE1 = os.environ.get("PRICE1", "25 rs")
#1 Month
PRICE2 = os.environ.get("PRICE2", "50 rs")

#===================(END)========================#

#================(DIRECT PREMIUM PAYMENT)================#
# FamGateway auto payment inside this bot. The API key is set by the
# owner in hosting config only -- never in code, chat or logs.
# FAMGATEWAY_ENABLED=false (default) keeps the manual QR/screenshot
# flow. Set it true only after FAMGATEWAY_API_KEY is set in hosting.
FAMGATEWAY_API_KEY = os.environ.get("FAMGATEWAY_API_KEY", "").strip()
FAMGATEWAY_ENABLED = os.environ.get("FAMGATEWAY_ENABLED", "false").lower() in (
    "true", "1", "yes",
)
# Public base URL of this bot app (webhook target). BASE_URL above is
# already used for shortener masking; PUBLIC_URL can override it.
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or BASE_URL or "").strip()
# Colorful Premium banner image shown on the /plan screen. Host the
# image anywhere and set its direct URL here; empty = text screen.
PREMIUM_BANNER_URL = os.environ.get("PREMIUM_BANNER_URL", "").strip()
PREMIUM_INFO_URL = os.environ.get("PREMIUM_INFO_URL", "").strip()
PREMIUM_SUPPORT_URL = os.environ.get(
    "PREMIUM_SUPPORT_URL", f"https://t.me/{OWNER_TAG}"
).strip()

# ML Files premium plans (existing prices -- do not change casually).
# key: (label, days, amount_inr, most_popular)
PREMIUM_PLANS = {
    "1m": ("1 Month", 30, 25, False),
    "2m": ("2 Months", 60, 50, False),
    "3m": ("3 Months", 90, 75, False),
    "6m": ("6 Months", 180, 150, True),
    "1y": ("1 Year", 365, 300, False),
}

# ML Files channels sent after premium activation. The bot must be
# admin with invite permission in each. Override as comma-separated
# "channel_id:Name" pairs in ML_FILES_CHANNELS if they ever change.
def _parse_ml_channels(raw):
    channels = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        cid, _, name = part.partition(":")
        try:
            channels.append((int(cid.strip()), name.strip() or "Channel"))
        except ValueError:
            continue
    return channels


ML_FILES_CHANNELS = _parse_ml_channels(os.environ.get("ML_FILES_CHANNELS")) or [
    (-1002549330105, "OTT Møvies & Web sëries"),
    (-1001956943433, "Telugu Dubbed Movies"),
    (-1002526251252, "Häll Prints"),
]

LOG_FILE_NAME = "filesharingbot.txt"

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s - %(levelname)s] - %(name)s - %(message)s",
    datefmt='%d-%b-%y %H:%M:%S',
    handlers=[
        RotatingFileHandler(
            LOG_FILE_NAME,
            maxBytes=50000000,
            backupCount=10
        ),
        logging.StreamHandler()
    ]
)
logging.getLogger("pyrogram").setLevel(logging.WARNING)


def LOGGER(name: str) -> logging.Logger:
    return logging.getLogger(name)
   
