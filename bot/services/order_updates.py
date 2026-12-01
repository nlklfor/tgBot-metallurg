"""
Order status updates for customers who subscribed from the website
(t.me/metallurgTm_bot?start=MTL-XXXXXX → orders.customer_chat_id).

Each linked order has a live tracker widget (bot/services/widget.py). On a
change the bot rewrites the widget silently and replies to it with a short
ping, so the customer still gets a notification. If the widget can't be sent
or edited (deleted, old app), the full text message is sent instead.

Every CHECK_INTERVAL seconds: find subscribed orders whose "<status>|<ttn>"
differs from orders.notified_state, message the chat, then store the new
state. Works no matter where the change came from (admin panel, Nova Poshta
waybill function, SQL).
"""

import asyncio
import html
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import ReplyParameters

from bot.constants import route_for, stage_index
from bot.keyboards.tracking import tracking_keyboard
from bot.services.nova_poshta import get_np_status
from bot.services.order import set_widget_message
from bot.services.widget import send_tracker, update_tracker, widget_state
from config import SITE_URL
from database.connection import db

logger = logging.getLogger(__name__)

CHECK_INTERVAL = 60  # seconds

SITE_ORDERS_URL = f"{SITE_URL}/orders"

HEADLINES = {
    "waiting_for_payment": ("// PENDING_PAYMENT", "We're waiting for your payment."),
    "paid": ("// PAYMENT_CONFIRMED", "Payment received. Your object is being prepared."),
    "processing": ("// IN_PREPARATION", "Your object is being packed."),
    "shipped": ("// DISPATCHED", "Your object is on its way."),
    "completed": (
        "// ARCHIVED_SUCCESSFULLY",
        "Delivered. Thank you for being part of the archive.",
    ),
    "cancelled": (
        "// ORDER_CANCELLED",
        "This order was cancelled. Questions? Press [ CONTACT_OPERATOR ].",
    ),
}


def state_of(status: str, ttn: str | None) -> str:
    return f"{status}|{ttn or ''}"


def headline(order: dict, prev_state: str | None) -> tuple[str, str]:
    status = order["status"]
    ttn = order.get("tracking_number")
    prev_status, _, prev_ttn = (prev_state or "|").partition("|")
    if status == prev_status and ttn and ttn != prev_ttn:
        return "// TTN_ASSIGNED", "Nova Poshta waybill created for your order."
    return HEADLINES.get(status, ("// STATUS_UPDATE", "Your order status changed."))


def build_ping(order: dict, prev_state: str | None) -> str:
    """Short reply under the tracker widget."""
    title, body = headline(order, prev_state)
    text = f"<b>{title}</b> <code>{html.escape(order['order_number'])}</code>\n{body}"
    if order["status"] == "completed":
        text += "\nFile a field report from the tracker above."
    return text


def build_message(order: dict, prev_state: str | None) -> str:
    """Full text update, used when there is no tracker widget."""
    status = order["status"]
    ttn = order.get("tracking_number")
    title, body = headline(order, prev_state)

    lines = [f"<b>{title}</b>", "", f"ORDER: <code>{html.escape(order['order_number'])}</code>", body]

    if status != "cancelled":
        route = route_for(order)
        lines.append(f"STAGE: [ {route[stage_index(order, route)]} ]")
    if ttn and status != "cancelled":
        lines.append(f"TTN: <code>{html.escape(ttn)}</code>")
    if status == "completed":
        lines.append("")
        lines.append(f'File a field report: <a href="{SITE_ORDERS_URL}">ORDERS &amp; REVIEWS</a>')

    return "\n".join(lines)


async def _pending(limit: int = 50) -> list[dict]:
    async with db() as conn:
        rows = await conn.fetch(
            """
            SELECT id, order_number, status::text AS status, tracking_number,
                   shipping_zone, current_status_index, customer_chat_id, notified_state,
                   customer_widget_message_id
              FROM public.orders
             WHERE customer_chat_id IS NOT NULL
               AND notified_state IS DISTINCT FROM
                   status::text || '|' || coalesce(tracking_number, '')
             ORDER BY created_at
             LIMIT $1
            """,
            limit,
        )
    return [dict(r) for r in rows]


async def _mark_sent(order_id, old_state: str | None, new_state: str) -> None:
    async with db() as conn:
        # Only if nothing else touched it meanwhile (no double sends).
        await conn.execute(
            """
            UPDATE public.orders SET notified_state = $3
             WHERE id = $1 AND notified_state IS NOT DISTINCT FROM $2
            """,
            order_id,
            old_state,
            new_state,
        )


async def _deliver(bot: Bot, order: dict) -> None:
    """Updates (or creates) the tracker and pings; falls back to the full text message."""
    chat_id = order["customer_chat_id"]
    prev = order.get("notified_state")
    ttn = order.get("tracking_number")
    is_ukraine = order.get("shipping_zone") == "Ukraine"
    active = order["status"] != "cancelled"

    np = await get_np_status(ttn) if ttn and is_ukraine and active else None
    state = widget_state(order, np)

    message_id = order.get("customer_widget_message_id")
    if message_id and not await update_tracker(bot, chat_id, message_id, state):
        message_id = None  # deleted by the customer: send a fresh one
    if not message_id:
        message_id = await send_tracker(bot, chat_id, order, np)
        await set_widget_message(order["order_number"], message_id)

    if message_id:
        await bot.send_message(
            chat_id,
            build_ping(order, prev),
            reply_parameters=ReplyParameters(message_id=message_id, allow_sending_without_reply=True),
        )
    else:
        markup = tracking_keyboard(ttn) if ttn and is_ukraine and active else None
        await bot.send_message(
            chat_id, build_message(order, prev), reply_markup=markup, disable_web_page_preview=True
        )


async def process_once(bot: Bot) -> int:
    sent = 0
    for order in await _pending():
        new_state = state_of(order["status"], order.get("tracking_number"))
        try:
            await _deliver(bot, order)
            sent += 1
        except (TelegramForbiddenError, TelegramBadRequest):
            # Blocked the bot / chat gone: don't retry this state forever.
            logger.warning("Order %s: chat %s unreachable", order["order_number"], order["customer_chat_id"])
        except Exception:
            logger.exception("Order %s: send failed, will retry", order["order_number"])
            continue
        await _mark_sent(order["id"], order.get("notified_state"), new_state)
    return sent


async def start_order_updates_loop(bot: Bot) -> None:
    logger.info("Order updates loop started (interval: %ss)", CHECK_INTERVAL)
    while True:
        try:
            n = await process_once(bot)
            if n:
                logger.info("Order updates: sent %d message(s)", n)
        except Exception:
            logger.exception("Error in order updates loop")
        await asyncio.sleep(CHECK_INTERVAL)
