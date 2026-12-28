#(©)Codexbotz

from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from bot import Bot
from pyrogram.types import ReplyKeyboardMarkup, ReplyKeyboardRemove
from asyncio import TimeoutError
from functools import wraps
from helper_func import encode, get_message_id, admin


def link_flow(func):
    """Mark admin as inside /batch, /genlink or /custom_batch.

    channel_post.py copies every private admin message to the DB
    channel and replies with a single-file link. Without this mark it
    also catches the answers to client.ask() below (the first DB post
    link/forward), so /batch produced a single link instead of asking
    for the last message and making a batch link.
    """
    @wraps(func)
    async def wrapper(client, message):
        users = getattr(client, "_link_flow_users", None)
        if users is None:
            users = client._link_flow_users = {}
        user_id = message.from_user.id
        users[user_id] = users.get(user_id, 0) + 1
        try:
            return await func(client, message)
        finally:
            users[user_id] -= 1
            if users[user_id] <= 0:
                users.pop(user_id, None)
    return wrapper


def _exclude_message(message_id):
    """Filter out one already-seen Telegram message by its message id.

    pyromod can deliver the answer to the first client.ask() again to
    the second ask() registered while that same update is still being
    dispatched, so /batch took the first DB link as the last link too
    and generated a first==last range before the admin could send the
    real last link. Excluding the previous message id stops the
    replay; sending the same DB link again as a new message (new id)
    still works for a one-post batch.
    """
    return filters.create(
        lambda _, __, message, mid=message_id: getattr(message, "id", None) != mid
    )


@Bot.on_message(filters.private & admin & filters.command('batch'))
@link_flow
async def batch(client: Client, message: Message):
    while True:
        try:
            first_message = await client.ask(text = "Forward the First Message from DB Channel (with Quotes)..\n\nor Send the DB Channel Post Link", chat_id = message.from_user.id, filters=(filters.forwarded | (filters.text & ~filters.forwarded)) & _exclude_message(message.id), timeout=60)
        except:
            return
        if first_message.id == message.id:
            continue
        f_msg_id = await get_message_id(client, first_message)
        if f_msg_id:
            break
        else:
            await first_message.reply("❌ Error\n\nthis Forwarded Post is not from my DB Channel or this Link is taken from DB Channel", quote = True)
            continue

    while True:
        try:
            second_message = await client.ask(text = "Forward the Last Message from DB Channel (with Quotes)..\nor Send the DB Channel Post link", chat_id = message.from_user.id, filters=(filters.forwarded | (filters.text & ~filters.forwarded)) & _exclude_message(first_message.id), timeout=60)
        except:
            return
        if second_message.id in (message.id, first_message.id):
            continue
        s_msg_id = await get_message_id(client, second_message)
        if s_msg_id:
            break
        else:
            await second_message.reply("❌ Error\n\nthis Forwarded Post is not from my DB Channel or this Link is taken from DB Channel", quote = True)
            continue


    string = f"get-{f_msg_id * abs(client.db_channel.id)}-{s_msg_id * abs(client.db_channel.id)}"
    base64_string = await encode(string)
    link = f"https://movieloverz-files.vercel.app?file_id={base64_string}"
    reply_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔁 Share URL", url=f'https://telegram.me/share/url?url={link}')]])
    await second_message.reply_text(f"<b>Here is your link</b>\n\n{link}", quote=True, reply_markup=reply_markup)


@Bot.on_message(filters.private & admin & filters.command('genlink'))
@link_flow
async def link_generator(client: Client, message: Message):
    while True:
        try:
            channel_message = await client.ask(text = "Forward Message from the DB Channel (with Quotes)..\nor Send the DB Channel Post link", chat_id = message.from_user.id, filters=(filters.forwarded | (filters.text & ~filters.forwarded)) & _exclude_message(message.id), timeout=60)
        except:
            return
        if channel_message.id == message.id:
            continue
        msg_id = await get_message_id(client, channel_message)
        if msg_id:
            break
        else:
            await channel_message.reply("❌ Error\n\nthis Forwarded Post is not from my DB Channel or this Link is not taken from DB Channel", quote = True)
            continue

    base64_string = await encode(f"get-{msg_id * abs(client.db_channel.id)}")
    link = f"https://movieloverz-files.vercel.app?file_id={base64_string}"
    reply_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔁 Share URL", url=f'https://telegram.me/share/url?url={link}')]])
    await channel_message.reply_text(f"<b>Here is your link</b>\n\n{link}", quote=True, reply_markup=reply_markup)


@Bot.on_message(filters.private & admin & filters.command("custom_batch"))
@link_flow
async def custom_batch(client: Client, message: Message):
    collected = []
    STOP_KEYBOARD = ReplyKeyboardMarkup([["STOP"]], resize_keyboard=True)

    await message.reply("Send all messages you want to include in batch.\n\nPress STOP when you're done.", reply_markup=STOP_KEYBOARD)

    previous_id = message.id
    while True:
        try:
            user_msg = await client.ask(
                chat_id=message.chat.id,
                text="Waiting for files/messages...\nPress STOP to finish.",
                filters=_exclude_message(previous_id),
                timeout=60
            )
        except asyncio.TimeoutError:
            break

        if user_msg.id == previous_id:
            continue
        previous_id = user_msg.id

        if user_msg.text and user_msg.text.strip().upper() == "STOP":
            break

        try:
            sent = await user_msg.copy(client.db_channel.id, disable_notification=True)
            collected.append(sent.id)
        except Exception as e:
            await message.reply(f"❌ Failed to store a message:\n<code>{e}</code>")
            continue

    await message.reply("✅ Batch collection complete.", reply_markup=ReplyKeyboardRemove())

    if not collected:
        await message.reply("❌ No messages were added to batch.")
        return

    start_id = collected[0] * abs(client.db_channel.id)
    end_id = collected[-1] * abs(client.db_channel.id)
    string = f"get-{start_id}-{end_id}"
    base64_string = await encode(string)
    link = f"https://movieloverz-files.vercel.app?file_id={base64_string}"

    reply_markup = InlineKeyboardMarkup([[InlineKeyboardButton("🔁 Share URL", url=f'https://telegram.me/share/url?url={link}')]])
    await message.reply(f"<b>Here is your custom batch link:</b>\n\n{link}", reply_markup=reply_markup)
