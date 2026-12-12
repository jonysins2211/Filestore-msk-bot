# Auto post: when auto_batch creates a batch link in the DB channel,
# bot PMs the owner channel-selection buttons (Joe: prathi batch ki
# PM lo channel select cheyyali); tapping a channel posts there like
# Filterbot's
# movie update -- landscape TMDB backdrop image, blockquote caption
# (🎬 Title, ⭐ IMDb rating, 🎭 Genres, 🈳 Audio, ⏰ Runtime -- Joe's
# screenshot format; no Quality/Files/header lines), a DOWNLOAD LINK
# separator, and a 🚀 GET YOUR FILES 🚀 button pointing at the batch
# link. Title/poster/genre/rating/runtime are automatic (TMDB);
# Audio is exactly the languages in the files' captions.
# Poster is automatic and landscape-only, preferring an English
# backdrop with the title text on it (TMDB /images, iso_639_1=en)
# over a textless backdrop; portrait poster_path is never used.
# If TMDB has no backdrop (or no
# TMDB_API_KEY), the post is text-only and unknown rating/genre/
# runtime lines are omitted.
# Auto-post failure never blocks the DB-channel batch link: the caller
# in auto_batch.py wraps this in try/except, and everything here is
# best-effort with bounded timeouts.

import asyncio
import hashlib
import html
import time
import logging
import re

import aiohttp
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot import Bot
from config import AUTO_POST_CHANNEL, AUTO_POST_ENABLED, OWNER_ID, TMDB_API_KEY
try:
    from config import TG_BOT_TOKEN
except Exception:  # older config without the var
    TG_BOT_TOKEN = ""
from helper_func import admin

logger = logging.getLogger(__name__)

# Runtime switch, toggled with /autopost on|off (starts from config).
_state = {"enabled": bool(AUTO_POST_ENABLED)}

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w1280"
TMDB_TIMEOUT_S = 10

# ------------------------------------------------------------------
# Caption / filename parsing (adapted from Filterbot channel.py)
# ------------------------------------------------------------------

_MENTION_RE = re.compile(r"@[\w]+|https?://\S+|www\.\S+|t\.me/\S+")
_YEAR_RE = re.compile(r"(?<![A-Za-z0-9])(?:19|20)\d{2}(?![A-Za-z0-9])")
_QUALITY_RE = re.compile(r"\b(360|480|540|720|1080|1440|2160)p\b|\b4K\b", re.IGNORECASE)
# S01 EP(57-60) / S01E05 / S01 EP05 / Season 1 Episode 5
_SE_RANGE_RE = re.compile(
    r"\bS(\d{1,2})\s*EP?\(?0*(\d{1,3})\s*-\s*0*(\d{1,3})\)?", re.IGNORECASE)
_SE_SINGLE_RE = re.compile(
    r"\bS(\d{1,2})\s*(?:EP?|Episode)\s*\(?0*(\d{1,3})\)?", re.IGNORECASE)
_SEASON_WORD_RE = re.compile(
    r"\bSeason\s*0*(\d{1,2})\b(?:\s*Ep(?:isode)?\s*0*(\d{1,3}))?", re.IGNORECASE)
_EP_RANGE_RE = re.compile(r"\bEP\(?0*(\d{1,3})\s*-\s*0*(\d{1,3})\)?", re.IGNORECASE)

# Words that mark the end of the title in a caption/filename.
_TITLE_STOP_RE = re.compile(
    r"\b(?:HQ|HDRip|WEB-?DL|WEBRip|BluRay|BRRip|BDRip|DVDRip|HDTV|"
    r"CAMRip|HDCam|HEVC|x26[45]|10Bit|ESub|Combined|True|"
    r"360p|480p|540p|720p|1080p|1440p|2160p|4K)\b",
    re.IGNORECASE,
)

_LANGUAGES = [
    ("tamil", "Tamil"), ("tam", "Tamil"),
    ("telugu", "Telugu"), ("tel", "Telugu"),
    ("malayalam", "Malayalam"), ("mal", "Malayalam"),
    ("hindi", "Hindi"), ("hin", "Hindi"),
    ("kannada", "Kannada"), ("kan", "Kannada"),
    ("english", "English"), ("eng", "English"),
    ("punjabi", "Punjabi"), ("pun", "Punjabi"),
    ("bengali", "Bengali"), ("ben", "Bengali"),
    ("marathi", "Marathi"), ("mar", "Marathi"),
    ("gujarati", "Gujarati"), ("guj", "Gujarati"),
    ("urdu", "Urdu"), ("urd", "Urdu"),
    ("korean", "Korean"), ("kor", "Korean"),
    ("japanese", "Japanese"), ("jpn", "Japanese"),
]


