import json
import os
import unittest
import zlib

os.environ.setdefault("BOT_TOKEN", "1:test")

from bot.services.widget import (  # noqa: E402
    MAX_HTML_BYTES,
    MAX_HTML_ZLIB_BYTES,
    MAX_STATE_BYTES,
    TRACKER_HTML,
    widget_state,
)

ORDER = {
    "order_number": "MTL-7K2QPX",
    "shipping_zone": "Ukraine",
    "current_status_index": 2,
    "status": "shipped",
    "tracking_number": "20450000000000",
}


class TrackerWidget(unittest.TestCase):
    def test_html_fits_telegram_limits(self):
        raw = TRACKER_HTML.encode("utf-8")
        self.assertLessEqual(len(raw), MAX_HTML_BYTES)
        self.assertLessEqual(len(zlib.compress(raw, 9)), MAX_HTML_ZLIB_BYTES)
        self.assertNotIn("__ROUTES__", TRACKER_HTML)
        self.assertNotIn("__STATUS__", TRACKER_HTML)

    def test_state_keys(self):
        s = json.loads(widget_state(ORDER, {"status_raw": "Прибув", "city_recipient": "Львів"}))
        self.assertEqual((s["c"], s["z"], s["i"], s["s"], s["t"]), ("MTL-7K2QPX", "U", 2, "shipped", "20450000000000"))
        self.assertEqual((s["n"], s["y"]), ("Прибув", "Львів"))

    def test_international_without_ttn(self):
        s = json.loads(widget_state({**ORDER, "shipping_zone": "International", "tracking_number": None}))
        self.assertEqual(s["z"], "I")
        self.assertNotIn("t", s)

    def test_state_stays_under_1024_bytes(self):
        out = widget_state(ORDER, {"status_raw": "Ї" * 2000, "city_recipient": "Ї" * 2000})
        self.assertLessEqual(len(out.encode("utf-8")), MAX_STATE_BYTES)


if __name__ == "__main__":
    unittest.main()
