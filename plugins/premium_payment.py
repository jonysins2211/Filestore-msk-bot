# Direct premium payment inside Filestore (no Pay-bot redirect).
#
# Flow: /plan or Buy Premium -> BoB-style plan screen -> plan tap ->
# FamGateway order (QR/checkout) -> payment success is detected by
# webhook + polling fallback -> premium is added/extended in the
# premium-users DB automatically, no admin approval -> PREMIUM
# ACTIVATED + ML Files channel links are sent automatically.
#
# Manual QR/screenshot + admin approval remains only as fallback when
# FamGateway is disabled, order creation fails, or a payment is not
# detected. There is no promo/discount system in Filestore, so none
# is invented here; amounts are the exact plan prices.
#
# Bot load: polling runs only for active payment orders (one bounded
# task per order, 10s interval, stops at expiry + 2 min grace).
# File delivery / auto-batch / auto-post paths are untouched.

import asyncio
import hashlib
import hmac
import io
import json
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, quote, urlparse

import aiohttp
from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
)

from bot import Bot
from config import (
    FAMGATEWAY_API_KEY,
    FAMGATEWAY_ENABLED,
    ML_FILES_CHANNELS,
    OWNER_ID,
    OWNER_TAG,
    PREMIUM_BANNER_URL,
    PREMIUM_INFO_URL,
    PREMIUM_PLANS,
    PREMIUM_SUPPORT_URL,
    PUBLIC_URL,
    QR_PIC,
    UPI_ID,
)
from database import db_payment
from database.db_premium import extend_premium_days

logger = logging.getLogger(__name__)

FAMGATEWAY_BASE = "https://famgateway.in"
ORDER_TTL_SECONDS = 300          # FamGateway order validity: 5 minutes
GRACE_SECONDS = 120              # final verify window after expiry
POLL_INTERVAL_SECONDS = 10
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=10)

_client = None                   # set on bot start (webhook/polling)
_poll_tasks = {}                 # pid -> asyncio.Task


def set_client(client):
    global _client
    _client = client


def famgateway_ready():
    return bool(FAMGATEWAY_ENABLED and FAMGATEWAY_API_KEY)


# ------------------------------------------------------------------
# Buttons (colored when the library supports style, plain otherwise)
# ------------------------------------------------------------------

def _button(text, style=None, **kwargs):
    if style:
        try:
            return InlineKeyboardButton(text, style=style, **kwargs)
        except TypeError:
            pass  # pyrofork 2.3.x has no style kwarg -> plain button
    return InlineKeyboardButton(text, **kwargs)


def plan_screen_caption():
    lines = [
        "💳 <b>UPI PAYMENT</b>",
        "",
        "💎 <b>ML FILES PREMIUM MEMBERSHIP</b>",
        "",
        "🎖️ <b>CHOOSE YOUR PLAN</b>",
        "",
    ]
    for key, (label, days, amount, popular) in PREMIUM_PLANS.items():
        mark = "🔥 " if popular else "▪️ "
        suffix = " • MOST POPULAR" if popular else ""
        lines.append(f"{mark}{label} — ₹{amount}{suffix}")
    lines += [
        "",
        "Payment success ayithe premium automatic ga activate avuthundi.",
        "Screenshot pampalsina avasaram ledhu.",
    ]
    return "\n".join(lines)


def plan_screen_markup():
    rows = []
    items = list(PREMIUM_PLANS.items())
    # 2-column rows for normal plans; most-popular full width green.
    normal = [(k, v) for k, v in items if not v[3]]
    popular = [(k, v) for k, v in items if v[3]]
    for i in range(0, len(normal), 2):
        row = []
        for key, (label, days, amount, _) in normal[i:i + 2]:
            style = "danger" if key == "1y" else "primary"
            row.append(_button(
                f"{label.upper()} • ₹{amount}",
                style=style,
                callback_data=f"prem_plan_{key}",
            ))
        rows.append(row)
    for key, (label, days, amount, _) in popular:
        rows.append([_button(
            f"🔥 {label.upper()} • MOST POPULAR • ₹{amount}",
            style="success",
            callback_data=f"prem_plan_{key}",
        )])
    info_row = []
    if PREMIUM_INFO_URL:
        info_row.append(InlineKeyboardButton(
            "Check More Info About Premium ↗", url=PREMIUM_INFO_URL))
    if PREMIUM_SUPPORT_URL:
        info_row.append(InlineKeyboardButton(
            "💬 Contact Support ↗", url=PREMIUM_SUPPORT_URL))
    if info_row:
        rows.append(info_row)
    rows.append([_button("⇐ BACK ⇐", style="success",
                         callback_data="prem_back")])
    return InlineKeyboardMarkup(rows)