def _clean(text):
    text = _MENTION_RE.sub(" ", text or "")
    text = re.sub(r"[._]+", " ", text)
    return " ".join(text.split())


def parse_media_info(texts, audio_texts=None):
    """texts: captions/filenames of the batch files (first = main).
    audio_texts: captions only -- Audio line must be exactly the
    languages in the files' captions (Joe), so when given, languages
    are parsed from these alone, in caption order, deduped.
    Returns dict(title, display_title, year, is_series, qualities,
    languages). display_title keeps year + season/episode, e.g.
    'The Court (2026) S01 EP(57-60)'; title is the bare search title."""
    texts = [t for t in texts if t]
    main = _clean(texts[0]) if texts else ""
    joined = " ".join(_clean(t) for t in texts)

    year = None
    if m := _YEAR_RE.search(main):
        year = m.group(0)

    season = ep = None
    if m := _SE_RANGE_RE.search(main):
        season, ep = int(m.group(1)), f"{int(m.group(2))}-{int(m.group(3))}"
    elif m := _SE_SINGLE_RE.search(main):
        season, ep = int(m.group(1)), str(int(m.group(2)))
    elif m := _SEASON_WORD_RE.search(main):
        season = int(m.group(1))
        ep = str(int(m.group(2))) if m.group(2) else None
    elif m := _EP_RANGE_RE.search(main):
        season, ep = 1, f"{int(m.group(1))}-{int(m.group(2))}"
    is_series = season is not None

    # Title = main text up to year / season marker / quality stop-word.
    cut = len(main)
    for pat in (_YEAR_RE, _SE_RANGE_RE, _SE_SINGLE_RE, _SEASON_WORD_RE,
                _EP_RANGE_RE, _TITLE_STOP_RE):
        if m := pat.search(main):
            cut = min(cut, m.start())
    title = main[:cut].strip(" -–—()[]{}")
    if not title:  # fallback: first words of cleaned main text
        title = " ".join(main.split()[:4]).strip(" -–—()[]{}")

    display = title
    if year:
        display += f" ({year})"
    if is_series:
        display += f" S{season:02d}"
        if ep:
            display += f" EP({ep})" if "-" in ep else f" EP{ep}"

    qualities = []
    for m in _QUALITY_RE.finditer(joined):
        q = "2160p" if m.group(0).lower() == "4k" else f"{m.group(1)}p"
        if q not in qualities:
            qualities.append(q)
    qualities.sort(key=lambda q: int(q[:-1]))

    languages = []
    audio_joined = (" ".join(_clean(t) for t in audio_texts if t)
                    if audio_texts else joined)
    low = audio_joined.lower()
    hits = []
    for code, name in _LANGUAGES:
        if m := re.search(rf"(?<![a-z]){code}(?![a-z])", low):
            hits.append((m.start(), name))
    for _, name in sorted(hits):
        if name not in languages:
            languages.append(name)
    if not languages and audio_texts:
        # Captions carry no language at all: fall back to filenames
        # rather than dropping the Audio line entirely.
        return parse_media_info(texts)

    return {
        "title": title,
        "display_title": display,
        "year": year,
        "is_series": is_series,
        "qualities": qualities,
        "languages": languages,
    }


def format_runtime(minutes):
    """100 -> '1h 40m', 45 -> '45m', 120 -> '2h'. None if unknown."""
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return None
    if minutes <= 0:
        return None
    hours, mins = divmod(minutes, 60)
    if not hours:
        return f"{mins}m"
    return f"{hours}h {mins}m" if mins else f"{hours}h"


