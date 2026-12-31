# Direct premium payment orders (FamGateway auto + manual fallback).
#
# One document per payment attempt in `premium-payments`. Activation
# safety comes from here:
#   * one active (pending) order per user -- older ones are superseded
#   * atomic claim pending/expired -> processing, only one winner
#   * fam_order_id and utr are unique (sparse), so the same gateway
#     order or bank UTR can never activate premium twice
# Activated orders stay in the collection as payment history.

import secrets
from datetime import datetime, timedelta, timezone

import motor.motor_asyncio
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config import DB_URI, DB_NAME

dbclient = motor.motor_asyncio.AsyncIOMotorClient(DB_URI)
database = dbclient[DB_NAME]
payments = database["premium-payments"]

ACTIVE_STATUSES = ("pending",)
CLAIMABLE_STATUSES = ("pending", "expired")

_indexes_ready = False


def _now():
    return datetime.now(timezone.utc)


async def ensure_payment_indexes():
    global _indexes_ready
    if _indexes_ready:
        return
    await payments.create_index("fam_order_id", unique=True, sparse=True)
    await payments.create_index("utr", unique=True, sparse=True)
    await payments.create_index([("user_id", 1), ("status", 1)])
    _indexes_ready = True


async def create_payment(user_id, plan_key, days, amount, expires_in=300):
    """Create a pending payment, superseding the user's older ones."""
    await ensure_payment_indexes()
    now = _now()
    await payments.update_many(
        {"user_id": user_id, "status": {"$in": list(ACTIVE_STATUSES)}},
        {"$set": {"status": "superseded", "updated_at": now}},
    )
    doc = {
        "_id": secrets.token_hex(8),
        "user_id": user_id,
        "plan_key": plan_key,
        "days": days,
        "amount": amount,
        "status": "pending",
        "fam_order_id": None,
        "utr": None,
        "qr_url": None,
        "checkout_url": None,
        "awaiting_screenshot": False,
        "screenshot_msg_id": None,
        "source": None,
        "created_at": now,
        "expires_at": now + timedelta(seconds=expires_in),
        "updated_at": now,
        "activated_at": None,
        "valid_until": None,
    }
    await payments.insert_one(doc)
    return doc


async def get_payment(pid):
    return await payments.find_one({"_id": pid})


async def get_by_fam_order(fam_order_id):
    if not fam_order_id:
        return None
    return await payments.find_one({"fam_order_id": fam_order_id})


async def get_active_payment(user_id):
    return await payments.find_one(
        {"user_id": user_id, "status": {"$in": list(ACTIVE_STATUSES)}},
        sort=[("created_at", -1)],
    )


async def attach_fam_order(pid, fam_order_id, qr_url, checkout_url):
    """Store the gateway order on a pending payment.

    Returns the updated doc, or None if the payment is no longer
    pending (superseded/activated meanwhile) or the gateway order id
    already belongs to another payment.
    """
    try:
        return await payments.find_one_and_update(
            {"_id": pid, "status": "pending"},
            {"$set": {
                "fam_order_id": fam_order_id,
                "qr_url": qr_url,
                "checkout_url": checkout_url,
                "updated_at": _now(),
            }},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        return None


async def update_payment(pid, **fields):
    fields["updated_at"] = _now()
    return await payments.find_one_and_update(
        {"_id": pid},
        {"$set": fields},
        return_document=ReturnDocument.AFTER,
    )


async def mark_expired(pid):
    """pending -> expired. Returns True only for the caller that did it."""
    doc = await payments.find_one_and_update(
        {"_id": pid, "status": "pending"},
        {"$set": {"status": "expired", "updated_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )
    return doc is not None


async def claim_payment(pid, utr=None, source=None):
    """Atomically claim a payment for activation.

    Only one caller (webhook, polling or manual admin approve) can win.
    A duplicate UTR raises the unique index and the claim fails, so the
    same bank payment can never activate two orders.
    """
    fields = {"status": "processing", "updated_at": _now()}
    if utr:
        fields["utr"] = utr
    if source:
        fields["source"] = source
    try:
        return await payments.find_one_and_update(
            {"_id": pid, "status": {"$in": list(CLAIMABLE_STATUSES)}},
            {"$set": fields},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        return None


async def finish_activation(pid, valid_until):
    return await update_payment(
        pid,
        status="activated",
        activated_at=_now(),
        valid_until=valid_until,
    )


async def release_claim(pid, status="pending"):
    """Give a claimed payment back (activation failed before premium)."""
    return await payments.find_one_and_update(
        {"_id": pid, "status": "processing"},
        {"$set": {"status": status, "updated_at": _now()}},
        return_document=ReturnDocument.AFTER,
    )


async def recoverable_payments(grace_seconds=120):
    """Pending payments to resume polling for after a restart.

    Includes recently expired ones still inside the grace window so a
    late gateway detection is not missed.
    """
    cutoff = _now() - timedelta(seconds=grace_seconds)
    cursor = payments.find({
        "status": {"$in": ["pending", "expired"]},
        "fam_order_id": {"$ne": None},
        "expires_at": {"$gte": cutoff},
    })
    return [doc async for doc in cursor]