def _qr_url_for(order_or_payment):
    """QR image URL for a FamGateway order/payment.

    Uses qr_url when present (relative URLs are made absolute);
    otherwise derives the documented qr-image endpoint from the
    order id, so the payment window always has a QR image even
    when create-order omits qr_url.
    """
    data = order_or_payment or {}
    qr_url = data.get("qr_url")
    if qr_url:
        qr_url = str(qr_url).strip()
        if qr_url.startswith(("http://", "https://")):
            return qr_url
        return FAMGATEWAY_BASE + "/" + qr_url.lstrip("/")
    order_id = data.get("order_id") or data.get("fam_order_id")
    if order_id:
        return (FAMGATEWAY_BASE + "/api/qr-image.php?order_id="
                + quote(str(order_id), safe=""))
    return None


def _payable_amount(data, fallback=None):
    """Exact amount the payer must transfer (may be plan + 0.01)."""
    for key in ("payable_amount", "amount"):
        try:
            if data and data.get(key) is not None:
                return float(data[key])
        except (TypeError, ValueError):
            pass
    return float(fallback) if fallback is not None else None


def _fmt_amount(value):
    return f"{float(value):.2f}".rstrip("0").rstrip(".")


def _valid_upi_intent(upi_intent, order_id=None, payable=None):
    """Generated QR is safe only from a complete gateway intent:
    pa + am == payable + tr/tn carrying the order reference.
    A QR built from a bare UPI id has no order reference and
    FamGateway can never attribute the payment."""
    if not upi_intent:
        return False
    try:
        parsed = urlparse(str(upi_intent))
        q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    except Exception:
        return False
    if parsed.scheme != "upi" or not q.get("pa") or not q.get("am"):
        return False
    if payable is not None:
        try:
            if abs(float(q["am"]) - float(payable)) > 0.001:
                return False
        except (TypeError, ValueError):
            return False
    if order_id:
        ref = str(order_id)
        if ref not in (q.get("tr", ""), q.get("tn", "")) \
                and ref not in q.get("tr", "") and ref not in q.get("tn", ""):
            return False
    return True


async def _download_image(url):
    """Download an image as BytesIO, or None. Telegram sometimes
    rejects a photo URL (redirect/content-type); uploading the
    bytes ourselves is the reliable path."""
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    logger.warning("QR image download HTTP %s", resp.status)
                    return None
                data = await resp.read()
    except Exception as exc:
        logger.warning("QR image download failed: %s", type(exc).__name__)
        return None
    if not data or not (
            data.startswith(b"\x89PNG")
            or data.startswith(b"\xff\xd8\xff")
            or data.startswith((b"GIF87a", b"GIF89a"))
            or data[8:12] == b"WEBP"):
        logger.warning("QR image download was not an image")
        return None
    photo = io.BytesIO(data)
    photo.name = "payment-qr.png"
    return photo


def _generated_qr_photo(upi_intent, order_id=None, payable=None):
    """Generate a QR PNG from the order's upi_intent, or None.
    Only a complete validated gateway intent is used (pa, exact
    payable am, tr/tn order reference); never a bare UPI id."""
    if not _valid_upi_intent(upi_intent, order_id, payable):
        if upi_intent:
            logger.warning(
                "Refusing generated QR: incomplete upi_intent order=%s",
                order_id)
        return None
    try:
        import qrcode
        img = qrcode.make(str(upi_intent))
        photo = io.BytesIO()
        img.save(photo, format="PNG")
        photo.seek(0)
        photo.name = "payment-qr.png"
        return photo
    except Exception as exc:
        logger.warning("QR generation failed: %s", type(exc).__name__)
        return None


async def _edit_media_photo(client, chat_id, message, photo_url,
                            caption, markup, upi_intent=None,
                            order_id=None, payable=None):
    """Edit a photo message's media to the exact FamGateway order
    QR, trying in order: downloaded qr-image bytes (avoids any
    Telegram URL fetch/cache serving a stale QR), photo URL,
    validated generated QR. True if any attempt succeeds."""
    attempts = []
    if isinstance(photo_url, str):
        downloaded = await _download_image(photo_url)
        if downloaded is not None:
            attempts.append(("qr-image-bytes", downloaded))
        attempts.append(("qr-url", photo_url))
    elif photo_url:
        attempts.append(("bytes", photo_url))
    for source_name, source in attempts:
        try:
            if hasattr(source, "seek"):
                source.seek(0)
            await client.edit_message_media(
                chat_id, message.id,
                InputMediaPhoto(source, caption=caption,
                                parse_mode=ParseMode.HTML),
                reply_markup=markup,
            )
            logger.info("Premium QR shown order=%s payable=%s source=%s",
                        order_id, payable, source_name)
            return True
        except Exception as exc:
            logger.warning(
                "Premium QR media edit failed (%s): %s",
                source_name, type(exc).__name__)
    generated = _generated_qr_photo(upi_intent, order_id, payable)
    if generated is not None:
        try:
            await client.edit_message_media(
                chat_id, message.id,
                InputMediaPhoto(generated, caption=caption,
                                parse_mode=ParseMode.HTML),
                reply_markup=markup,
            )
            logger.info("Premium QR shown order=%s payable=%s source=%s",
                        order_id, payable, "generated-intent")
            return True
        except Exception as exc:
            logger.warning("Premium generated QR edit failed: %s",
                           type(exc).__name__)
    return False