def build_caption(info, tmdb=None, link=None):
    """Joe's screenshot format (Bad Day post): blockquote with
    🎬 Title / separator / ⭐ IMDb / 🎭 Genres / 🈳 Audio /
    ⏰ Runtime, then the DOWNLOAD LINK separator line -- clickable
    hyperlink to the batch link when link is given (Joe: plain text
    rakudadhu). Unknown
    rating/genres/runtime/audio lines are omitted. Bot parse mode
    is HTML (bot.py set_parse_mode), <blockquote> already used in
    config texts."""
    tmdb = tmdb or {}
    lines = [f"🎬 <b>{html.escape(info['display_title'])}</b>",
             "━━━━━━━━━━━━━━━"]
    rating = tmdb.get("rating")
    if rating:
        lines.append(f"⭐ <b>IMDb :</b> {rating:.1f}/10")
    if tmdb.get("genres"):
        lines.append(
            f"🎭 <b>Genres :</b> {html.escape(', '.join(tmdb['genres']))}")
    if info["languages"]:
        lines.append(f"🈳 <b>Audio :</b> {', '.join(info['languages'])}")
    runtime = format_runtime(tmdb.get("runtime_mins"))
    if runtime:
        lines.append(f"⏰ <b>Runtime:</b> {runtime}")
    if link:
        download = (f'——— ⬇️ <a href="{html.escape(link, quote=True)}">'
                    "<b>DOWNLOAD LINK</b></a> ⬇️ ———")
    else:
        download = "——— ⬇️ <b>DOWNLOAD LINK</b> ⬇️ ———"
    return ("<blockquote>" + "\n".join(lines) + "</blockquote>\n\n"
            + download)


_DOWNLOAD_LINE_RE = re.compile(
    r"^.*DOWNLOAD LINK.*$", re.MULTILINE)


def ensure_clickable_caption(caption, link):
    """Pending selections created before the clickable-link fix store
    a plain-text DOWNLOAD LINK line in Mongo; repair it at post time
    so tapping an old selection still posts a clickable line."""
    if not caption or not link or "<a href" in caption:
        return caption
    line = (f'——— ⬇️ <a href="{html.escape(link, quote=True)}">'
            "<b>DOWNLOAD LINK</b></a> ⬇️ ———")
    if _DOWNLOAD_LINE_RE.search(caption):
        return _DOWNLOAD_LINE_RE.sub(line, caption, count=1)
    return caption + "\n\n" + line


# ------------------------------------------------------------------
# TMDB lookup: genres + rating + runtime + landscape backdrop only
# ------------------------------------------------------------------

# Fallback when the details call fails: search results carry
# genre_ids only. Movie + TV ids (TMDB standard list).
_GENRE_NAMES = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy",
    80: "Crime", 99: "Documentary", 18: "Drama", 10751: "Family",
    14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music",
    9648: "Mystery", 10749: "Romance", 878: "Science Fiction",
    10770: "TV Movie", 53: "Thriller", 10752: "War", 37: "Western",
    10759: "Action & Adventure", 10762: "Kids", 10763: "News",
    10764: "Reality", 10765: "Sci-Fi & Fantasy", 10766: "Soap",
    10767: "Talk", 10768: "War & Politics",
}


def _tmdb_info_from(best, details, backdrop_override=None):
    """best = search result, details = /movie|tv/{id} or None.
    Rating is TMDB vote_average, labelled IMDb per Joe's format.
    Runtime: movie 'runtime', TV 'episode_run_time' (first value)."""
    src = details or {}
    genres = [g["name"] for g in src.get("genres", []) if g.get("name")]
    if not genres:
        genres = [_GENRE_NAMES[gid] for gid in best.get("genre_ids", [])
                  if gid in _GENRE_NAMES]
    rating = src.get("vote_average", best.get("vote_average"))
    try:
        rating = float(rating) if rating else None
    except (TypeError, ValueError):
        rating = None
    if rating is not None and rating <= 0:
        rating = None
    runtime = src.get("runtime")
    if not runtime:
        ep_times = src.get("episode_run_time") or []
        runtime = ep_times[0] if ep_times else None
    backdrop = (backdrop_override or src.get("backdrop_path")
                or best.get("backdrop_path"))
    return {
        "genres": genres,
        "rating": rating,
        "runtime_mins": runtime,
        "backdrop_url": f"{TMDB_IMAGE_BASE}{backdrop}" if backdrop else None,
    }


