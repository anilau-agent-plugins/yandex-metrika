import unittest

from scripts.yandex_metrika_cli.api import MetrikaApi
from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.output import redact


class AuthStub:
    def resolve(self, profile): return {"id": profile}, "token-secret"


class TransportStub:
    def __init__(self): self.calls = []
    def request(self, method, url, **kwargs): self.calls.append((method, url, kwargs)); return {"ok": True}


class ApiOutputTests(unittest.TestCase):
    def test_typed_api_uses_get_and_encoded_parameters(self):
        transport = TransportStub(); api = MetrikaApi(AuthStub(), transport)
        api.report(123, "2026-01-01", "2026-01-30", profile="main", metrics=["ym:s:visits"], dimensions=["ym:s:startURL"])
        method, url, _ = transport.calls[0]
        self.assertEqual("GET", method); self.assertIn("ids=123", url); self.assertIn("ym%3As%3Avisits", url)

    def test_counter_path_cannot_be_injected(self):
        with self.assertRaises(AdvisorError): MetrikaApi(AuthStub(), TransportStub()).settings("1/../../goals", "main")

    def test_output_redacts_secret_fields_recursively(self):
        value = redact({"oauthToken": "secret", "nested": [{"Authorization": "OAuth secret"}], "safe": "visible"})
        self.assertEqual("[REDACTED]", value["oauthToken"]); self.assertEqual("[REDACTED]", value["nested"][0]["Authorization"]); self.assertEqual("visible", value["safe"])
