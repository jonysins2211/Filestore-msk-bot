# Direct premium payment orders (FamGateway auto + manual fallback).
#
# One document per payment attempt in `premium-payments`. Activation
# safety comes from here:
#   * one active (pending) order per user -- older ones are superseded
#   * atomic claim pending/expired -> processing, only one winner
#   * fam_order_id and utr are unique for string values only (partial
#     index), so the same gateway order or bank UTR can never activate
#     premium twice, while pending orders without them never collide.
#     NOTE: a sparse unique index still indexes an explicit null, so
#     pending docs must omit these fields, never store None.
# Activated orders stay in the collection as payment history.

import logging
import secrets
from datetime import datetime, timedelta, timezone

import motor.motor_asyncio
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, OperationFailure

logger = logging.getLogger(__name__)

from config import DB_URI, DB_NAME

dbclient = motor.motor_asyncio.AsyncIOMotorClient(DB_URI)
database = dbclient[DB_NAME]
payments = database["premium-payments"]

ACTIVE_STATUSES = ("pending",)
# Superseded orders can still be paid at FamGateway (old QR);
# a verified paid superseded order must still activate once.
CLAIMABLE_STATUSES = ("pending", "expired", "superseded")

_indexes_ready = False


def _now():
    return datetime.now(timezone.utc)


async def _ensure_unique_string_index(field):
    """Unique index over string values of `field` only.

    Migrates the old sparse unique index (`<field>_1`): sparse still
    indexes an explicit null, so the second pending payment (utr null)
    hit E11000. Drop any same-key index that is not the partial one
    and recreate it as partial; payment documents are never deleted.
    """
    name = f"{field}_unique_string"
    partial = {field: {"$type": "string"}}
    info = await payments.index_information()
    for idx_name, spec in list(info.items()):
        if [tuple(k) for k in spec.get("key", [])] != [(field, 1)]:
            continue
        if idx_name == name and spec.get("unique") \
                and spec.get("partialFilterExpression") == partial:
            return
        try:
            await payments.drop_index(idx_name)
        except OperationFailure:
            logger.exception("could not drop old %s index %s", field, idx_name)
    try:
        await payments.create_index(
            field, unique=True, name=name, partialFilterExpression=partial)
    except (DuplicateKeyError, OperationFailure):
        # Pre-existing duplicate real values: keep payments working,
        # claim atomicity still guards single-order activation.
        logger.exception(
            "could not create unique %s index; duplicate values exist", field)


async def ensure_payment_indexes():
    global _indexes_ready
    if _indexes_ready:
        return
    # Clean explicit nulls written by the old code so no document
    # carries a null utr/fam_order_id into the new partial index.
    for field in ("utr", "fam_order_id"):
        await payments.update_many(
            {field: None}, {"$unset": {field: ""}})
    await _ensure_unique_string_index("fam_order_id")
    await _ensure_unique_string_index("utr")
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
        # fam_order_id / utr omitted until set (explicit null would
        # collide in a unique index); readers use .get().
        "qr_url": None,
        "checkout_url": None,
        "awaiting_screenshot": False,
        "screenshot_msg_id": None,
        # Payment window message (same-message edit target).
        "pay_chat_id": None,
        "pay_msg_id": None,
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


async def attach_fam_order(pid, fam_order_id, qr_url, checkout_url,
                           upi_intent=None, payable_amount=None):
    """Store the gateway order on a pending payment.

    Returns the updated doc, or None if the payment is no longer
    pending (superseded/activated meanwhile) or the gateway order id
    already belongs to another payment.
    """
    if not fam_order_id:
        return None
    try:
        return await payments.find_one_and_update(
            {"_id": pid, "status": "pending"},
            {"$set": {
                "fam_order_id": fam_order_id,
                "qr_url": qr_url,
                "checkout_url": checkout_url,
                "upi_intent": upi_intent,
                "payable_amount": payable_amount,
                "updated_at": _now(),
            }},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        return None


async def update_payment(pid, **fields):
    fields["updated_at"] = _now()
    # Never write an explicit null utr/fam_order_id (unique index).
    unset = {f: "" for f in ("utr", "fam_order_id")
             if fields.get(f) is None and f in fields}
    for f in unset:
        del fields[f]
    update = {"$set": fields}
    if unset:
        update["$unset"] = unset
    return await payments.find_one_and_update(
        {"_id": pid},
        update,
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
    # Superseded orders may have been paid via the old QR before this
    # fix deployed; recheck those from the last day once on startup.
    old_cutoff = _now() - timedelta(days=1)
    cursor = payments.find({
        "fam_order_id": {"$type": "string"},
        "$or": [
            {"status": {"$in": ["pending", "expired"]},
             "expires_at": {"$gte": cutoff}},
            {"status": "superseded", "expires_at": {"$gte": old_cutoff}},
        ],
    })
    return [doc async for doc in cursor]
