import json
import io
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

from scripts.yandex_metrika_cli.artifacts import ArtifactStore
from scripts.yandex_metrika_cli.contracts import validate
from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.goal_changes import create_goal_plan
from scripts.yandex_metrika_cli.goal_updates import update_goal_plan
from scripts.yandex_metrika_cli.mutation_apply import apply_plan, reconcile_receipt
from scripts.yandex_metrika_cli.mutation_contracts import CAPABILITIES
from scripts.yandex_metrika_cli.goal_policy import capability_registry
from scripts.yandex_metrika_cli.mutation_plans import confirmation_phrase, read_mutation_artifact
from scripts.yandex_metrika_cli.mutation_transport import MutationTransport


NOW = datetime(2026, 8, 17, 8, 0, tzinfo=timezone.utc)


class FakeAuth:
    def __init__(self, write=True):
        self.profile = {
            "id": "business", "login": "owner@example.test", "clientId": "client-1234",
            "declaredScopes": ["metrika:read", *(["metrika:write"] if write else [])],
            "writeReadiness": "declared-not-remotely-verifiable",
        }

    def resolve(self, profile_id=None):
        if profile_id != "business": raise AssertionError(profile_id)
        return dict(self.profile), "local-test-token"

    @staticmethod
    def public(profile): return dict(profile)


class FakeApi:
    def __init__(self, goals=None, permission="edit"):
        self.goals_state = list(goals or [])
        self.permission = permission
        self.calls = []

    def counters(self, profile=None):
        self.calls.append(("GET counters", profile))
        return {"counters": [{"id": 123, "permission": self.permission}]}

    def goals(self, counter, profile=None):
        self.calls.append(("GET goals", counter, profile))
        return {"goals": [dict(item) for item in self.goals_state]}

    def goal(self, counter, goal, profile=None):
        self.calls.append(("GET goal", counter, goal, profile))
        found = next((item for item in self.goals_state if item.get("id") == goal), None)
        if found is None: raise AdvisorError("HTTP_ERROR", "not found")
        return {"goal": dict(found)}


class FakeMutation:
    def __init__(self, callback=None, error=None):
        self.callback = callback
        self.error = error
        self.calls = []

    def send(self, operation, **kwargs):
        self.calls.append((operation, kwargs["counter"], kwargs["resource_id"], kwargs["candidate"]))
        if self.callback: self.callback(operation, kwargs)
        if self.error: raise self.error
        return {"status": 200, "payload": {"goal": kwargs["candidate"]}}


def write_json(root, name, value):
    path = Path(root) / name
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def create_spec(root):
    return write_json(root, "create.json", {
        "schemaVersion": 1, "artifactType": "goal-create-spec",
        "businessOutcome": "Подтверждённая заявка", "goalType": "action",
        "name": "Lead sent", "eventName": "lead_sent",
    })


def goal(name="Lead sent", event="lead_sent"):
    return {"id": 42, "name": name, "type": "action", "goal_source": "user", "status": "Active", "conditions": [{"type": "exact", "url": event}]}


def context(root):
    return ArtifactStore(root).write("project-profile", {
        "profileId": "business", "counterId": 123,
        "business": {"model": "leadgen", "outcomes": ["Заявка"], "confirmedByUser": True,
                     "goalMap": {"primaryGoalId": 42, "funnelGoalIds": [], "supportingGoalIds": [], "confirmedByUser": True}},
        "evidence": {},
    })


def update_spec(root):
    return write_json(root, "update.json", {
        "schemaVersion": 1, "artifactType": "goal-update-spec", "businessReason": "Уточнить основную заявку",
        "goalId": 42, "expectedGoalType": "action", "changes": {"name": "Qualified lead", "eventName": "qualified_lead"},
    })