def _pick_backdrop_path(images_data):
    """Choose a landscape backdrop from TMDB /images response,
    preferring English backdrops (iso_639_1 == 'en', title text
    burned in -- Joe: title name unna poster) over textless ones,
    even if the textless one is higher voted. Within a language
    group: width >= 1280 first, then vote_average, vote_count,
    width. Portrait images are never returned."""
    backdrops = []
    for img in (images_data or {}).get("backdrops") or []:
        if not img.get("file_path"):
            continue
        width = img.get("width") or 0
        height = img.get("height") or 0
        aspect = img.get("aspect_ratio")
        if not aspect and width and height:
            aspect = width / height
        if not aspect or aspect <= 1.3:
            continue  # landscape only
        backdrops.append(img)
    if not backdrops:
        return None

    def rank(img):
        return (1 if (img.get("width") or 0) >= 1280 else 0,
                img.get("vote_average") or 0,
                img.get("vote_count") or 0,
                img.get("width") or 0)

    english = [i for i in backdrops if i.get("iso_639_1") == "en"]
    pool = english or backdrops
    return max(pool, key=rank)["file_path"]


async def _tmdb_get(session, path, params):
    params = dict(params, api_key=TMDB_API_KEY)
    async with session.get(f"{TMDB_BASE}/{path}", params=params) as resp:
        if resp.status != 200:
            logger.warning("auto_post: TMDB %s -> HTTP %s", path, resp.status)
            return None
        return await resp.json()


async def fetch_tmdb_info(title, year=None, is_series=False):
    """Returns {'genres', 'rating', 'runtime_mins', 'backdrop_url'}
    or None. Landscape only: backdrop_path; poster_path is never
    returned. Details call supplies genres/rating/runtime; search
    result alone still gives genre_ids + vote_average + backdrop."""
    if not TMDB_API_KEY or not title:
        return None
    media = "tv" if is_series else "movie"
    params = {"query": title}
    if year:
        params["first_air_date_year" if is_series else "year"] = year
    timeout = aiohttp.ClientTimeout(total=TMDB_TIMEOUT_S)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            data = await _tmdb_get(session, f"search/{media}", params)
            results = (data or {}).get("results") or []
            if not results and year:  # retry without year filter
                data = await _tmdb_get(session, f"search/{media}",
                                       {"query": title})
                results = (data or {}).get("results") or []
            if not results:
                return None
            best = results[0]
            details = await _tmdb_get(session, f"{media}/{best['id']}", {})
            # Title-text backdrop: /images with English + textless.
            # Failure here only loses the nicer poster, never the post.
            backdrop_override = None
            try:
                images = await _tmdb_get(
                    session, f"{media}/{best['id']}/images",
                    {"include_image_language": "en,null"})
                backdrop_override = _pick_backdrop_path(images)
            except Exception as e:
                logger.warning("auto_post: TMDB images failed: %s", e)
            return _tmdb_info_from(best, details,
                                   backdrop_override=backdrop_override)
    except Exception as e:
        logger.warning("auto_post: TMDB lookup failed for %r: %s", title, e)
        return None


# ------------------------------------------------------------------
# Storage: Mongo collections via existing db handle, in-memory
# fallback if DB unavailable (tests / DB down). Collections:
#   auto_post_channels {_id: channel_id, name}
#   auto_post_pending  {_id: pid, range_key, ids, link, caption,
#                       backdrop_url, title, expires_at}
#   auto_posts         {_id: "<range>@<channel>", channel}
# ------------------------------------------------------------------

_posted_ranges = set()
_channels_mem = {}   # channel_id -> name
_pending_mem = {}    # pid -> doc
_processing = set()  # pids with a tap in flight (double-tap guard)
_last_hint_at = 0.0
PENDING_TTL_S = 24 * 3600
HINT_THROTTLE_S = 3600


def _coll(name):
    try:
        from database.database import db
        return db.database[name]
    except Exception:
        return None


async def _already_posted(range_key, channel_id):
    key = f"{range_key}@{channel_id}"
    if key in _posted_ranges:
        return True
    coll = _coll("auto_posts")
    if coll is None:
        return False
    try:
        return await coll.find_one({"_id": key}) is not None
    except Exception:
        return False


async def _mark_posted(range_key, channel_id):
    key = f"{range_key}@{channel_id}"
    _posted_ranges.add(key)
    coll = _coll("auto_posts")
    if coll is not None:
        try:
            await coll.update_one({"_id": key},
                                  {"$set": {"channel": channel_id}},
                                  upsert=True)
        except Exception as e:
            logger.warning("auto_post: could not record post %s: %s", key, e)


