import unittest
import json

from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.transport import GetOnlyTransport


class TransportTests(unittest.TestCase):
    def test_every_mutation_method_is_blocked_before_opener(self):
        calls = []
        transport = GetOnlyTransport(opener=lambda *args, **kwargs: calls.append(args))
        for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD"):
            with self.subTest(method=method), self.assertRaises(AdvisorError) as raised:
                transport.request(method, "https://api-metrika.yandex.net/management/v1/counters")
            self.assertEqual("MUTATION_NOT_AVAILABLE_IN_V1", raised.exception.code)
        self.assertEqual([], calls)

    def test_endpoint_allowlist_rejects_credentials_and_foreign_hosts(self):
        transport = GetOnlyTransport(opener=lambda *args, **kwargs: None)
        for url in ("http://api-metrika.yandex.net/x", "https://example.com/x", "https://user:pass@api-metrika.yandex.net/x"):
            with self.subTest(url=url), self.assertRaises(AdvisorError) as raised:
                transport.request("GET", url)
            self.assertEqual("ENDPOINT_NOT_ALLOWED", raised.exception.code)

    def test_get_response_is_bounded_and_decoded(self):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, limit): return json.dumps({"ok": True}).encode()
        calls = []
        def opener(request, **kwargs): calls.append(request); return Response()
        value = GetOnlyTransport(opener=opener).request("GET", "https://api-metrika.yandex.net/management/v1/counters")
        self.assertEqual({"ok": True}, value); self.assertEqual("GET", calls[0].get_method())
