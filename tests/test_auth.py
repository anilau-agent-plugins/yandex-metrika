import tempfile
import unittest
from pathlib import Path

from scripts.yandex_metrika_cli.auth import AuthService
from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.state import StateStore


class MemorySecrets:
    def __init__(self): self.values = {}
    def put(self, key, value): self.values[key] = value
    def get(self, key): return self.values[key]
    def delete(self, key): return self.values.pop(key, None) is not None


class FakeTransport:
    def __init__(self, login="owner", client_id="client-1234"): self.login = login; self.client_id = client_id; self.calls = []
    def request(self, method, url, **kwargs):
        self.calls.append((method, url))
        if "login.yandex.ru" in url: return {"login": self.login, "client_id": self.client_id}
        return {"counters": [{"id": 1, "name": "Site", "permission": "own"}]}


class AuthTests(unittest.TestCase):
    def service(self, root, env=None, transport=None, secrets=None):
        return AuthService(state=StateStore(state_dir=Path(root)), secrets=secrets or MemorySecrets(),
                           transport=transport or FakeTransport(), env=env or {})

    def test_consent_requests_read_and_write(self):
        preview = AuthService.consent_preview(False)
        self.assertEqual(["metrika:read", "metrika:write"], preview["scopes"])
        self.assertIn("GET-only", preview["pluginCapability"])

    def test_guide_prefers_assisted_discovery_before_manual_steps(self):
        guide = AuthService.guide()
        self.assertEqual("assisted-with-user-permission", guide["onboarding"]["preferredMode"])
        self.assertTrue(guide["onboarding"]["offerAssistanceBeforeManualInstructions"])
        self.assertIn("compatible-yandex-plugin-metadata", guide["onboarding"]["discoveryOrder"])
        self.assertIn("OAuth-consent", guide["onboarding"]["userOnlyActions"])

    def test_organization_adds_business_scope(self):
        self.assertIn("passport:business", AuthService.consent_preview(True)["scopes"])

    def test_setup_uses_environment_and_creates_switchable_profile(self):
        with tempfile.TemporaryDirectory() as root:
            secrets = MemorySecrets(); service = self.service(root, {"YANDEX_METRIKA_OAUTH_TOKEN": "token-value"}, secrets=secrets)
            profile = service.setup("main-account", "client-1234")
            self.assertEqual("owner", profile["login"])
            self.assertNotIn("secretRef", profile)
            self.assertEqual("declared-not-remotely-verifiable", profile["writeReadiness"])
            self.assertEqual("main-account", service.profiles()["activeProfileId"])
            self.assertEqual(b"token-value", secrets.values["profile:main-account:oauth"])

    def test_interactive_setup_reads_hidden_token_without_environment(self):
        with tempfile.TemporaryDirectory() as root:
            secrets = MemorySecrets(); prompts = []
            profile = self.service(root, secrets=secrets).setup(
                "interactive", "client-1234", interactive=True,
                secret_reader=lambda prompt: prompts.append(prompt) or "token-value")
            self.assertEqual("owner", profile["login"])
            self.assertEqual(["OAuth token (input hidden): "], prompts)
            self.assertEqual(b"token-value", secrets.values["profile:interactive:oauth"])

    def test_interactive_setup_rejects_empty_hidden_input(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaises(AdvisorError) as raised:
            self.service(root).setup("interactive", "client-1234", interactive=True, secret_reader=lambda _: "")
        self.assertEqual("TOKEN_INPUT_MISSING", raised.exception.code)

    def test_missing_token_is_rejected(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaises(AdvisorError) as raised:
            self.service(root).setup("main-account", "client-1234")
        self.assertEqual("TOKEN_ENV_MISSING", raised.exception.code)

    def test_client_mismatch_is_rejected_before_storage(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaises(AdvisorError) as raised:
            self.service(root, {"YANDEX_METRIKA_OAUTH_TOKEN": "token-value"}, FakeTransport(client_id="other-client")).setup("main-account", "client-1234")
        self.assertEqual("CLIENT_ID_MISMATCH", raised.exception.code)

    def test_forget_requires_exact_confirmation(self):
        with tempfile.TemporaryDirectory() as root:
            secrets = MemorySecrets(); service = self.service(root, {"YANDEX_METRIKA_OAUTH_TOKEN": "token-value"}, secrets=secrets)
            service.setup("main-account", "client-1234")
            with self.assertRaises(AdvisorError): service.forget("main-account", "wrong")
            result = service.forget("main-account", "main-account")
            self.assertTrue(result["localCredentialDeleted"]); self.assertFalse(result["remoteGrantRevoked"])

    def test_successful_mutation_readback_can_record_write_readiness(self):
        with tempfile.TemporaryDirectory() as root:
            service = self.service(root, {"YANDEX_METRIKA_OAUTH_TOKEN": "token-value"})
            service.setup("main-account", "client-1234")
            service.mark_write_verified("main-account")
            self.assertEqual("verified-by-successful-goal-mutation-readback", service.status("main-account")["writeReadiness"])
            self.assertEqual("verified-by-successful-goal-mutation-readback", service.doctor("main-account")["writeScope"])
            compatibility = service.doctor("main-account")["protectedGoalMutations"]["liveCompatibility"]
            self.assertEqual([
                "goal.create.action", "goal.create.url", "goal.update.action", "goal.update.url",
            ], compatibility["verifiedOperations"])
            self.assertEqual([], compatibility["unverifiedOperations"])
            self.assertTrue(compatibility["allOperationsVerified"])