# ------------------------------------------------------------------
# Post-channel list (DB)
# ------------------------------------------------------------------

_CHANNEL_ID_RE = re.compile(r"^-100\d{5,}$|^-?\d{5,15}$")


def valid_channel_id(raw):
    """Channel IDs are -100xxxxxxxxxx; plain numeric also accepted
    (Joe may paste without -100). Returns int or None."""
    raw = str(raw).strip()
    if not _CHANNEL_ID_RE.match(raw):
        return None
    return int(raw)


async def list_post_channels(client=None):
    """[{id, name}] from DB (memory fallback). Seeds the list from
    AUTO_POST_CHANNEL config when empty (back-compat with the
    single-channel setup), fetching its title when possible."""
    channels = []
    coll = _coll("auto_post_channels")
    if coll is not None:
        try:
            docs = await coll.find().to_list(length=None)
            channels = [{"id": d["_id"], "name": d.get("name") or str(d["_id"])}
                        for d in docs]
        except Exception as e:
            logger.warning("auto_post: channel list DB read failed: %s", e)
    if not channels and _channels_mem:
        channels = [{"id": cid, "name": name}
                    for cid, name in _channels_mem.items()]
    if not channels and AUTO_POST_CHANNEL:
        name = await _fetch_channel_title(client, AUTO_POST_CHANNEL)
        await add_post_channel(AUTO_POST_CHANNEL, name)
        channels = [{"id": AUTO_POST_CHANNEL,
                     "name": name or str(AUTO_POST_CHANNEL)}]
    return channels


async def add_post_channel(channel_id, name=None):
    name = name or str(channel_id)
    _channels_mem[channel_id] = name
    coll = _coll("auto_post_channels")
    if coll is not None:
        try:
            await coll.update_one({"_id": channel_id},
                                  {"$set": {"name": name}}, upsert=True)
        except Exception as e:
            logger.warning("auto_post: channel save failed: %s", e)
    return {"id": channel_id, "name": name}


async def del_post_channel(channel_id):
    existed = _channels_mem.pop(channel_id, None) is not None
    coll = _coll("auto_post_channels")
    if coll is not None:
        try:
            res = await coll.delete_one({"_id": channel_id})
            existed = existed or bool(getattr(res, "deleted_count", 0))
        except Exception as e:
            logger.warning("auto_post: channel delete failed: %s", e)
    return existed


async def _fetch_channel_title(client, channel_id):
    if client is None:
        return None
    try:
        chat = await client.get_chat(channel_id)
        return getattr(chat, "title", None) or getattr(chat, "first_name", None)
    except Exception:
        return None


async def _bot_can_post(client, channel_id):
    """True/False/None(unknown). Bot must be admin with post
    permission in the channel."""
    try:
        me = await client.get_me()
        member = await client.get_chat_member(channel_id, me.id)
        status = str(getattr(member, "status", "")).lower()
        if "owner" in status:
            return True
        if "admin" not in status:
            return False
        priv = getattr(member, "privileges", None)
        can = getattr(priv, "can_post_messages", None)
        return True if can is None else bool(can)
    except Exception:
        return None


# ------------------------------------------------------------------
# Pending selections
# ------------------------------------------------------------------

def _pending_id(range_key):
    return hashlib.sha1(range_key.encode()).hexdigest()[:10]


async def _save_pending(doc):
    _pending_mem[doc["_id"]] = doc
    coll = _coll("auto_post_pending")
    if coll is not None:
        try:
            await coll.update_one({"_id": doc["_id"]},
                                  {"$set": doc}, upsert=True)
        except Exception as e:
            logger.warning("auto_post: pending save failed: %s", e)


async def _load_pending(pid):
    coll = _coll("auto_post_pending")
    if coll is not None:
        try:
            doc = await coll.find_one({"_id": pid})
            if doc:
                return doc
        except Exception:
            pass
    return _pending_mem.get(pid)


async def _delete_pending(pid):
    _pending_mem.pop(pid, None)
    coll = _coll("auto_post_pending")
    if coll is not None:
        try:
            await coll.delete_one({"_id": pid})
        except Exception:
            pass


# ------------------------------------------------------------------
# Sender
# ------------------------------------------------------------------

async def _send_with_floodwait_retry(coro_factory):
    try:
        return await coro_factory()
    except FloodWait as e:
        wait = int(getattr(e, "value", 5)) + 2
        logger.warning("auto_post: FloodWait %ss, retrying once", wait)
        await asyncio.sleep(wait)
        return await coro_factory()


