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
# Poster is automatic and landscape-only. First choice is the
# public @BlazePosters channel (Joe): its posts carry landscape
# backdrop links with the title art for latest OTT titles, found by
# scraping the public preview search (t.me/s/BlazePosters?q=title)
# -- bot needs no admin/member access there. Fallback is TMDB,
# preferring an English backdrop with the title text on it (TMDB
# /images, iso_639_1=en) over a textless backdrop; portrait
# poster_path is never used. If neither has a backdrop, the post
# is text-only and unknown rating/genre/runtime lines are omitted.
# Genre/rating/runtime still come from TMDB when available.
# Auto-post failure never blocks the DB-channel batch link: the caller
# in auto_batch.py wraps this in try/except, and everything here is
# best-effort with bounded timeouts.

import asyncio
import hashlib
import html
import os
import time
import logging
import re
from urllib.parse import quote_plus, urlparse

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
try:
    from config import BLAZE_POSTERS_ENABLED, BLAZE_POSTERS_CHANNEL
except Exception:  # config without the vars: env/defaults (Joe's
    # config.py edits are never overwritten by this feature)
    BLAZE_POSTERS_ENABLED = os.environ.get(
        "BLAZE_POSTERS_ENABLED", "True").lower() in ("true", "1", "yes")
    BLAZE_POSTERS_CHANNEL = os.environ.get(
        "BLAZE_POSTERS_CHANNEL", "BlazePosters")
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
# BlazePosters backdrop source (Joe): public channel posts latest
# OTT landscape backdrop links (title art) as
#   <backdrop URL>
#   Portrait : Click Here
#   Title (Year)
# Scraped via the public preview search t.me/s/<channel>?q=<title>;
# bot needs no admin/member access in that channel. Any failure
# (timeout, format change, no exact match) falls back to TMDB and
# never blocks the post.
# ------------------------------------------------------------------

BLAZE_TIMEOUT_S = 10
BLAZE_CACHE_TTL_S = 6 * 3600        # hit
BLAZE_NEGATIVE_TTL_S = 30 * 60      # miss (channel may post later)
BLAZE_CACHE_MAX = 200
_blaze_cache = {}  # (norm_title, year, is_series) -> (expires_at, url|None)

_BLAZE_UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")
_BLAZE_MSG_SPLIT_RE = re.compile(r"tgme_widget_message_wrap")
_BLAZE_TEXT_RE = re.compile(
    r"tgme_widget_message_text[^>]*>(.*?)</div>", re.DOTALL)
