"""
REFRESH taps in the live tracker widget (widget_query updates, Bot API 10.4).

The widget sends "refresh"; the bot re-reads the order and the Nova Poshta
status, rewrites the widget's state and answers with the same state so the
tapping device redraws at once.
"""

import logging
import time

from aiogram import Router
from aiogram.types import WidgetQuery

from bot.services.nova_poshta import get_np_status
from bot.services.order import get_order_for_widget
from bot.services.widget import update_tracker, widget_state

logger = logging.getLogger(__name__)
router = Router()

REFRESH_COOLDOWN = 15  # seconds per chat
_last_refresh: dict[int, float] = {}


@router.widget_query()
async def on_widget_query(query: WidgetQuery):
    chat_id = query.chat.id if query.chat else None
    if query.data != "refresh" or chat_id is None or query.message_id is None:
        await query.answer()
        return

    now = time.monotonic()
    if now - _last_refresh.get(chat_id, 0) < REFRESH_COOLDOWN:
        await query.answer()  # the widget keeps showing its current state
        return
    _last_refresh[chat_id] = now

    try:
        order = await get_order_for_widget(chat_id, query.message_id)
        if order is None:
            await query.answer()
            return
        ttn = order.get("tracking_number")
        np = None
        if ttn and order.get("shipping_zone") == "Ukraine" and order["status"] != "cancelled":
            np = await get_np_status(ttn)
        state = widget_state(order, np)
        await update_tracker(query.bot, chat_id, query.message_id, state)
        await query.answer(data=state)
    except Exception:
        logger.exception("widget refresh failed for chat %s", chat_id)
        await query.answer()