def _post_markup(link):
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🚀 GET YOUR FILES 🚀", url=link)]])


def _botapi_payload(channel_id, caption, backdrop_url, link):
    """Bot API payload with a blue (style=primary) button. Pyrofork
    2.3.61/2.3.69 InlineKeyboardButton has no style support, so the
    channel post goes through Bot API HTTP; pyrofork is fallback."""
    markup = {"inline_keyboard": [[{
        "text": "🚀 GET YOUR FILES 🚀", "url": link,
        "style": "primary"}]]}
    if backdrop_url:
        return "sendPhoto", {"chat_id": channel_id, "photo": backdrop_url,
                             "caption": caption, "parse_mode": "HTML",
                             "reply_markup": markup}
    return "sendMessage", {"chat_id": channel_id, "text": caption,
                           "parse_mode": "HTML", "reply_markup": markup,
                           "link_preview_options": {"is_disabled": True}}


async def _send_post_botapi(channel_id, caption, backdrop_url, link):
    method, payload = _botapi_payload(channel_id, caption,
                                      backdrop_url, link)
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/{method}"
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(url, json=payload) as resp:
            data = await resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Bot API {method} failed: "
                           f"{data.get('description', data)}")
    from types import SimpleNamespace
    return SimpleNamespace(id=data["result"]["message_id"], link=None)


async def _send_post(client, channel_id, caption, backdrop_url, link):
    if TG_BOT_TOKEN:
        try:
            return await _send_post_botapi(channel_id, caption,
                                           backdrop_url, link)
        except Exception as e:
            logger.warning("auto_post: Bot API post failed (%s), "
                           "falling back to pyrofork (default colour)", e)
    if backdrop_url:
        return await _send_with_floodwait_retry(lambda: client.send_photo(
            channel_id, photo=backdrop_url, caption=caption,
            reply_markup=_post_markup(link),
            parse_mode=ParseMode.HTML))
    return await _send_with_floodwait_retry(lambda: client.send_message(
        channel_id, caption, reply_markup=_post_markup(link),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True))


async def _post_to_channel(client, pending, channel_id):
    """Returns (ok, detail). Duplicate guard per batch+channel."""
    range_key = pending["range_key"]
    if await _already_posted(range_key, channel_id):
        return False, "already posted"
    try:
        sent = await _send_post(client, channel_id,
                                ensure_clickable_caption(
                                    pending["caption"], pending["link"]),
                                pending.get("backdrop_url"), pending["link"])
    except Exception as e:
        logger.exception("auto_post: post to %s failed (bot admin with "
                         "post permission?): %s", channel_id, e)
        return False, str(e)
    await _mark_posted(range_key, channel_id)
    post_link = getattr(sent, "link", None)
    if not post_link and str(channel_id).startswith("-100") \
            and getattr(sent, "id", None):
        post_link = f"https://t.me/c/{str(channel_id)[4:]}/{sent.id}"
    return True, post_link


def _selection_markup(pid, channels):
    rows = [[InlineKeyboardButton(f"📢 {c['name']}",
                                  callback_data=f"apost:{pid}:{c['id']}")]
            for c in channels]
    if len(channels) > 1:
        rows.append([InlineKeyboardButton(
            "✅ All Channels", callback_data=f"apost:{pid}:all")])
    rows.append([InlineKeyboardButton(
        "❌ Cancel", callback_data=f"apost:{pid}:cancel")])
    return InlineKeyboardMarkup(rows)