_BLAZE_ANCHOR_RE = re.compile(
    r'<a\s+[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL | re.IGNORECASE)
_BLAZE_BOLD_RE = re.compile(r"<b>(.*?)</b>", re.DOTALL | re.IGNORECASE)
_BLAZE_TAG_RE = re.compile(r"<[^>]+>")
# Season suffixes on series posts: "Title Season 1", "Title - Season 2"
_BLAZE_SEASON_RE = re.compile(
    r"[\s\-–—:]*\b(?:season|s)\s*0*\d{1,2}\b.*$", re.IGNORECASE)
_BLAZE_KNOWN_CDN = ("nflxso.net", "media-amazon.com", "sonyliv.com",
                    "hotstar.com", "hulu.com", "ibb.co", "district.in",
                    "zee5.com", "jiocinema.com", "aha.video",
                    "sunxt.com", "etvwin.com")


def _blaze_norm_title(text):
    """Lowercase, drop year/season suffix + punctuation, collapse
    spaces. Hindi/other-script title variants simply won't equal
    the English query title, so they are skipped naturally."""
    text = html.unescape(_BLAZE_TAG_RE.sub(" ", text or ""))
    text = re.sub(r"\(\s*(?:19|20)\d{2}\s*\)", " ", text)
    text = _BLAZE_SEASON_RE.sub("", text)
    text = re.sub(r"[^\w\s]", " ", text.lower(), flags=re.UNICODE)
    return " ".join(text.split())


def _blaze_year_of(text):
    m = re.search(r"\(\s*((?:19|20)\d{2})\s*\)", text or "")
    return m.group(1) if m else None


def _blaze_valid_backdrop(url):
    """https image URL, not a t.me/telesco thumb, not portrait."""
    if not url or len(url) > 2000:
        return False
    url = html.unescape(url.strip())
    if "portrait" in url.lower():
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    host = parsed.netloc.lower()
    if host in ("t.me", "telegram.me") or host.endswith("telesco.pe"):
        return False
    path = parsed.path.lower()
    if path.endswith((".jpg", ".jpeg", ".png", ".webp")):
        return True
    # Extension-less CDN art (Hotstar -h, Hulu artwork, ...).
    return any(host == cdn or host.endswith("." + cdn)
               for cdn in _BLAZE_KNOWN_CDN)


def _blaze_landscape_score(url):
    low = url.lower()
    score = 0
    if "1920" in low and "1080" in low:
        score += 3
    if "landscape" in low:
        score += 3
    if low.rstrip("/").endswith("-h") or "-h?" in low:  # Hotstar horiz.
        score += 2
    # OTT CDN art (title logo) beats generic image-host uploads.
    if any(cdn in low for cdn in _BLAZE_KNOWN_CDN if cdn != "ibb.co"):
        score += 2
    return score


def parse_blaze_results(page_html, title, year=None, is_series=False):
    """Pick the backdrop URL for title/year from a t.me/s search
    page. Exact normalized title match required. Year: exact match
    preferred, no-year next, off-by-one last (release vs OTT year
    differs in practice, e.g. file 'Bad Day (2026)' vs channel post
    'Bad Day (2027)'); bigger year gaps are rejected -> TMDB
    fallback. Among duplicates, landscape-looking URLs win, then
    page order. Returns URL or None."""
    if not page_html or not title:
        return None
    want = _blaze_norm_title(title)
    if not want:
        return None
    candidates = []  # (landscape_score, -order, url)
    blocks = _BLAZE_MSG_SPLIT_RE.split(page_html)[1:]
    for order, block in enumerate(blocks):
        m = _BLAZE_TEXT_RE.search(block)
        if not m:
            continue
        text_html = m.group(1)
        anchors = _BLAZE_ANCHOR_RE.findall(text_html)
        # Title = bold segments that are not URLs / Portrait label.
        bold_parts = []
        for bold in _BLAZE_BOLD_RE.findall(text_html):
            plain = html.unescape(_BLAZE_TAG_RE.sub("", bold)).strip()
            if (not plain or plain.startswith("http")
                    or plain.lower().startswith("portrait")
                    or plain.lower() == "click here"):
                continue
            bold_parts.append(plain)
        post_title = " ".join(bold_parts)
        if not post_title:
            # Fallback: visible text minus URLs and Portrait line.
            plain = html.unescape(_BLAZE_TAG_RE.sub(" ", text_html))
            plain = re.sub(r"https?://\S+", " ", plain)
            plain = re.sub(r"Portrait\s*:?\s*Click Here", " ", plain,
                           flags=re.IGNORECASE)
            post_title = " ".join(plain.split())
        if _blaze_norm_title(post_title) != want:
            continue
        post_year = _blaze_year_of(post_title)
        if year and post_year:
            gap = abs(int(year) - int(post_year))
            if gap > 1:
                continue  # wrong year: reject, TMDB fallback
            year_rank = 2 if gap == 0 else 0
        else:
            year_rank = 1
        for href, inner in anchors:
            inner_plain = html.unescape(
                _BLAZE_TAG_RE.sub("", inner)).strip()
            if inner_plain.lower() == "click here":
                continue  # Portrait link, never the backdrop
            url = html.unescape(href.strip())
            if _blaze_valid_backdrop(url):
                candidates.append((year_rank,
                                   _blaze_landscape_score(url),
                                   -order, url))
                break  # first valid backdrop link in the post
    if not candidates:
        return None
    return max(candidates)[3]


async def fetch_blaze_backdrop(title, year=None, is_series=False):
    """Backdrop URL from @BlazePosters public search, or None.
    In-memory cache (hit 6h, miss 30m, bounded). Never raises."""
    if not BLAZE_POSTERS_ENABLED or not title:
        return None
    key = (_blaze_norm_title(title), str(year or ""), bool(is_series))
    now = time.time()
    hit = _blaze_cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    url = None
    try:
        channel = str(BLAZE_POSTERS_CHANNEL).strip().lstrip("@") \
            or "BlazePosters"
        search_url = (f"https://t.me/s/{channel}"
                      f"?q={quote_plus(title)}")
        timeout = aiohttp.ClientTimeout(total=BLAZE_TIMEOUT_S)
        headers = {"User-Agent": _BLAZE_UA}
        async with aiohttp.ClientSession(timeout=timeout,
                                         headers=headers) as session:
            async with session.get(search_url) as resp:
                if resp.status == 200:
                    page = (await resp.text())[:2_000_000]
                    url = parse_blaze_results(page, title, year,
                                              is_series)
                else:
                    logger.warning("auto_post: BlazePosters search "
                                   "HTTP %s", resp.status)
    except Exception as e:
        logger.warning("auto_post: BlazePosters lookup failed for "
                       "%r: %s", title, e)
        url = None
    if len(_blaze_cache) >= BLAZE_CACHE_MAX:
        expired = [k for k, v in _blaze_cache.items() if v[0] <= now]
        for k in expired or list(_blaze_cache)[:50]:
            _blaze_cache.pop(k, None)
    ttl = BLAZE_CACHE_TTL_S if url else BLAZE_NEGATIVE_TTL_S
    _blaze_cache[key] = (now + ttl, url)
    if url:
        logger.info("auto_post: BlazePosters backdrop for %r", title)
    return url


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
# Every await on the selection-tap path is bounded: an unbounded
# Mongo / peer-resolve / photo-URL fetch used to leave the tap
# hanging with no log line and no PM edit (Joe, 2026-12-15).
DB_TIMEOUT_S = 10
PERMISSION_TIMEOUT_S = 10
POST_TIMEOUT_S = 50
EDIT_TIMEOUT_S = 15


async def _bounded(coro, timeout, label):
    try:
        return await asyncio.wait_for(coro, timeout)
    except asyncio.TimeoutError:
        logger.warning("auto_post: %s timed out after %ss", label, timeout)
        raise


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
        return await _bounded(coll.find_one({"_id": key}),
                              DB_TIMEOUT_S, "already-posted check") is not None
    except Exception:
        return False


async def _mark_posted(range_key, channel_id):
    key = f"{range_key}@{channel_id}"
    _posted_ranges.add(key)
    coll = _coll("auto_posts")
    if coll is not None:
        try:
            await _bounded(coll.update_one(
                {"_id": key}, {"$set": {"channel": channel_id}},
                upsert=True), DB_TIMEOUT_S, "mark posted")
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
            docs = await _bounded(coll.find().to_list(length=None),
                                  DB_TIMEOUT_S, "channel list")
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
    # Raw-ID button labels mean the title fetch failed when the
    # channel was added (peer unknown then). Retry now that the
    # bot may be admin; Bot API getChat works by numeric ID.
    if client is not None:
        for ch in channels:
            if ch["name"] == str(ch["id"]):
                title = await _fetch_channel_title(client, ch["id"])
                if title:
                    ch["name"] = title
                    await add_post_channel(ch["id"], title)
    return channels


async def add_post_channel(channel_id, name=None):
    name = name or str(channel_id)
    _channels_mem[channel_id] = name
    coll = _coll("auto_post_channels")
    if coll is not None:
        try:
            await _bounded(coll.update_one(
                {"_id": channel_id}, {"$set": {"name": name}},
                upsert=True), DB_TIMEOUT_S, "channel save")
        except Exception as e:
            logger.warning("auto_post: channel save failed: %s", e)
    return {"id": channel_id, "name": name}


async def del_post_channel(channel_id):
    existed = _channels_mem.pop(channel_id, None) is not None
    coll = _coll("auto_post_channels")
    if coll is not None:
        try:
            res = await _bounded(coll.delete_one({"_id": channel_id}),
                                 DB_TIMEOUT_S, "channel delete")
            existed = existed or bool(getattr(res, "deleted_count", 0))
        except Exception as e:
            logger.warning("auto_post: channel delete failed: %s", e)
    return existed


async def _botapi_call(method, payload, timeout=10):
    """Bot API call by numeric chat ID (works even when pyrofork
    has no cached peer for the channel). Returns result or None;
    never logs the token."""
    if not TG_BOT_TOKEN:
        return None
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/{method}"
    try:
        async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.post(url, json=payload) as resp:
                data = await resp.json()
        if data.get("ok"):
            return data.get("result")
        logger.warning("auto_post: Bot API %s failed: %s",
                       method, data.get("description"))
    except Exception as e:
        logger.warning("auto_post: Bot API %s error: %s", method, e)
    return None


async def _fetch_channel_title(client, channel_id):
    if client is not None:
        try:
            chat = await _bounded(client.get_chat(channel_id),
                                  PERMISSION_TIMEOUT_S, "get_chat")
            title = (getattr(chat, "title", None)
                     or getattr(chat, "first_name", None))
            if title:
                return title
        except Exception:
            pass
    result = await _botapi_call("getChat", {"chat_id": channel_id})
    if result:
        return result.get("title") or result.get("first_name")
    return None


async def _bot_can_post(client, channel_id):
    """True/False/None(unknown). Bot must be admin with post
    permission in the channel."""
    try:
        me = await _bounded(client.get_me(), PERMISSION_TIMEOUT_S,
                            "get_me")
        member = await _bounded(client.get_chat_member(channel_id, me.id),
                                PERMISSION_TIMEOUT_S, "get_chat_member")
        status = str(getattr(member, "status", "")).lower()
        if "owner" in status or "creator" in status:
            return True
        if "admin" not in status:
            return False
        priv = getattr(member, "privileges", None)
        can = getattr(priv, "can_post_messages", None)
        return True if can is None else bool(can)
    except Exception:
        pass
    # Pyrofork peer unknown is common for channels the bot was
    # added to but never saw an update from; Bot API by numeric
    # ID still answers. Bot ID is the token prefix (not logged).
    bot_id = str(TG_BOT_TOKEN).split(":", 1)[0]
    if bot_id.isdigit():
        result = await _botapi_call(
            "getChatMember",
            {"chat_id": channel_id, "user_id": int(bot_id)})
        if result:
            status = str(result.get("status", "")).lower()
            if status in ("creator",):
                return True
            if status != "administrator":
                return False
            can = result.get("can_post_messages")
            return True if can is None else bool(can)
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
            await _bounded(coll.update_one(
                {"_id": doc["_id"]}, {"$set": doc}, upsert=True),
                DB_TIMEOUT_S, "pending save")
        except Exception as e:
            logger.warning("auto_post: pending save failed: %s", e)


async def _load_pending(pid):
    coll = _coll("auto_post_pending")
    if coll is not None:
        try:
            doc = await _bounded(coll.find_one({"_id": pid}),
                                 DB_TIMEOUT_S, "pending load")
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
            await _bounded(coll.delete_one({"_id": pid}),
                           DB_TIMEOUT_S, "pending delete")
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
        if wait > 30:
            logger.warning("auto_post: FloodWait %ss too long, giving up",
                           wait)
            raise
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
            logger.info("auto_post: posting to %s via Bot API", channel_id)
            return await _send_post_botapi(channel_id, caption,
                                           backdrop_url, link)
        except Exception as e:
            logger.warning("auto_post: Bot API post failed (%s), "
                           "falling back to pyrofork (default colour)", e)
    logger.info("auto_post: posting to %s via pyrofork", channel_id)
    if backdrop_url:
        # Bounded: pyrofork downloads the photo URL itself and a
        # slow CDN / unknown peer must not hang the tap forever.
        return await _bounded(_send_with_floodwait_retry(
            lambda: client.send_photo(
                channel_id, photo=backdrop_url, caption=caption,
                reply_markup=_post_markup(link),
                parse_mode=ParseMode.HTML)),
            30, "pyrofork send_photo")
    return await _bounded(_send_with_floodwait_retry(
        lambda: client.send_message(
            channel_id, caption, reply_markup=_post_markup(link),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True)),
        30, "pyrofork send_message")


async def _post_to_channel(client, pending, channel_id):
    """Returns (ok, detail). Duplicate guard per batch+channel."""
    range_key = pending["range_key"]
    if await _already_posted(range_key, channel_id):
        logger.info("auto_post: %s already posted to %s",
                    range_key, channel_id)
        return False, "already posted"
    can = await _bot_can_post(client, channel_id)
    if can is False:
        logger.warning("auto_post: bot cannot post to %s "
                       "(not admin / no post permission)", channel_id)
        return False, ("bot aa channel lo admin/post permission ledu, "
                       "bot ni admin chesi malli tap cheyyi")
    try:
        sent = await _bounded(_send_post(
            client, channel_id,
            ensure_clickable_caption(pending["caption"], pending["link"]),
            pending.get("backdrop_url"), pending["link"]),
            POST_TIMEOUT_S, f"post to {channel_id}")
    except Exception as e:
        logger.exception("auto_post: post to %s failed (bot admin with "
                         "post permission?): %s", channel_id, e)
        return False, f"{type(e).__name__}: {e}".strip(": ")[:300]
    logger.info("auto_post: posted %s to %s", range_key, channel_id)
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
        # BlazePosters backdrop first (title art, Joe); TMDB still
        # supplies genre/rating/runtime and the poster fallback.
        # Both are best-effort and run together.
        blaze_url, tmdb = await asyncio.gather(
            fetch_blaze_backdrop(info["title"], info["year"],
                                 info["is_series"]),
            fetch_tmdb_info(info["title"], info["year"],
                            info["is_series"]),
            return_exceptions=True)
        if isinstance(blaze_url, Exception):
            logger.warning("auto_post: BlazePosters failed: %s", blaze_url)
            blaze_url = None
        if isinstance(tmdb, Exception):
            logger.warning("auto_post: TMDB failed: %s", tmdb)
            tmdb = None
        backdrop_url = blaze_url or (tmdb["backdrop_url"] if tmdb else None)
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
        return await _bounded(db.admin_exist(user_id), 5, "admin check")
    except Exception:
        return False


async def _edit_pm(message, text, markup=None):
    try:
        if getattr(message, "photo", None):
            await _bounded(message.edit_caption(text, reply_markup=markup),
                           EDIT_TIMEOUT_S, "PM edit")
        else:
            await _bounded(message.edit_text(
                text, reply_markup=markup,
                disable_web_page_preview=True),
                EDIT_TIMEOUT_S, "PM edit")
    except Exception as e:
        logger.warning("auto_post: PM edit failed: %s", e)


async def _answer(callback, text, show_alert=False):
    """Answer a tap; a failed answer (expired query id) must
    never kill the handler or leave it silent in logs."""
    try:
        await _bounded(callback.answer(text, show_alert=show_alert),
                       EDIT_TIMEOUT_S, "callback answer")
    except Exception as e:
        logger.warning("auto_post: callback answer failed: %s", e)


# group=-1 is load-bearing: plugins/cbb.py registers a catch-all
# @Bot.on_callback_query() with no filter in the default group 0.
# Pyrogram runs at most one handler per group for an update, so
# this handler must run in an earlier group or the catch-all can
# swallow apost: taps silently (no answer, no log, stuck PM --
# Joe 2026-12-15). Same reason the commands below use group=-1.
@Bot.on_callback_query(filters.regex(r"^apost:"), group=-1)
async def autopost_callback(client, callback):
    data = getattr(callback, "data", "") or ""
    user_id = getattr(getattr(callback, "from_user", None), "id", None)
    logger.info("auto_post: selection tap data=%r user=%s", data, user_id)
    try:
        try:
            _, pid, action = data.split(":", 2)
        except Exception:
            logger.warning("auto_post: bad selection data %r", data)
            await _answer(callback, "Bad selection, malli try cheyyi.",
                          show_alert=True)
            return
        if not await _is_admin_user(user_id):
            logger.warning("auto_post: non-admin tap user=%s", user_id)
            await _answer(callback, "Admins only.", show_alert=True)
            return
        if pid in _processing:
            logger.info("auto_post: tap already processing pid=%s", pid)
            await _answer(callback, "Posting… wait cheyyi.")
            return
        pending = await _load_pending(pid)
        if not pending:
            logger.warning("auto_post: pending not found pid=%s", pid)
            await _answer(callback, "Ee selection expired / already done.",
                          show_alert=True)
            return
        if pending.get("expires_at", 0) <= time.time():
            await _delete_pending(pid)
            await _answer(callback, "Selection expired (24h).",
                          show_alert=True)
            await _edit_pm(callback.message,
                           f"⌛ Expired: {html.escape(pending.get('title',''))}")
            return
        if action == "cancel":
            await _delete_pending(pid)
            await _answer(callback, "Cancelled.")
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
                logger.warning("auto_post: target channel %r not in "
                               "list %s", action, list(by_id))
                await _answer(callback,
                              "Channel list lo ledu, malli add cheyyi.",
                              show_alert=True)
                return
            await _answer(callback, "Posting…")
            results, failures = [], 0
            for ch in targets:
                ok, detail = await _post_to_channel(client, pending,
                                                    ch["id"])
                if ok or detail == "already posted":
                    results.append(f"✅ {html.escape(ch['name'])}"
                                   + (f"\n{detail}" if ok and detail else ""))
                else:
                    failures += 1
                    results.append(f"❌ {html.escape(ch['name'])}: "
                                   f"{html.escape(str(detail))}")
            title = html.escape(pending.get('title', ''))
            if failures:
                # Keep the pending selection and restore buttons so
                # Joe can fix the cause (e.g. bot admin) and retry;
                # duplicate guard stops re-posting successes.
                logger.warning("auto_post: %d/%d channel posts failed "
                               "pid=%s, pending kept for retry",
                               failures, len(targets), pid)
                await _edit_pm(
                    callback.message,
                    pending.get("caption", f"📢 <b>{title}</b>")
                    + "\n\n" + "\n".join(results)
                    + "\n\nMalli try cheyyadaniki channel select cheyyi:",
                    markup=_selection_markup(pid, channels))
            else:
                await _delete_pending(pid)
                await _edit_pm(callback.message,
                               f"📢 <b>{title}</b>\n" + "\n".join(results))
        finally:
            _processing.discard(pid)
    except Exception as e:
        logger.exception("auto_post: selection tap failed data=%r: %s",
                         data, e)
        await _answer(callback, f"Post fail ayyindhi: {e}",
                      show_alert=True)
        try:
            await _edit_pm(callback.message,
                           f"❌ Post fail ayyindhi: {html.escape(str(e))}\n"
                           "Malli tap cheyyi, leda logs chudu.")
        except Exception:
            pass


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
