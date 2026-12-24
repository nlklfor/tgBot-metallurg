import os
import unittest

os.environ.setdefault("BOT_TOKEN", "1:test")

from bot.services.nova_poshta import NP_NO_DATA_YET, np_status_text  # noqa: E402


class NpStatus(unittest.TestCase):
    def test_not_scanned_yet(self):
        self.assertEqual(np_status_text({"status_code": "3", "status_raw": "Номер не знайдено"}), NP_NO_DATA_YET)
        self.assertEqual(np_status_text({"status_code": "102"}), NP_NO_DATA_YET)
        self.assertEqual(np_status_text({"no_data_yet": True}), NP_NO_DATA_YET)

    def test_normal_status(self):
        self.assertEqual(np_status_text({"status_code": "7", "status_raw": "Прибув у відділення"}), "Прибув у відділення")
        self.assertEqual(np_status_text({}), "—")


if __name__ == "__main__":
    unittest.main()
