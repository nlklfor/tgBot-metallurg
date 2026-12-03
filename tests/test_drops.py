import os
import unittest
from datetime import datetime, timezone

os.environ.setdefault("BOT_TOKEN", "1:test")

from bot.services.drops import drop_stamp, product_id_from_payload  # noqa: E402


class Drops(unittest.TestCase):
    def test_payload_to_uuid(self):
        self.assertEqual(
            product_id_from_payload("drop_1b9d6bcdbbfd4b2d9b5dab8dfbbd4bed"),
            "1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed",
        )

    def test_non_drop_payloads(self):
        for p in (None, "", "MTL-7K2QPX", "drop_xyz", "drop_" + "a" * 31):
            self.assertIsNone(product_id_from_payload(p), p)

    def test_stamp_in_kyiv(self):
        self.assertEqual(drop_stamp(datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)), "05.12 / 20:00")


if __name__ == "__main__":
    unittest.main()
