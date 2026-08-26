import tempfile
import unittest
from pathlib import Path

from scripts.yandex_metrika_cli.site import inspect_local


class SiteTests(unittest.TestCase):
    def test_local_scan_finds_tag_and_skips_vendor(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "index.html").write_text('<script src="https://mc.yandex.ru/metrika/tag.js"></script><script>ym(12345,"init");ym(12345,"reachGoal","lead_sent")</script>', encoding="utf-8")
            Path(root, "vendor").mkdir(); Path(root, "vendor", "ignored.js").write_text("ym(12345)", encoding="utf-8")
            result = inspect_local(root, counter=12345)
            self.assertEqual(1, result["scannedFiles"])
            self.assertEqual("index.html", result["findings"][0]["file"])
            self.assertEqual(["lead_sent"], result["literalReachGoalEvents"])

    def test_local_scan_finds_configured_server_side_goal_events(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, ".env.example").write_text("YANDEX_METRIKA_PAYMENT_TARGET=subscription_payment_confirmed", encoding="utf-8")
            Path(root, "services.php").write_text("'payment_target' => env('YANDEX_METRIKA_PAYMENT_TARGET', 'subscription_payment_confirmed')", encoding="utf-8")
            result = inspect_local(root, counter=12345)
            self.assertEqual(["subscription_payment_confirmed"], result["configuredGoalEvents"])
