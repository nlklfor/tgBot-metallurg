import html
import json
import logging

from aiogram import Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.constants import START_MESSAGE, STATUS_MAP, SYSTEM_ERROR, TOO_MANY_ATTEMPTS, route_for, stage_index
from bot.handlers.status import is_rate_limited
from bot.keyboards.main import main_keyboard
from bot.services.drops import declassified_text, drop_stamp, object_keyboard, product_id_from_payload, subscribe
from bot.services.nova_poshta import get_np_status
from bot.services.offers import link_chat, link_code_from_payload, linked_text
from bot.services.order import set_widget_message, subscribe_chat_to_order
from bot.services.users import save_bot_user
from bot.services.widget import send_tracker, update_tracker, widgets_blocked
from bot.text import normalize_code

logger = logging.getLogger(__name__)
router = Router()


async def _remember_user(message: Message) -> None:
    if message.chat.type == "private":
        await save_bot_user(message.chat.id, message.from_user.username)


# Deep link from the website's order-confirmed screen:
# t.me/metallurgTm_bot?start=MTL-XXXXXX → follow that order's status.
# Registered before the plain /start handler, which would also match.
@router.message(CommandStart(deep_link=True))
async def start_with_order(message: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    await _remember_user(message)
    product_id = product_id_from_payload(command.args)
    if product_id:
        await _arm_drop(message, product_id)
        return
    link_code = link_code_from_payload(command.args)
    if link_code:
        await _link_offer(message, link_code)
        return
    code = normalize_code(command.args)
    if not code:
        await start(message, state)
        return

    if is_rate_limited(message.chat.id):
        await message.answer(TOO_MANY_ATTEMPTS, reply_markup=main_keyboard())
        return

    try:
        result, order = await subscribe_chat_to_order(code, message.chat.id)
    except Exception:
        logger.exception("subscribe_chat_to_order(%s) failed", code)
        await message.answer(
            "<b>// SYSTEM_ERROR</b>\n\nCould not link the order right now. Try the link again in a minute.",
            reply_markup=main_keyboard(),
        )
        return

    if result == "missing":
        text = f"<b>// ERROR_404</b>\n\nOrder <code>{code}</code> was not found."
    elif result == "taken":
        text = (
            f"<b>// ACCESS_DENIED</b>\n\nOrder <code>{code}</code> already sends updates "
            "to another Telegram account. Press [ CONTACT_OPERATOR ] if this is your order."
        )
    else:
        if await _send_live_tracker(message, code, order):
            return
        route = route_for(order)
        lines = [
            "<b>// UPDATES_LINKED</b>",
            "",
            f"ORDER: <code>{code}</code>",
            f"STATUS: {STATUS_MAP.get(order['status'], '[ UNKNOWN ]')}",
        ]
        if order["status"] != "cancelled":
            lines.append(f"STAGE: [ {route[stage_index(order, route)]} ]")
        if order.get("tracking_number"):
            lines.append(f"TTN: <code>{html.escape(order['tracking_number'])}</code>")
        lines += ["", "You'll get a message here when the status changes or a TTN is assigned."]
        text = "\n".join(lines)

    await message.answer(text, reply_markup=main_keyboard())


async def _arm_drop(message: Message, product_id: str) -> None:
    """NOTIFY_ME from a DECLASSIFIED drop page."""
    try:
        result, product = await subscribe(product_id, message.chat.id)
    except Exception:
        logger.exception("drop subscribe(%s) failed", product_id)
        await message.answer(SYSTEM_ERROR, reply_markup=main_keyboard())
        return
    if result == "missing":
        await message.answer("<b>// ERROR_404</b>\n\nThis drop doesn't exist anymore.", reply_markup=main_keyboard())
    elif result == "released":
        await message.answer(
            declassified_text(product["name"]), reply_markup=object_keyboard(product["slug"])
        )
    else:
        await message.answer(
            "<b>// NOTIFY_ME: ARMED</b>\n\n"
            f"Classified object, drop {drop_stamp(product['drop_at'])} Kyiv.\n"
            "You'll get a message here at T-0.",
            reply_markup=main_keyboard(),
        )


async def _link_offer(message: Message, link_code: str) -> None:
    """ALSO_GET_IT_IN_TELEGRAM after a MAKE_OFFER on the site."""
    try:
        result, row = await link_chat(link_code, message.chat.id)
    except Exception:
        logger.exception("link_chat(offer) failed")
        await message.answer(SYSTEM_ERROR, reply_markup=main_keyboard())
        return
    if result == "missing":
        text = "<b>// ERROR_404</b>\n\nThis offer link doesn't exist."
    elif result == "taken":
        text = "<b>// ACCESS_DENIED</b>\n\nThis offer already sends its answer to another Telegram account."
    else:
        text = linked_text(row)
    await message.answer(text, reply_markup=main_keyboard())


async def _send_live_tracker(message: Message, code: str, order: dict) -> bool:
    """Sends the live tracker widget for a freshly linked order (its caption says
    the order is linked). False → the caller sends the plain text instead."""
    bot = message.bot
    if widgets_blocked():
        return False
    ttn = order.get("tracking_number")
    np = None
    if ttn and order.get("shipping_zone") == "Ukraine" and order["status"] != "cancelled":
        np = await get_np_status(ttn)
    message_id = await send_tracker(bot, message.chat.id, {**order, "order_number": code}, np)
    if not message_id:
        return False
    old_id = order.get("customer_widget_message_id")
    try:
        await set_widget_message(code, message_id)
    except Exception:
        logger.exception("set_widget_message(%s) failed", code)
    if old_id and old_id != message_id:
        # The previous tracker freezes; point it to the new one.
        await update_tracker(bot, message.chat.id, old_id, json.dumps({"c": code, "m": 1}))
    return True


@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await _remember_user(message)
    await message.answer(START_MESSAGE, reply_markup=main_keyboard(), disable_web_page_preview=True)
