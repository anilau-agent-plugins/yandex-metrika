import tempfile
import unittest
from pathlib import Path

from scripts.yandex_metrika_cli.secure_store import WindowsStore


class SecureStoreTests(unittest.TestCase):
    @unittest.skipUnless(__import__("platform").system() == "Windows", "DPAPI test runs on Windows")
    def test_windows_dpapi_roundtrip_and_delete(self):
        with tempfile.TemporaryDirectory() as root:
            store = WindowsStore(Path(root)); store.put("profile:test:oauth", b"secret-value")
            self.assertEqual(b"secret-value", store.get("profile:test:oauth"))
            files = list((Path(root) / "secrets").glob("*.dpapi"))
            self.assertEqual(1, len(files)); self.assertNotIn(b"secret-value", files[0].read_bytes())
            self.assertTrue(store.delete("profile:test:oauth")); self.assertFalse(store.delete("profile:test:oauth"))