async def auto_post(client, db_chat_id, ids, file_count, link):
    """Batch closed: PM the owner channel-selection buttons.
    Best-effort, never raises into auto_batch. Returns True if the
    selection PM was sent."""
    global _last_hint_at
    if not _state["enabled"]:
        return False
    range_key = f"{db_chat_id}:{min(ids)}-{max(ids)}"
    pid = _pending_id(range_key)
    try:
        existing = await _load_pending(pid)
        if existing and existing.get("expires_at", 0) > time.time():
            logger.info("auto_post: selection already pending for %s",
                        range_key)
            return False

        channels = await list_post_channels(client)
        if not channels:
            logger.warning("auto_post: no post channels configured; "
                           "owner should /addpostchannel <id>")
            if time.time() - _last_hint_at > HINT_THROTTLE_S:
                _last_hint_at = time.time()
                try:
                    await client.send_message(
                        OWNER_ID,
                        "📢 Auto post: no post channels added yet.\n"
                        "Add one with <code>/addpostchannel -100xxxxxxxxxx</code> "
                        "(bot must be admin there), then batches will ask "
                        "you to select the channel here.")
                except Exception:
                    pass
            return False

        messages = await client.get_messages(db_chat_id, ids)
        if not isinstance(messages, (list, tuple)):
            messages = [messages]
        texts, caption_texts = [], []
        for msg in messages:
            if msg is None:
                continue
            media = (getattr(msg, "document", None)
                     or getattr(msg, "video", None)
                     or getattr(msg, "audio", None))
            if media is None:
                continue
            if getattr(msg, "caption", None):
                texts.append(msg.caption)
                caption_texts.append(msg.caption)
            if getattr(media, "file_name", None):
                texts.append(media.file_name)
        if not texts:
            logger.warning("auto_post: no file captions for %s", range_key)
            return False

        info = parse_media_info(texts, audio_texts=caption_texts or None)
        tmdb = await fetch_tmdb_info(info["title"], info["year"],
                                     info["is_series"])
        backdrop_url = tmdb["backdrop_url"] if tmdb else None
        caption = build_caption(info, tmdb, link)

        pending = {
            "_id": pid,
            "range_key": range_key,
            "db_chat_id": db_chat_id,
            "ids": list(ids),
            "file_count": file_count,
            "link": link,
            "caption": caption,
            "backdrop_url": backdrop_url,
            "title": info["display_title"],
            "created_at": time.time(),
            "expires_at": time.time() + PENDING_TTL_S,
        }
        await _save_pending(pending)

        preview = (caption + "\n\n📢 <b>Post ae channel lo ravali? "
                   "Select cheyyi:</b>")
        markup = _selection_markup(pid, channels)
        if backdrop_url:
            await _send_with_floodwait_retry(lambda: client.send_photo(
                OWNER_ID, photo=backdrop_url, caption=preview,
                reply_markup=markup, parse_mode=ParseMode.HTML))
        else:
            await _send_with_floodwait_retry(lambda: client.send_message(
                OWNER_ID, preview, reply_markup=markup,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True))
        logger.info("auto_post: selection PM sent for %r (%d channels)",
                    info["display_title"], len(channels))
        return True
    except Exception as e:
        logger.exception("auto_post: selection PM failed: %s", e)
        return False


# ------------------------------------------------------------------
# Selection callback + channel management commands
# ------------------------------------------------------------------

async def _is_admin_user(user_id):
    if user_id == OWNER_ID:
        return True
    try:
        from database.database import db
        return await db.admin_exist(user_id)
    except Exception:
        return False


async def _edit_pm(message, text):
    try:
        if getattr(message, "photo", None):
            await message.edit_caption(text, reply_markup=None)
        else:
            await message.edit_text(text, reply_markup=None,
                                    disable_web_page_preview=True)
    except Exception as e:
        logger.warning("auto_post: PM edit failed: %s", e)


@Bot.on_callback_query(filters.regex(r"^apost:"))
async def autopost_callback(client, callback):
    try:
        _, pid, action = callback.data.split(":", 2)
    except Exception:
        return
    user_id = getattr(getattr(callback, "from_user", None), "id", None)
    if not await _is_admin_user(user_id):
        await callback.answer("Admins only.", show_alert=True)
        return
    if pid in _processing:
        await callback.answer("Posting… wait cheyyi.")
        return
    pending = await _load_pending(pid)
    if not pending:
        await callback.answer("Ee selection expired / already done.",
                              show_alert=True)
        return
    if pending.get("expires_at", 0) <= time.time():
        await _delete_pending(pid)
        await callback.answer("Selection expired (24h).", show_alert=True)
        await _edit_pm(callback.message,
                       f"⌛ Expired: {html.escape(pending.get('title',''))}")
        return

    if action == "cancel":
        await _delete_pending(pid)
        await callback.answer("Cancelled.")
        await _edit_pm(callback.message,
                       f"❌ Cancelled: {html.escape(pending.get('title',''))}")
        return

    _processing.add(pid)
    try:
        channels = await list_post_channels(client)
        by_id = {c["id"]: c for c in channels}
        if action == "all":
            targets = channels
        else:
            cid = valid_channel_id(action)
            targets = [by_id[cid]] if cid in by_id else []
        if not targets:
            await callback.answer("Channel list lo ledu, malli add cheyyi.",
                                  show_alert=True)
            return
        await callback.answer("Posting…")
        results = []
        for ch in targets:
            ok, detail = await _post_to_channel(client, pending, ch["id"])
            if ok:
                results.append(f"✅ {html.escape(ch['name'])}"
                               + (f"\n{detail}" if detail else ""))
            else:
                results.append(f"❌ {html.escape(ch['name'])}: "
                               f"{html.escape(str(detail))}")
        await _delete_pending(pid)
        await _edit_pm(
            callback.message,
            f"📢 <b>{html.escape(pending.get('title',''))}</b>\n"
            + "\n".join(results))
    finally:
        _processing.discard(pid)