async def _edit_screen(client, chat_id, message, photo_url, caption, markup,
                       upi_intent=None, order_id=None, payable=None):
    """Edit an existing bot message in place. True if edited.

    Photo message + new photo -> edit media (QR replaces banner),
    with downloaded-bytes and generated-QR fallbacks so the
    payment window always shows the QR code.
    Photo message without new photo -> edit caption.
    Text message -> edit text; the payment-window caller replaces
    a text plan screen with a QR photo instead of using this path.
    Any failure returns False so the caller can send a fresh message
    as a safe fallback (message too old / media edit unsupported).
    """
    if message is None:
        return False
    try:
        if (photo_url or upi_intent) and getattr(message, "photo", None):
            return await _edit_media_photo(
                client, chat_id, message, photo_url, caption, markup,
                upi_intent=upi_intent, order_id=order_id, payable=payable)
        elif getattr(message, "photo", None):
            await client.edit_message_caption(
                chat_id, message.id, caption=caption,
                reply_markup=markup, parse_mode=ParseMode.HTML,
            )
        else:
            await client.edit_message_text(
                chat_id, message.id, caption,
                reply_markup=markup, parse_mode=ParseMode.HTML,
            )
        return True
    except Exception:
        logger.warning("Premium screen edit failed, will send fresh")
        return False


