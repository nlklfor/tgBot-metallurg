"""
MAKE_OFFER: the answer to a customer's offer in Telegram.

After sending an offer the site shows t.me/metallurgTm_bot?start=offer_<link
code, 32 hex>. The bot stores that chat on the offer (public.offers); every
OFFER_INTERVAL seconds it messages chats whose offer was accepted (checkout
link), declined, or whose 48 h hold ended, and records what it sent in
notified_status. Accepting/declining happens in the admin panel (respond-offer).
"""

import asyncio
import html
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.services.users import mark_blocked
from config import SITE_URL
from database.connection import db

logger = logging.getLogger(__name__)

OFFER_INTERVAL = 30  # seconds
SEND_PAUSE = 0.05
KYIV = ZoneInfo("Europe/Kyiv")
_PAYLOAD = re.compile(r"^offer_([0-9a-f]{32})$")
# Statuses that get a message; 'ordered' and 'auto_declined' don't.
ANSWERED = ("accepted", "declined", "expired")


def link_code_from_payload(payload: str | None) -> str | None:
    """'offer_<32 hex>' → the link code; None if it isn't an offer link."""
    m = _PAYLOAD.match((payload or "").strip().lower())
    return m.group(1) if m else None


def uah(n: int) -> str:
    return f"{n:,}".replace(",", " ") + " UAH"


def kyiv_stamp(dt: datetime) -> str:
    return dt.astimezone(KYIV).strftime("%d.%m / %H:%M")


async def link_chat(link_code: str, chat_id: int) -> tuple[str, dict | None]:
    """("linked" | "taken" | "missing", offer row with the product name)."""
    async with db() as conn:
        row = await conn.fetchrow(
            """
            SELECT o.id, o.status, o.size, o.amount, o.customer_chat_id, p.name
              FROM public.offers o JOIN public.products p ON p.id = o.product_id
             WHERE o.link_code = $1
            """,
            link_code,
        )
        if row is None:
            return "missing", None
        if row["customer_chat_id"] is not None and row["customer_chat_id"] != chat_id:
            return "taken", dict(row)
        await conn.execute(
            "UPDATE public.offers SET customer_chat_id = $1 WHERE id = $2", chat_id, row["id"]
        )
    return "linked", dict(row)


def linked_text(row: dict) -> str:
    size = f" / {html.escape(row['size'])}" if row.get("size") else ""
    return (
        "<b>// OFFER_LINKED</b>\n\n"
        f"<b>{html.escape(row['name'] or 'Object')}</b>{size}\n"
        f"YOUR_OFFER: {uah(row['amount'])}\n\n"
        "You'll get the answer here and by email."
    )


def answer_message(row: dict) -> tuple[str, InlineKeyboardMarkup | None]:
    name = html.escape(row["name"] or "Object")
    size = f" / {html.escape(row['size'])}" if row.get("size") else ""
    head = f"<b>{name}</b>{size}\nYOUR_OFFER: {uah(row['amount'])}"
    if row["status"] == "accepted":
        until = kyiv_stamp(row["expires_at"]) if row.get("expires_at") else "—"
        text = (
            "<b>// OFFER_ACCEPTED</b>\n\n"
            f"{head}\n\n"
            f"The object is held for you until {until} Kyiv. Delivery is added at checkout."
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="[ CHECKOUT ]", url=f"{SITE_URL}/offer/{row['token']}")]
            ]
        )
        return text, kb
    if row["status"] == "declined":
        text = "<b>// OFFER_DECLINED</b>\n\n" f"{head}\n\nThe object stays in the archive at its listed price."
    else:  # expired
        text = "<b>// HOLD_ENDED</b>\n\n" f"{head}\n\nThe 48 h hold ended and the object went back to the archive."
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="[ OPEN_OBJECT ]", url=f"{SITE_URL}/product/{row['slug']}")]]
    )
    return text, kb


async def _due(limit: int = 100) -> list[dict]:
    async with db() as conn:
        rows = await conn.fetch(
            """
            SELECT o.id, o.status, o.size, o.amount, o.token, o.expires_at, o.customer_chat_id,
                   p.name, p.slug
              FROM public.offers o JOIN public.products p ON p.id = o.product_id
             WHERE o.customer_chat_id IS NOT NULL
               AND o.status = ANY($1::text[])
               AND o.notified_status IS DISTINCT FROM o.status
             ORDER BY o.responded_at NULLS LAST
             LIMIT $2
            """,
            list(ANSWERED),
            limit,
        )
    return [dict(r) for r in rows]


async def _mark(offer_id, status: str) -> None:
    async with db() as conn:
        await conn.execute("UPDATE public.offers SET notified_status = $1 WHERE id = $2", status, offer_id)


async def notify_due(bot: Bot) -> int:
    sent = 0
    for row in await _due():
        text, kb = answer_message(row)
        try:
            await bot.send_message(row["customer_chat_id"], text, reply_markup=kb)
            sent += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            continue  # not marked: retried on the next round
        except TelegramForbiddenError:
            await mark_blocked(row["customer_chat_id"])
        except Exception:
            logger.warning("Offer message to %s failed", row["customer_chat_id"], exc_info=True)
        await _mark(row["id"], row["status"])
        await asyncio.sleep(SEND_PAUSE)
    return sent


async def start_offer_loop(bot: Bot) -> None:
    logger.info("Offer loop started (interval: %ss)", OFFER_INTERVAL)
    while True:
        try:
            n = await notify_due(bot)
            if n:
                logger.info("Offers: sent %d answer(s)", n)
        except Exception:
            logger.exception("Error in offer loop")
        await asyncio.sleep(OFFER_INTERVAL)
