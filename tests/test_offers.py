import os
import unittest
from datetime import datetime, timezone

os.environ.setdefault("BOT_TOKEN", "1:test")

from bot.services.offers import answer_message, kyiv_stamp, link_code_from_payload, uah  # noqa: E402


class Offers(unittest.TestCase):
    def test_payload(self):
        code = "0123456789abcdef0123456789abcdef"
        self.assertEqual(link_code_from_payload(f"offer_{code}"), code)
        for p in (None, "", "MTL-7K2QPX", "drop_" + code, "offer_" + code[:-1], "offer_" + "g" * 32):
            self.assertIsNone(link_code_from_payload(p), p)

    def test_uah(self):
        self.assertEqual(uah(4200), "4 200 UAH")

    def test_stamp(self):
        self.assertEqual(kyiv_stamp(datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)), "22.12 / 12:00")

    def test_accepted_has_checkout_link(self):
        text, kb = answer_message(
            {
                "status": "accepted",
                "name": "AJ1 <High>",
                "size": "44",
                "amount": 4000,
                "token": "t" * 48,
                "slug": "aj1",
                "expires_at": datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
            }
        )
        self.assertIn("OFFER_ACCEPTED", text)
        self.assertIn("AJ1 &lt;High&gt;", text)
        self.assertTrue(kb.inline_keyboard[0][0].url.endswith("/offer/" + "t" * 48))

    def test_declined_links_object(self):
        text, kb = answer_message(
            {"status": "declined", "name": "AJ1", "size": None, "amount": 1, "token": None, "slug": "aj1"}
        )
        self.assertIn("OFFER_DECLINED", text)
        self.assertTrue(kb.inline_keyboard[0][0].url.endswith("/product/aj1"))


if __name__ == "__main__":
    unittest.main()
