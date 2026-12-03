"""
DECLASSIFIED drops: NOTIFY_ME subscriptions and the T-0 messages.

The site's NOTIFY_ME button opens t.me/metallurgTm_bot?start=drop_<product id
without dashes>. The bot stores (product, chat) in public.drop_subscriptions;
every DROP_INTERVAL seconds it messages the chats whose product's drop_at has
passed and marks them notified.
"""

import asyncio
import html
import logging
import re
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.services.users import mark_blocked
from config import SITE_URL
from database.connection import db

logger = logging.getLogger(__name__)

DROP_INTERVAL = 30  # seconds
SEND_PAUSE = 0.05
KYIV = ZoneInfo("Europe/Kyiv")
_PAYLOAD = re.compile(r"^drop_([0-9a-fA-F]{32})$")


def product_id_from_payload(payload: str | None) -> str | None:
    """'drop_1b9d6bcd…' (32 hex) → '1b9d6bcd-bbfd-…'; None if it isn't a drop link."""
    m = _PAYLOAD.match((payload or "").strip())
    return str(uuid.UUID(m.group(1))) if m else None


def drop_stamp(dt: datetime) -> str:
    return dt.astimezone(KYIV).strftime("%d.%m / %H:%M")


def object_keyboard(slug: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="[ OPEN_OBJECT ]", url=f"{SITE_URL}/product/{slug}")]]
    )


async def subscribe(product_id: str, chat_id: int) -> tuple[str, dict | None]:
    """("armed" | "released" | "missing", product row)."""
    async with db() as conn:
        product = await conn.fetchrow(
            "SELECT id, name, slug, drop_at, drop_at > now() AS classified FROM public.products WHERE id = $1",
            uuid.UUID(product_id),
        )
        if product is None:
            return "missing", None
        if not product["classified"]:
            return "released", dict(product)
        await conn.execute(
            """
            INSERT INTO public.drop_subscriptions (product_id, chat_id) VALUES ($1, $2)
            ON CONFLICT (product_id, chat_id) DO UPDATE SET notified_at = NULL
            """,
            product["id"],
            chat_id,
        )
    return "armed", dict(product)


async def _due(limit: int = 200) -> list[dict]:
    async with db() as conn:
        rows = await conn.fetch(
            """
            SELECT s.product_id, s.chat_id, p.name, p.slug
              FROM public.drop_subscriptions s
              JOIN public.products p ON p.id = s.product_id
             WHERE s.notified_at IS NULL AND p.drop_at <= now()
             ORDER BY p.drop_at, s.created_at
             LIMIT $1
            """,
            limit,
        )
    return [dict(r) for r in rows]


async def _mark(product_id, chat_id: int) -> None:
    async with db() as conn:
        await conn.execute(
            "UPDATE public.drop_subscriptions SET notified_at = now() WHERE product_id = $1 AND chat_id = $2",
            product_id,
            chat_id,
        )


def declassified_text(name: str) -> str:
    return (
        "<b>// DECLASSIFIED</b>\n\n"
        f"<b>{html.escape(name or 'The object')}</b> is open now.\n"
        "First come, first served."
    )


async def notify_due(bot: Bot) -> int:
    sent = 0
    for row in await _due():
        try:
            await bot.send_message(
                row["chat_id"], declassified_text(row["name"]), reply_markup=object_keyboard(row["slug"])
            )
            sent += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            continue  # not marked: retried on the next round
        except TelegramForbiddenError:
            await mark_blocked(row["chat_id"])
        except Exception:
            logger.warning("Drop message to %s failed", row["chat_id"], exc_info=True)
        await _mark(row["product_id"], row["chat_id"])
        await asyncio.sleep(SEND_PAUSE)
    return sent


async def start_drop_loop(bot: Bot) -> None:
    logger.info("Drop loop started (interval: %ss)", DROP_INTERVAL)
    while True:
        try:
            n = await notify_due(bot)
            if n:
                logger.info("Drop: sent %d T-0 message(s)", n)
        except Exception:
            logger.exception("Error in drop loop")
        await asyncio.sleep(DROP_INTERVAL)