async def send_plan_screen(client, chat_id, message=None):
    """The one premium screen used by /plan and every Buy Premium.

    With `message` (Buy Premium / Change Plan tap) the same message
    is edited into the plan screen; no separate message is sent.
    """
    caption = plan_screen_caption()
    markup = plan_screen_markup()
    if await _edit_screen(client, chat_id, message,
                          PREMIUM_BANNER_URL, caption, markup):
        return message
    if PREMIUM_BANNER_URL:
        try:
            return await client.send_photo(
                chat_id, PREMIUM_BANNER_URL,
                caption=caption, reply_markup=markup,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            logger.warning("Premium banner failed, sending text screen")
    return await client.send_message(
        chat_id, caption, reply_markup=markup, parse_mode=ParseMode.HTML,
    )


@Bot.on_message(filters.command("plan") & filters.private, group=-1)
async def plan_command(client, message):
    await send_plan_screen(client, message.chat.id)


# ------------------------------------------------------------------
# FamGateway API (key only in header, never logged)
# ------------------------------------------------------------------

def _unwrap(payload):
    if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
        merged = dict(payload["data"])
        for key, value in payload.items():
            merged.setdefault(key, value)
        return merged
    return payload if isinstance(payload, dict) else {}


async def fam_create_order(amount, user_id):
    """Create a FamGateway order. Returns dict or None on any failure."""
    body = {"amount": amount, "customer_name": str(user_id)}
    if PUBLIC_URL:
        body["webhook_url"] = PUBLIC_URL.rstrip("/") + "/famgateway/webhook"
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            async with session.post(
                FAMGATEWAY_BASE + "/api/create-order",
                json=body,
                headers={"X-Api-Key": FAMGATEWAY_API_KEY},
            ) as resp:
                if resp.status != 200:
                    logger.warning("FamGateway create-order HTTP %s", resp.status)
                    return None
                data = _unwrap(await resp.json(content_type=None))
    except Exception as exc:
        logger.warning("FamGateway create-order failed: %s", type(exc).__name__)
        return None
    if not data.get("order_id"):
        return None
    return data


async def fam_verify_order(fam_order_id):
    """Authoritative status check. Returns dict or None on failure."""
    try:
        async with aiohttp.ClientSession(timeout=HTTP_TIMEOUT) as session:
            async with session.get(
                FAMGATEWAY_BASE + "/api/verify-order.php",
                params={"order_id": fam_order_id},
                headers={"X-Api-Key": FAMGATEWAY_API_KEY},
            ) as resp:
                if resp.status == 408:
                    return {"status": "expired", "order_id": fam_order_id}
                if resp.status != 200:
                    logger.warning(
                        "FamGateway verify HTTP %s for order %s",
                        resp.status, fam_order_id)
                    return None
                return _unwrap(await resp.json(content_type=None))
    except Exception as exc:
        logger.warning("FamGateway verify failed: %s", type(exc).__name__)
        return None


def verify_webhook_signature(raw_body, signature):
    if not signature or not FAMGATEWAY_API_KEY:
        return False
    expected = hmac.new(
        FAMGATEWAY_API_KEY.encode(), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def _paid_amount_matches(payment, verified):
    try:
        paid = float(verified.get("amount", verified.get("payable_amount")))
    except (TypeError, ValueError):
        return False
    # FamGateway may add +0.01 payable isolation amount.
    expected = _payable_amount(payment, payment["amount"])
    return abs(paid - expected) <= 0.011


class _MsgRef:
    """Minimal message reference for editing a stored payment window."""

    def __init__(self, msg_id, photo=False):
        self.id = msg_id
        self.photo = True if photo else None


# ------------------------------------------------------------------
# Activation (single winner: webhook / polling / manual approve)
# ------------------------------------------------------------------

async def send_ml_channel_links(client, user_id):
    """3 single-use, 12-hour ML Files invite links.

    Returns number of links sent. Failures are never silent: each
    failed channel is logged with its error, the owner is notified
    (bot must be admin with invite permission in that channel), and
    the user gets a fallback message instead of nothing.
    """
    lines = []
    failed = []
    expire = datetime.now(timezone.utc) + timedelta(hours=12)
    for channel_id, name in ML_FILES_CHANNELS:
        link = None
        last_error = None
        for _attempt in range(2):  # one retry for transient errors
            try:
                link = await client.create_chat_invite_link(
                    channel_id, member_limit=1, expire_date=expire,
                )
                break
            except Exception as e:
                last_error = e
        if link is not None:
            lines.append(f"• <b>{name}</b>\n{link.invite_link}")
        else:
            failed.append((channel_id, name, last_error))
            logger.warning(
                "ML channel link failed for %s (%s): %s: %s",
                channel_id, name,
                type(last_error).__name__, last_error)
    if lines:
        text = (
            "<b>You Must Join these 3 Channels to access premium "
            "content</b>\n\n"
            + "\n\n".join(lines)
            + "\n\nLinks single-use, 12 hours lo expire avuthayi."
        )
        try:
            await client.send_message(
                user_id, text, parse_mode=ParseMode.HTML)
        except Exception as e:
            logger.warning(
                "ML links send failed for user %s: %s: %s",
                user_id, type(e).__name__, e)
            failed.append((user_id, "send_message", e))
            lines = []
    if failed:
        detail = "\n".join(
            f"• {name} ({cid}): {type(e).__name__}: {e}"
            for cid, name, e in failed)
        try:
            await client.send_message(
                OWNER_ID,
                "⚠️ ML channel links failed for user "
                f"<code>{user_id}</code>\n\n{detail}\n\n"
                "Bot ni aa channels lo admin (invite permission) "
                "chesi, user ki links malli pampandi.",
                parse_mode=ParseMode.HTML)
        except Exception as e:
            logger.warning(
                "ML links owner notify failed: %s: %s",
                type(e).__name__, e)
        if not lines:
            try:
                await client.send_message(
                    user_id,
                    "⚠️ Premium activate ayyindi, kani channel links "
                    "ippudu pampaledhu.\n\n"
                    f"Admin @{OWNER_TAG} ni message cheyyandi, "
                    "links pampistadu.")
            except Exception:
                pass
    return len(lines)


async def activate_payment(client, payment, utr=None, source="famgateway"):
    """Claim + activate exactly once. Returns True if this call did it.

    No admin approval is involved: premium-users DB is updated
    automatically, then PREMIUM ACTIVATED + ML links are sent.
    """
    claimed = await db_payment.claim_payment(
        payment["_id"], utr=utr, source=source)
    if not claimed:
        return False
    try:
        valid_until = await extend_premium_days(
            claimed["user_id"], claimed["days"])
    except Exception:
        logger.exception("Premium extend failed for %s", claimed["_id"])
        await db_payment.release_claim(claimed["_id"])
        return False
    await db_payment.finish_activation(claimed["_id"], valid_until)
    _cancel_poll(claimed["_id"])
    # Payment window (same message) shows completion, buttons removed.
    if claimed.get("pay_msg_id"):
        done_caption = (
            "✅ <b>Payment Completed!</b>\n\n"
            "Your payment has been verified successfully.\n"
            "🎉 Welcome to ML Files Premium"
        )
        await _edit_screen(
            client, claimed.get("pay_chat_id") or claimed["user_id"],
            _MsgRef(claimed["pay_msg_id"], photo=True),
            None, done_caption, None)
    label = PREMIUM_PLANS.get(claimed["plan_key"], ("Premium",))[0]
    text = (
        "🎉 <b>PREMIUM ACTIVATED</b>\n\n"
        f"Plan: <b>{label}</b>\n"
        f"Valid Until: <b>{valid_until.strftime('%d %b %Y, %I:%M %p IST')}</b>\n\n"
        "Premium automatic ga activate ayyindi. Enjoy!"
    )
    try:
        await client.send_message(
            claimed["user_id"], text, parse_mode=ParseMode.HTML)
    except Exception:
        logger.warning("Activated message failed for %s", claimed["user_id"])
    await send_ml_channel_links(client, claimed["user_id"])
    return True


async def check_and_activate(client, payment):
    """Verify with FamGateway and activate if truly paid.

    User/plan/amount always come from our DB record, never from the
    webhook payload. Returns 'activated', 'pending', 'expired' or
    'mismatch'.
    """
    if not payment.get("fam_order_id"):
        return "pending"
    verified = await fam_verify_order(payment["fam_order_id"])
    if not verified:
        return "pending"
    status = str(verified.get("status", "")).lower()
    logger.info("FamGateway verify %s status=%s amount=%s",
                payment["fam_order_id"], status,
                verified.get("amount", verified.get("payable_amount")))
    if status in ("success", "paid", "completed"):
        if str(verified.get("order_id", payment["fam_order_id"])) != str(
                payment["fam_order_id"]):
            return "mismatch"
        if not _paid_amount_matches(payment, verified):
            logger.warning("FamGateway amount mismatch for %s", payment["_id"])
            await db_payment.update_payment(
                payment["_id"], status="manual_review")
            return "mismatch"
        utr = verified.get("utr") or verified.get("utr_number")
        done = await activate_payment(client, payment, utr=utr)
        return "activated" if done else "pending"
    if status == "expired":
        return "expired"
    return "pending"


# ------------------------------------------------------------------
# Polling fallback + expiry (bounded to active orders only)
# ------------------------------------------------------------------

def _cancel_poll(pid):
    task = _poll_tasks.pop(pid, None)
    if task and not task.done() and task is not asyncio.current_task():
        task.cancel()


def _ensure_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def _poll_order(client, pid):
    try:
        while True:
            payment = await db_payment.get_payment(pid)
            if not payment or payment["status"] not in ("pending", "expired", "superseded"):
                return
            result = await check_and_activate(client, payment)
            if result in ("activated", "mismatch"):
                return
            now = datetime.now(timezone.utc)
            expires = _ensure_utc(payment.get("expires_at"))
            if expires and now > expires + timedelta(seconds=GRACE_SECONDS):
                if payment["status"] == "pending" and await db_payment.mark_expired(pid):
                    await _send_expiry_message(client, payment)
                return
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Premium polling failed for %s", pid)
    finally:
        _poll_tasks.pop(pid, None)


def start_polling(client, pid):
    if pid in _poll_tasks and not _poll_tasks[pid].done():
        return
    _poll_tasks[pid] = asyncio.create_task(_poll_order(client, pid))


async def _send_expiry_message(client, payment):
    """Edit the payment window into the expiry screen (same message).

    Falls back to a fresh message only if the stored payment message
    cannot be edited. No screenshot/paid buttons anywhere.
    """
    label = PREMIUM_PLANS.get(payment["plan_key"], ("Premium",))[0]
    text = (
        "⌛ <b>Payment link expired</b>\n\n"
        f"Plan: <b>{label}</b> • ₹{payment['amount']}\n\n"
        "Pay cheyyalante Resend Link tap cheyyandi.\n"
        "Already pay chesi unte screenshot ikkade pampandi, "
        "admin check chestadu."
    )
    markup = InlineKeyboardMarkup([
        [_button("↻ Resend Link", style="success",
                 callback_data=f"prem_resend_{payment['plan_key']}")],
        [_button("⇐ Change Plan", style="success",
                 callback_data="prem_plans")],
    ])
    chat_id = payment.get("pay_chat_id") or payment["user_id"]
    if payment.get("pay_msg_id") and await _edit_screen(
            client, chat_id, _MsgRef(payment["pay_msg_id"], photo=True),
            None, text, markup):
        return
    try:
        await client.send_message(
            payment["user_id"], text,
            reply_markup=markup, parse_mode=ParseMode.HTML)
    except Exception:
        pass


async def recover_pending_payments(client):
    """Restart recovery: resume polling for still-valid orders."""
    set_client(client)
    try:
        await db_payment.ensure_payment_indexes()
        for payment in await db_payment.recoverable_payments(GRACE_SECONDS):
            start_polling(client, payment["_id"])
    except Exception:
        logger.exception("Premium payment recovery failed")


# ------------------------------------------------------------------
# Plan tap -> order / manual fallback screens
# ------------------------------------------------------------------

def _payment_caption(payment):
    label = PREMIUM_PLANS.get(payment["plan_key"], ("Premium",))[0]
    return (
        "💳 <b>UPI PAYMENT</b>\n\n"
        f"Plan: <b>{label}</b>\n"
        f"Amount: <b>₹{_fmt_amount(_payable_amount(payment, payment['amount']))}</b>\n\n"
        "QR scan chesi exact amount pay cheyyandi, amount marchakandi.\n"
        "Leda Pay Now tap cheyyandi.\n"
        "Payment success ayithe premium automatic ga activate avuthundi.\n\n"
        "⏱️ Ee link 5 minutes matrame valid."
    )


def _payment_markup(payment):
    rows = []
    if payment.get("checkout_url"):
        rows.append([_button("• PAY NOW •", style="success",
                             url=payment["checkout_url"])])
    rows.append([
        InlineKeyboardButton("↻ Resend Link",
                             callback_data=f"prem_resend_{payment['plan_key']}"),
        _button("⇐ Change Plan", style="success",
                callback_data="prem_plans"),
    ])
    rows.append([InlineKeyboardButton(
        "✕ Cancel", callback_data=f"prem_cancel_{payment['_id']}")])
    return InlineKeyboardMarkup(rows)


async def _send_manual_screen(client, chat_id, payment, message=None,
                              notice=None):
    label = PREMIUM_PLANS.get(payment["plan_key"], ("Premium",))[0]
    caption = (
        (f"{notice}\n\n" if notice else "")
        + "💳 <b>UPI PAYMENT</b>\n\n"
        f"Plan: <b>{label}</b>\n"
        f"Amount: <b>₹{payment['amount']}</b>\n\n"
        f"UPI ID: <code>{UPI_ID}</code>\n"
        "(tap cheste copy avuthundi)\n\n"
        "QR scan chesi pay chesi, screenshot ikkade pampandi.\n"
        f"Admin @{OWNER_TAG} check chesi premium activate chestadu."
    )
    markup = InlineKeyboardMarkup([
        [_button("⇐ Change Plan", style="success",
                 callback_data="prem_plans")],
        [InlineKeyboardButton(
            "✕ Cancel", callback_data=f"prem_cancel_{payment['_id']}")],
    ])
    await _show_payment_window(client, chat_id, payment, QR_PIC,
                               caption, markup, message=message)


async def _show_payment_window(client, chat_id, payment, photo_url,
                               caption, markup, message=None,
                               upi_intent=None, order_id=None, payable=None):
    """Show the QR payment window in the SAME message; a fresh QR
    photo only as fallback when editing is impossible (old message,
    or a text plan screen that cannot become a photo). Stores the
    window ids so expiry/success can edit it later. The window
    always carries the QR image: URL, downloaded bytes, then a
    QR generated from the order's upi_intent."""
    if message is not None and getattr(message, "photo", None) \
            and await _edit_screen(client, chat_id, message,
                                   photo_url, caption, markup,
                                   upi_intent=upi_intent,
                                   order_id=order_id, payable=payable):
        await db_payment.update_payment(
            payment["_id"], pay_chat_id=chat_id, pay_msg_id=message.id)
        return message
    sent = None
    sources = []
    if isinstance(photo_url, str):
        downloaded = await _download_image(photo_url)
        if downloaded is not None:
            sources.append(downloaded)
        sources.append(photo_url)
    elif photo_url:
        sources.append(photo_url)
    generated = _generated_qr_photo(upi_intent, order_id, payable)
    if generated is not None:
        sources.append(generated)
    for source in sources:
        try:
            if hasattr(source, "seek"):
                source.seek(0)
            sent = await client.send_photo(
                chat_id, source, caption=caption,
                reply_markup=markup, parse_mode=ParseMode.HTML)
            break
        except Exception as exc:
            logger.warning("Premium QR send failed: %s",
                           type(exc).__name__)
            sent = None
    if sent is not None and message is not None \
            and not getattr(message, "photo", None):
        # Text plan screen replaced by the QR window: remove the
        # old text message so only one window remains.
        try:
            await client.delete_messages(chat_id, message.id)
        except Exception:
            pass
    if sent is None:
        sent = await client.send_message(
            chat_id, caption, reply_markup=markup,
            parse_mode=ParseMode.HTML)
    if sent is not None:
        await db_payment.update_payment(
            payment["_id"], pay_chat_id=chat_id, pay_msg_id=sent.id)
    return sent


async def _send_order_error_screen(client, chat_id, payment, message=None):
    """Auto order failed: retry screen, NO static manual QR (that QR
    carries no order reference and can never auto-approve)."""
    label = PREMIUM_PLANS.get(payment["plan_key"], ("Premium",))[0]
    caption = (
        "⚠️ <b>Auto payment ippudu available ledhu</b>\n\n"
        f"Plan: <b>{label}</b> • ₹{payment['amount']}\n\n"
        "Konchem wait chesi Resend Link tap cheyyandi."
    )
    markup = InlineKeyboardMarkup([
        [_button("↻ Resend Link", style="success",
                 callback_data=f"prem_resend_{payment['plan_key']}")],
        [_button("⇐ Change Plan", style="success",
                 callback_data="prem_plans")],
    ])
    if message is not None and await _edit_screen(
            client, chat_id, message, None, caption, markup):
        return message
    return await client.send_message(
        chat_id, caption, reply_markup=markup, parse_mode=ParseMode.HTML)


async def start_plan_payment(client, chat_id, user_id, plan_key,
                             message=None):
    """Plan tap -> payment window edited into the same message."""
    plan = PREMIUM_PLANS.get(plan_key)
    if not plan:
        return None
    label, days, amount, _ = plan
    payment = await db_payment.create_payment(
        user_id, plan_key, days, amount, expires_in=ORDER_TTL_SECONDS)
    if message is not None:
        payment = await db_payment.update_payment(
            payment["_id"], pay_chat_id=chat_id,
            pay_msg_id=message.id) or payment
    if not famgateway_ready():
        await _send_manual_screen(client, chat_id, payment, message=message)
        return payment
    order = await fam_create_order(amount, user_id)
    if not order:
        # Never show the static manual QR here: it has no FamGateway
        # order reference, so a payment to it can never auto-approve.
        await _send_order_error_screen(client, chat_id, payment,
                                       message=message)
        return payment
    qr_url = _qr_url_for(order)
    payable = _payable_amount(order, amount)
    logger.info("FamGateway order %s plan=%s amount=%s payable=%s qr=%s",
                order["order_id"], plan_key, amount, payable,
                "qr_url" if order.get("qr_url") else "qr-image-derived")
    payment = await db_payment.attach_fam_order(
        payment["_id"], str(order["order_id"]),
        qr_url, order.get("checkout_url"),
        upi_intent=order.get("upi_intent"),
        payable_amount=payable,
    ) or payment
    # attach returns fresh doc; keep window ids if they were stored
    if message is not None and not payment.get("pay_msg_id"):
        payment = await db_payment.update_payment(
            payment["_id"], pay_chat_id=chat_id,
            pay_msg_id=message.id) or payment
    await _show_payment_window(
        client, chat_id, payment, _qr_url_for(payment) or qr_url,
        _payment_caption(payment), _payment_markup(payment),
        message=message,
        upi_intent=payment.get("upi_intent") or order.get("upi_intent"),
        order_id=str(order["order_id"]), payable=payable)
    start_polling(client, payment["_id"])
    return payment


# ------------------------------------------------------------------
# Callbacks (routed from plugins/cbb.py catch-all handler)
# ------------------------------------------------------------------

async def handle_callback(client, query):
    """Handle prem_* callbacks. Returns True if handled."""
    data = query.data or ""
    user_id = query.from_user.id
    chat_id = query.message.chat.id

    if data in ("premium", "prem_plans"):
        await query.answer()
        await send_plan_screen(client, chat_id, message=query.message)
        return True

    if data.startswith("prem_cancel_"):
        pid = data[len("prem_cancel_"):]
        payment = await db_payment.get_payment(pid)
        await query.answer()
        if payment and payment["user_id"] == user_id \
                and payment["status"] == "pending":
            await db_payment.update_payment(pid, status="cancelled")
            _cancel_poll(pid)
        await send_plan_screen(client, chat_id, message=query.message)
        return True

    if data == "prem_back":
        await query.answer()
        try:
            await query.message.delete()
        except Exception:
            pass
        return True

    if data.startswith("prem_plan_") or data.startswith("prem_resend_"):
        plan_key = data.rsplit("_", 1)[-1]
        await query.answer()
        await start_plan_payment(client, chat_id, user_id, plan_key,
                                 message=query.message)
        return True

    if data.startswith("prem_manual_"):
        pid = data[len("prem_manual_"):]
        payment = await db_payment.get_payment(pid)
        if not payment or payment["user_id"] != user_id:
            await query.answer("Payment not found.", show_alert=True)
            return True
        await db_payment.update_payment(pid, awaiting_screenshot=True)
        await query.answer()
        # Legacy button on old messages only; edit same message.
        await _edit_screen(
            client, chat_id, query.message, None,
            "📸 Payment screenshot ikkade pampandi.\n\n"
            f"Admin @{OWNER_TAG} check chesi premium activate chestadu.",
            InlineKeyboardMarkup([[_button(
                "⇐ Change Plan", style="success",
                callback_data="prem_plans")]]))
        return True

    if data.startswith("prem_approve_") or data.startswith("prem_reject_"):
        if user_id != OWNER_ID:
            await query.answer("Admin only.", show_alert=True)
            return True
        approve = data.startswith("prem_approve_")
        pid = data.rsplit("_", 1)[-1]
        payment = await db_payment.get_payment(pid)
        if not payment:
            await query.answer("Payment not found.", show_alert=True)
            return True
        if approve:
            done = await activate_payment(
                client, payment, source="manual")
            await query.answer(
                "Premium activated." if done else "Already processed.")
            if done:
                try:
                    await query.message.edit_caption(
                        caption=(query.message.caption or "")
                        + "\n\n✅ Approved — premium activated.")
                except Exception:
                    pass
        else:
            await db_payment.update_payment(pid, status="rejected")
            _cancel_poll(pid)
            await query.answer("Rejected.")
            try:
                await client.send_message(
                    payment["user_id"],
                    "❌ Payment screenshot verify avvaledhu.\n\n"
                    f"Doubt unte admin @{OWNER_TAG} ni message cheyyandi.",
                )
            except Exception:
                pass
        return True

    return False


# ------------------------------------------------------------------
# Screenshot fallback (only when a payment is waiting for one)
# ------------------------------------------------------------------

@Bot.on_message(filters.private & filters.photo, group=-1)
async def screenshot_handler(client, message):
    if not message.from_user:
        await message.continue_propagation()
        return
    payment = await db_payment.get_active_payment(message.from_user.id)
    if not payment:
        # No screenshot button anymore: a photo while a payment is
        # pending is treated as the manual-fallback screenshot.
        # Not a payment screenshot: let normal handlers see it.
        await message.continue_propagation()
        return
    label = PREMIUM_PLANS.get(payment["plan_key"], ("Premium",))[0]
    caption = (
        "🧾 <b>Premium Payment Screenshot</b>\n\n"
        f"User: {message.from_user.mention} (<code>{message.from_user.id}</code>)\n"
        f"Plan: <b>{label}</b> • ₹{payment['amount']}\n"
        f"Payment ID: <code>{payment['_id']}</code>"
    )
    markup = InlineKeyboardMarkup([[
        _button("✅ Approve", style="success",
                callback_data=f"prem_approve_{payment['_id']}"),
        _button("❌ Reject", style="danger",
                callback_data=f"prem_reject_{payment['_id']}"),
    ]])
    try:
        sent = await client.send_photo(
            OWNER_ID, message.photo.file_id,
            caption=caption, reply_markup=markup,
            parse_mode=ParseMode.HTML)
        await db_payment.update_payment(
            payment["_id"], screenshot_msg_id=sent.id,
            awaiting_screenshot=False)
    except Exception:
        logger.exception("Screenshot forward to admin failed")
    await message.reply_text(
        "✅ <b>SCREENSHOT RECEIVED</b>\n\n"
        "Admin check chesi premium activate chestadu.\n"
        f"Premium activate avvakapothe admin @{OWNER_TAG} ni message cheyyandi.",
        parse_mode=ParseMode.HTML,
    )


# ------------------------------------------------------------------
# FamGateway webhook (routed from plugins/route.py)
# ------------------------------------------------------------------

async def webhook_handler(request):
    from aiohttp import web

    raw = await request.read()
    signature = request.headers.get("X-FamGateway-Signature", "")
    if not verify_webhook_signature(raw, signature):
        logger.warning("FamGateway webhook invalid signature")
        return web.json_response({"error": "invalid signature"}, status=401)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception:
        return web.json_response({"error": "bad json"}, status=400)
    fam_order_id = str(payload.get("order_id") or "")
    if fam_order_id and _client is not None:
        payment = await db_payment.get_by_fam_order(fam_order_id)
        logger.info("FamGateway webhook order=%s payment_status=%s",
                    fam_order_id, payment["status"] if payment else "not_found")
        if payment and payment["status"] in ("pending", "expired", "superseded"):
            # Authoritative verify + activation in background so the
            # webhook returns fast; duplicates are claim-safe.
            asyncio.create_task(check_and_activate(_client, payment))
    return web.json_response({"status": "received"})