@Bot.on_message(
    filters.private & admin & filters.command(["addpostchannel", "autopostchannel", "addpostchannell"]), group=-1
)
async def addpostchannel_cmd(client: Client, message: Message):
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 2 or valid_channel_id(parts[1]) is None:
        await message.reply_text(
            "Usage: <code>/addpostchannel -100xxxxxxxxxx [name]</code>")
        return
    channel_id = valid_channel_id(parts[1])
    name = parts[2].strip() if len(parts) > 2 else None
    if not name:
        name = await _fetch_channel_title(client, channel_id)
    await add_post_channel(channel_id, name)
    can = await _bot_can_post(client, channel_id)
    warn = ""
    if can is False:
        warn = ("\n⚠️ Bot aa channel lo admin/post permission ledu — "
                "mundu bot ni admin cheyyi, lekunte post fail avthundhi.")
    elif can is None:
        warn = "\n⚠️ Bot admin ga undha confirm cheyyalekapoyanu, check chesuko."
    await message.reply_text(
        f"✅ Post channel added: <b>{html.escape(name or str(channel_id))}</b> "
        f"(<code>{channel_id}</code>){warn}")


@Bot.on_message(
    filters.private & admin & filters.command("delpostchannel"), group=-1
)
async def delpostchannel_cmd(client: Client, message: Message):
    parts = (message.text or "").split()
    if len(parts) < 2 or valid_channel_id(parts[1]) is None:
        await message.reply_text(
            "Usage: <code>/delpostchannel -100xxxxxxxxxx</code>")
        return
    channel_id = valid_channel_id(parts[1])
    removed = await del_post_channel(channel_id)
    await message.reply_text(
        f"🗑 Removed <code>{channel_id}</code>." if removed
        else f"Channel <code>{channel_id}</code> list lo ledu.")


@Bot.on_message(
    filters.private & admin & filters.command(["postchannels", "postchannel"]), group=-1
)
async def postchannels_cmd(client: Client, message: Message):
    channels = await list_post_channels(client)
    if not channels:
        await message.reply_text(
            "Post channels levu. Add cheyyi: "
            "<code>/addpostchannel -100xxxxxxxxxx</code>")
        return
    lines = ["📢 <b>Post channels:</b>"]
    for c in channels:
        mark = " (config default)" if c["id"] == AUTO_POST_CHANNEL else ""
        lines.append(f"• {html.escape(c['name'])} "
                     f"(<code>{c['id']}</code>){mark}")
    await message.reply_text("\n".join(lines))


@Bot.on_message(
    filters.private & admin & filters.command("autopost"), group=-1
)
async def autopost_toggle(client: Client, message: Message):
    parts = (message.text or "").split()
    arg = parts[1].lower() if len(parts) > 1 else ""
    if arg in ("on", "off"):
        _state["enabled"] = arg == "on"
    status = "ON" if _state["enabled"] else "OFF"
    channel = AUTO_POST_CHANNEL or "not set (AUTO_POST_CHANNEL)"
    channels = await list_post_channels(client)
    await message.reply_text(
        f"Auto post is <b>{status}</b> (channel: <code>{channel}</code>, "
        f"post channels: {len(channels)}).\n"
        "Usage: <code>/autopost on</code> | <code>/autopost off</code>\n"
        "Channels: <code>/postchannels</code> · "
        "<code>/addpostchannel -100xx</code> · "
        "<code>/delpostchannel -100xx</code>"
    )