class MutationApplyTests(unittest.TestCase):
    def create_plan(self, root, api):
        return create_goal_plan(api, FakeAuth(), root, profile_id="business", counter=123, spec_path=create_spec(root), created_at=NOW)["plan"]

    def update_plan(self, root, api):
        ctx = context(root)
        plan = update_goal_plan(api, FakeAuth(), root, profile_id="business", counter=123, goal=42, spec_path=update_spec(root), context_path=ctx["path"], created_at=NOW)["plan"]
        return plan, ctx

    def test_network_registry_exactly_matches_attested_offline_policy(self):
        policy = capability_registry()["operations"]
        self.assertEqual(set(policy), set(CAPABILITIES))
        for operation, registered in CAPABILITIES.items():
            self.assertEqual(policy[operation]["method"], registered.method)
            self.assertEqual(policy[operation]["endpointTemplate"], registered.path_template)

    def test_create_is_sent_once_then_verified_by_independent_get(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            plan = self.create_plan(root, api)
            def create(_, kwargs): api.goals_state.append({"id": 99, "goal_source": "user", "status": "Active", **kwargs["candidate"]})
            transport = FakeMutation(callback=create)
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("VERIFIED", result["status"])
            self.assertEqual(1, result["networkMutationCount"])
            self.assertFalse(result["automaticRetryPerformed"])
            self.assertEqual(1, len(transport.calls))
            receipt = result["receipt"]["artifact"]
            self.assertEqual("RESPONDED", receipt["delivery"]["state"])
            self.assertEqual("VERIFIED", receipt["readback"]["state"])
            self.assertEqual(99, receipt["resource"]["id"])
            self.assertEqual("SCHEDULED", receipt["measurementFollowUp"]["status"])
            self.assertEqual("2026-08-24", receipt["measurementFollowUp"]["earliestReviewDate"])
            self.assertFalse(receipt["measurementFollowUp"]["businessEffectProven"])
            self.assertTrue(validate("mutation-receipt", result["receipt"]["path"])["valid"])
            with self.assertRaises(AdvisorError) as raised:
                apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("OPERATION_ALREADY_ATTEMPTED", raised.exception.code)
            self.assertEqual(1, len(transport.calls))

    def test_same_plan_is_single_use_even_if_source_is_restored(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            plan = self.create_plan(root, api)
            transport = FakeMutation(error=AdvisorError("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", "unknown"))
            first = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("UNRESOLVED", first["status"])
            with self.assertRaises(AdvisorError) as raised:
                apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("OPERATION_ALREADY_ATTEMPTED", raised.exception.code)
            self.assertEqual(1, len(transport.calls))

    def test_unknown_delivery_can_be_verified_without_retry(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            plan = self.create_plan(root, api)
            def delivered(_, kwargs): api.goals_state.append({"id": 77, "goal_source": "user", "status": "Active", **kwargs["candidate"]})
            transport = FakeMutation(callback=delivered, error=AdvisorError("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", "unknown"))
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("VERIFIED", result["status"])
            self.assertEqual("UNKNOWN", result["receipt"]["artifact"]["delivery"]["state"])
            self.assertEqual(1, len(transport.calls))

    def test_unresolved_delivery_reconciles_with_get_only(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            plan = self.create_plan(root, api)
            transport = FakeMutation(error=AdvisorError("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", "unknown"))
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("UNRESOLVED", result["status"])
            api.goals_state.append({"id": 88, "goal_source": "user", "status": "Active", **plan["artifact"]["after"]})
            reconciled = reconcile_receipt(api, FakeAuth(), root, receipt_path=result["receipt"]["path"], reconciled_at=NOW)
            self.assertEqual("VERIFIED", reconciled["status"])
            self.assertEqual(0, reconciled["networkMutationCount"])
            self.assertEqual(1, len(transport.calls))

    def test_reconciliation_keeps_multiple_create_matches_unresolved(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            plan = self.create_plan(root, api)
            transport = FakeMutation(error=AdvisorError("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", "unknown"))
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            for goal_id in (70, 71): api.goals_state.append({"id": goal_id, "goal_source": "user", "status": "Active", **plan["artifact"]["after"]})
            reconciled = reconcile_receipt(api, FakeAuth(), root, receipt_path=result["receipt"]["path"], reconciled_at=NOW)
            self.assertEqual("UNRESOLVED", reconciled["status"])
            self.assertEqual("AMBIGUOUS", reconciled["receipt"]["artifact"]["readback"]["state"])
            self.assertEqual(0, reconciled["networkMutationCount"])

    def test_provider_rejection_is_failed_safe_when_readback_finds_no_change(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            plan = self.create_plan(root, api)
            transport = FakeMutation(error=AdvisorError("MUTATION_REJECTED_BY_PROVIDER", "rejected", details={"status": 403}))
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("FAILED_SAFE", result["status"])
            self.assertEqual("NOT_FOUND", result["receipt"]["artifact"]["readback"]["state"])

    def test_update_rejection_normalizes_integer_favorite_for_readback_hash(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi([goal() | {"is_favorite": 0}])
            plan, ctx = self.update_plan(root, api)
            error = AdvisorError(
                "MUTATION_REJECTED_BY_PROVIDER", "rejected",
                details={"status": 400, "providerErrorCode": "invalid_parameter", "providerErrorMessage": "Invalid goal status"},
            )
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), context_path=ctx["path"], transport=FakeMutation(error=error), attempted_at=NOW)
            receipt = result["receipt"]["artifact"]
            self.assertEqual("FAILED_SAFE", result["status"])
            self.assertEqual("MISMATCH", receipt["readback"]["state"])
            self.assertIsNotNone(receipt["readback"]["actualStateSha256"])
            self.assertEqual("invalid_parameter", receipt["delivery"]["providerErrorCode"])
            self.assertEqual("Invalid goal status", receipt["delivery"]["providerErrorMessage"])

    def test_update_requires_context_and_verifies_exact_goal(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi([goal()])
            plan, ctx = self.update_plan(root, api)
            def update(_, kwargs): api.goals_state[0] = {"goal_source": "user", **kwargs["candidate"]}
            transport = FakeMutation(callback=update)
            with self.assertRaises(AdvisorError) as raised:
                apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=transport, attempted_at=NOW)
            self.assertEqual("PRIMARY_GOAL_CONTEXT_CHANGED", raised.exception.code)
            self.assertEqual([], transport.calls)
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), context_path=ctx["path"], transport=transport, attempted_at=NOW)
            self.assertEqual("VERIFIED", result["status"])
            self.assertEqual("qualified_lead", api.goals_state[0]["conditions"][0]["url"])

    def test_update_readback_mismatch_is_unresolved_and_not_retried(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi([goal()])
            plan, ctx = self.update_plan(root, api)
            transport = FakeMutation()
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), context_path=ctx["path"], transport=transport, attempted_at=NOW)
            self.assertEqual("UNRESOLVED", result["status"])
            self.assertEqual("MISMATCH", result["receipt"]["artifact"]["readback"]["state"])
            self.assertEqual(1, len(transport.calls))

    def test_stale_wrong_confirmation_and_missing_write_scope_stop_before_network(self):
        cases = ["confirmation", "stale", "scope"]
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as root:
                api = FakeApi()
                plan = self.create_plan(root, api)
                transport = FakeMutation()
                confirmation = confirmation_phrase(plan["artifact"])
                auth = FakeAuth()
                if case == "confirmation": confirmation = "Применить wrong"
                if case == "stale": api.goals_state.append(goal())
                if case == "scope": auth = FakeAuth(write=False)
                with self.assertRaises(AdvisorError):
                    apply_plan(api, auth, root, plan_path=plan["path"], confirmation=confirmation, transport=transport, attempted_at=NOW)
                self.assertEqual([], transport.calls)

    def test_mutation_transport_uses_fixed_post_and_never_retries(self):
        calls = []
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://api-metrika.yandex.net/management/v1/counter/123/goals"
            def read(self, limit): return b'{"goal":{"id":9}}'
        def opener(request, **kwargs):
            calls.append(request)
            return Response()
        result = MutationTransport(opener=opener).send("goal.create.action", counter=123, resource_id=None, candidate={"name": "Lead", "type": "action", "conditions": [{"type": "exact", "url": "lead_sent"}]}, token="secret-token")
        self.assertEqual(200, result["status"])
        self.assertEqual(1, len(calls))
        self.assertEqual("POST", calls[0].get_method())
        self.assertEqual("https://api-metrika.yandex.net/management/v1/counter/123/goals", calls[0].full_url)

    def test_transport_timeout_is_unknown_and_not_retried(self):
        calls = []
        def opener(request, **kwargs):
            calls.append(request)
            raise TimeoutError()
        with self.assertRaises(AdvisorError) as raised:
            candidate = {key: value for key, value in goal().items() if key != "goal_source"}
            MutationTransport(opener=opener).send("goal.update.action", counter=123, resource_id=42, candidate=candidate, token="secret-token")
        self.assertEqual("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", raised.exception.code)
        self.assertEqual(1, len(calls))

    def test_transport_serializes_favorite_as_provider_integer(self):
        calls = []
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def geturl(self): return "https://api-metrika.yandex.net/management/v1/counter/123/goal/42"
            def read(self, limit): return b'{"goal":{"id":42}}'
        def opener(request, **kwargs):
            calls.append(request)
            return Response()
        candidate = {key: value for key, value in goal().items() if key != "goal_source"}
        candidate["is_favorite"] = True
        MutationTransport(opener=opener).send("goal.update.action", counter=123, resource_id=42, candidate=candidate, token="secret-token")
        self.assertEqual(1, json.loads(calls[0].data.decode("utf-8"))["goal"]["is_favorite"])

    def test_transport_redirect_is_blocked_without_following(self):
        calls = []
        def opener(request, **kwargs):
            calls.append(request)
            raise urllib.error.HTTPError(request.full_url, 302, "redirect", {}, None)
        with self.assertRaises(AdvisorError) as raised:
            MutationTransport(opener=opener).send("goal.create.url", counter=123, resource_id=None, candidate={"name": "Thanks", "type": "url", "conditions": [{"type": "exact", "url": "/thanks"}]}, token="secret-token")
        self.assertEqual("MUTATION_REDIRECT_BLOCKED", raised.exception.code)
        self.assertEqual(1, len(calls))

    def test_transport_keeps_only_bounded_structured_provider_error(self):
        calls = []
        def opener(request, **kwargs):
            calls.append(request)
            body = json.dumps({"errors": [{"error_type": "invalid_parameter", "message": "Goal status is required"}], "token": "must-not-persist"}).encode()
            raise urllib.error.HTTPError(request.full_url, 400, "bad request", {}, io.BytesIO(body))
        with self.assertRaises(AdvisorError) as raised:
            candidate = {key: value for key, value in goal().items() if key != "goal_source"}
            MutationTransport(opener=opener).send("goal.update.action", counter=123, resource_id=42, candidate=candidate, token="secret-token")
        self.assertEqual("MUTATION_REJECTED_BY_PROVIDER", raised.exception.code)
        self.assertEqual("invalid_parameter", raised.exception.details["providerErrorCode"])
        self.assertEqual("Goal status is required", raised.exception.details["providerErrorMessage"])
        self.assertNotIn("token", json.dumps(raised.exception.details).lower())
        self.assertEqual(1, len(calls))

    def test_receipt_contains_no_token_identity_or_absolute_path(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            plan = self.create_plan(root, api)
            result = apply_plan(api, FakeAuth(), root, plan_path=plan["path"], confirmation=confirmation_phrase(plan["artifact"]), transport=FakeMutation(error=AdvisorError("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", "unknown")), attempted_at=NOW)
            serialized = json.dumps(read_mutation_artifact(result["receipt"]["path"], "mutation-receipt"), ensure_ascii=False).lower()
            self.assertNotIn("local-test-token", serialized)
            self.assertNotIn("owner@example", serialized)
            self.assertNotIn(str(Path(root).resolve()).lower(), serialized)


if __name__ == "__main__":
    unittest.main()
