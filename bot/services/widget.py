"""
Live order tracker: one Telegram widget message per linked order (Bot API 10.4).

The widget's HTML never changes after it is sent; what it shows comes from its
chat_data (JSON, max 1024 bytes), which the bot rewrites silently on every
status / TTN change and when the customer taps REFRESH. Status changes also
send a short reply message, because widget edits make no notification.

Widgets only work in private chats; the bot falls back to plain messages when
sending one fails (old Telegram app, API error).
"""

import json
import logging
import time
import zlib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

from bot.constants import INTERNATIONAL_ROUTE, LOCAL_ROUTE, STATUS_MAP
from bot.services.nova_poshta import np_status_text
from config import SITE_URL

logger = logging.getLogger(__name__)

KYIV = ZoneInfo("Europe/Kyiv")
MAX_STATE_BYTES = 1024
MAX_HTML_BYTES = 32768
MAX_HTML_ZLIB_BYTES = 4096

# Since 2026-11-13 Telegram refuses widgets from general bots
# (INPUT_MEDIA_WIDGET_NOT_ALLOWED). After such a refusal the bot stops trying
# for BLOCK_RETRY seconds and uses plain messages; it checks again afterwards,
# so the tracker turns itself on once Telegram allows widgets again.
BLOCK_RETRY = 6 * 3600
_blocked_until = 0.0


def widgets_blocked() -> bool:
    return time.monotonic() < _blocked_until


def _build_html() -> str:
    html = (Path(__file__).resolve().parent.parent / "widgets" / "tracker.html").read_text(encoding="utf-8")
    html = (
        html.replace("__ROUTES__", json.dumps({"U": LOCAL_ROUTE, "I": INTERNATIONAL_ROUTE}))
        .replace("__STATUS__", json.dumps(STATUS_MAP, ensure_ascii=False))
        .replace("__SITE__", json.dumps(SITE_URL))
    )
    # Drop indentation and blank lines to stay well under the size limits.
    html = "\n".join(line.strip() for line in html.splitlines() if line.strip())
    raw = html.encode("utf-8")
    packed = len(zlib.compress(raw, 9))
    if len(raw) > MAX_HTML_BYTES or packed > MAX_HTML_ZLIB_BYTES:
        raise ValueError(f"tracker widget too big: {len(raw)} bytes, {packed} compressed")
    return html


TRACKER_HTML = _build_html()


def _stamp() -> str:
    return datetime.now(KYIV).strftime("%d.%m %H:%M")


def widget_state(order: dict, np: dict | None = None) -> str:
    """Compact JSON the widget renders. Keys: c code, z zone (U/I), i stage index,
    s status, t TTN, n NP status text, y NP city, u updated (Kyiv time)."""
    state = {
        "c": order["order_number"],
        "z": "U" if order.get("shipping_zone") == "Ukraine" else "I",
        "i": int(order.get("current_status_index") or 0),
        "s": order.get("status") or "",
        "u": _stamp(),
    }
    if order.get("tracking_number"):
        state["t"] = order["tracking_number"]
    if np:
        state["n"] = np_status_text(np)[:120]
        state["y"] = str(np.get("city_recipient") or "")[:60]
    out = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    while len(out.encode("utf-8")) > MAX_STATE_BYTES and state.get("n"):
        state["n"] = state["n"][:-10]
        out = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    return out


def tracker_caption(code: str) -> str:
    return (
        f"<b>// UPDATES_LINKED</b> <code>{code}</code>\n"
        "This tracker updates itself. Status changes also arrive as a short message."
    )


async def send_tracker(bot: Bot, chat_id: int, order: dict, np: dict | None = None) -> int | None:
    """Sends a tracker widget. Returns its message_id, or None if it couldn't be sent."""
    global _blocked_until
    if widgets_blocked():
        return None
    try:
        msg = await bot.send_widget(
            chat_id=chat_id,
            html=TRACKER_HTML,
            chat_data=widget_state(order, np),
            caption=tracker_caption(order["order_number"]),
            allow_queries=True,
        )
        return msg.message_id
    except TelegramBadRequest as e:
        if "WIDGET_NOT_ALLOWED" in str(e).upper():
            _blocked_until = time.monotonic() + BLOCK_RETRY
            logger.warning("Telegram refuses widgets for this bot; plain messages for the next %sh", BLOCK_RETRY // 3600)
        else:
            logger.warning("send_widget failed for %s: %s", order.get("order_number"), e)
        return None
    except Exception:
        logger.warning("send_widget failed for %s", order.get("order_number"), exc_info=True)
        return None


async def update_tracker(bot: Bot, chat_id: int, message_id: int, state: str) -> bool:
    """Rewrites the widget's state. False if the message is gone (deleted by the user)."""
    try:
        await bot.edit_message_widget_data(chat_id=chat_id, message_id=message_id, chat_data=state)
        return True
    except TelegramBadRequest as e:
        text = str(e).lower()
        if "not modified" in text:
            return True
        logger.info("Widget %s in chat %s not editable: %s", message_id, chat_id, e)
        return False
