import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.yandex_metrika_cli.artifacts import ArtifactStore
from scripts.yandex_metrika_cli.contracts import validate
from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.goal_updates import update_goal_plan
from scripts.yandex_metrika_cli.mutation_plans import confirmation_phrase, verify_plan_confirmation


NOW = datetime(2026, 8, 17, 6, 0, tzinfo=timezone.utc)


class FakeAuth:
    profile = {
        "id": "business",
        "login": "owner@example.test",
        "clientId": "customer-client-123",
        "writeReadiness": "declared-not-remotely-verifiable",
    }

    def __init__(self, write_readiness=None):
        self.profile = dict(type(self).profile)
        if write_readiness is not None:
            self.profile["writeReadiness"] = write_readiness

    def resolve(self, profile_id=None):
        if profile_id != self.profile["id"]:
            raise AssertionError("unexpected profile")
        return dict(self.profile), "unused-token"

    @staticmethod
    def public(profile):
        return dict(profile)


class FakeApi:
    def __init__(self, goal, goals=None, permission="edit"):
        self.live_goal = goal
        self.all_goals = list(goals if goals is not None else [goal])
        self.permission = permission
        self.calls = []

    def counters(self, profile=None):
        self.calls.append(("GET counters", profile))
        return {"counters": [{"id": 123, "name": "Business", "permission": self.permission}]}

    def goal(self, counter, goal, profile=None):
        self.calls.append(("GET goal", counter, goal, profile))
        return {"goal": dict(self.live_goal)}

    def goals(self, counter, profile=None):
        self.calls.append(("GET goals", counter, profile))
        return {"goals": list(self.all_goals)}


def action_goal(**overrides):
    value = {
        "id": 42,
        "name": "Lead sent",
        "type": "action",
        "goal_source": "user",
        "conditions": [{"type": "exact", "url": "lead_sent"}],
        "default_price": 0,
        "is_favorite": True,
        "status": "Active",
    }
    value.update(overrides)
    return value


def url_goal(**overrides):
    value = {
        "id": 42,
        "name": "Thank you",
        "type": "url",
        "goal_source": "user",
        "conditions": [{"type": "contain", "url": "/thank-you"}],
        "is_favorite": False,
        "status": "Active",
    }
    value.update(overrides)
    return value


def write_spec(root, changes, expected="action", goal_id=42, **extra):
    value = {
        "schemaVersion": 1,
        "artifactType": "goal-update-spec",
        "businessReason": "Точнее измерять подтвержденную заявку",
        "goalId": goal_id,
        "expectedGoalType": expected,
        "changes": changes,
        **extra,
    }
    path = Path(root) / "goal-update.json"
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def write_context(root, primary=42, confirmed=True, profile="business", counter=123):
    return ArtifactStore(root).write("project-profile", {
        "profileId": profile,
        "counterId": counter,
        "business": {
            "model": "leadgen",
            "outcomes": ["Заявка"],
            "confirmedByUser": True,
            "goalMap": {
                "primaryGoalId": primary,
                "funnelGoalIds": [41, 42],
                "supportingGoalIds": [43],
                "confirmedByUser": confirmed,
            },
        },
        "evidence": {},
    })


def assert_code(test, code, callback):
    with test.assertRaises(AdvisorError) as raised:
        callback()
    test.assertEqual(code, raised.exception.code)


class GoalUpdatePlanTests(unittest.TestCase):
    def build(self, root, api, changes, *, expected="action", primary=42, context=None):
        context = context or write_context(root, primary=primary)
        return update_goal_plan(
            api, FakeAuth(), root, profile_id="business", counter=123, goal=42,
            spec_path=write_spec(root, changes, expected), context_path=context["path"], created_at=NOW,
        ), context

    def test_action_update_reads_live_state_and_warns_for_primary_goal(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi(action_goal())
            context = write_context(root)
            context_bytes = Path(context["path"]).read_bytes()
            result, _ = self.build(root, api, {"name": "Qualified lead", "eventName": "qualified_lead"}, context=context)
            self.assertEqual([
                ("GET counters", "business"),
                ("GET goals", 123, "business"),
                ("GET goal", 123, 42, "business"),
            ], api.calls)
            self.assertEqual("lead_sent", result["before"]["conditions"][0]["url"])
            self.assertEqual("qualified_lead", result["after"]["conditions"][0]["url"])
            self.assertEqual(["conditions", "name"], [item["field"] for item in result["diff"]])
            codes = [item["code"] for item in result["plan"]["artifact"]["warnings"]]
            self.assertIn("CONFIRMED_PRIMARY_GOAL_CHANGE", codes)
            self.assertTrue(result["confirmedPrimaryGoal"])
            self.assertFalse(result["goalMapMutationPerformed"])
            self.assertEqual(context_bytes, Path(context["path"]).read_bytes())
            self.assertTrue(result["applyAvailable"])
            self.assertFalse(result["networkMutationPerformed"])

    def test_provider_integer_favorite_is_normalized_before_planning(self):
        with tempfile.TemporaryDirectory() as root:
            result, _ = self.build(root, FakeApi(action_goal(is_favorite=0)), {"favorite": True})
            self.assertIs(result["before"]["is_favorite"], False)
            self.assertIs(result["after"]["is_favorite"], True)
            self.assertEqual(["is_favorite"], [item["field"] for item in result["diff"]])
            warning_codes = [item["code"] for item in result["plan"]["artifact"]["warnings"]]
            self.assertIn("CONFIRMED_PRIMARY_GOAL_METADATA_CHANGE", warning_codes)
            self.assertNotIn("CONFIRMED_PRIMARY_GOAL_CHANGE", warning_codes)

    def test_url_update_preserves_type_and_builds_exact_diff(self):
        with tempfile.TemporaryDirectory() as root:
            result, _ = self.build(
                root, FakeApi(url_goal()),
                {"pageCondition": {"operator": "exact", "value": "/thanks"}}, expected="url",
            )
            self.assertEqual("url", result["after"]["type"])
            self.assertEqual({"type": "exact", "url": "/thanks"}, result["after"]["conditions"][0])
            self.assertEqual(["conditions"], [item["field"] for item in result["diff"]])

    def test_successful_live_write_readiness_removes_unproven_scope_warning(self):
        with tempfile.TemporaryDirectory() as root:
            context = write_context(root)
            result = update_goal_plan(
                FakeApi(url_goal()), FakeAuth("verified-by-successful-goal-mutation-readback"), root,
                profile_id="business", counter=123, goal=42,
                spec_path=write_spec(root, {"favorite": True}, expected="url"),
                context_path=context["path"], created_at=NOW,
            )
            warning_codes = [item["code"] for item in result["plan"]["artifact"]["warnings"]]
            self.assertNotIn("WRITE_SCOPE_DECLARED_NOT_PROVEN", warning_codes)

    def test_hidden_type_changes_are_blocked(self):
        cases = [
            (action_goal(), {"name": "Lead"}, "url", "GOAL_TYPE_MISMATCH"),
            (action_goal(), {"pageCondition": {"operator": "exact", "value": "/thanks"}}, "action", "GOAL_TYPE_CHANGE_NOT_ALLOWED"),
            (url_goal(), {"eventName": "lead_sent"}, "url", "GOAL_TYPE_CHANGE_NOT_ALLOWED"),
        ]
        for goal, changes, expected, code in cases:
            with self.subTest(code=code), tempfile.TemporaryDirectory() as root:
                context = write_context(root)
                assert_code(self, code, lambda: self.build(root, FakeApi(goal), changes, expected=expected, context=context))

    def test_noop_duplicate_provider_managed_and_unknown_fields_fail_closed(self):
        cases = [
            (FakeApi(action_goal()), {"name": "Lead sent"}, {}, "GOAL_NO_CHANGES"),
            (FakeApi(action_goal(), [action_goal(), action_goal(id=8, name="Same", conditions=[{"type": "exact", "url": "new_event"}])]), {"eventName": "new_event"}, {}, "GOAL_SEMANTIC_DUPLICATE"),
            (FakeApi(action_goal(goal_source="auto")), {"name": "New"}, {}, "GOAL_PROVIDER_MANAGED"),
            (FakeApi(action_goal()), {"name": "New"}, {"delete": True}, "V2_FIELD_NOT_ALLOWED"),
        ]
        for api, changes, extra, code in cases:
            with self.subTest(code=code), tempfile.TemporaryDirectory() as root:
                context = write_context(root)
                spec = write_spec(root, changes, **extra)
                assert_code(self, code, lambda: update_goal_plan(
                    api, FakeAuth(), root, profile_id="business", counter=123, goal=42,
                    spec_path=spec, context_path=context["path"], created_at=NOW,
                ))

    def test_context_must_match_and_contain_confirmed_goal_map(self):
        cases = [
            (write_context, {"profile": "other"}, "PLAN_CONTEXT_BINDING_MISMATCH"),
            (write_context, {"counter": 999}, "PLAN_CONTEXT_BINDING_MISMATCH"),
            (write_context, {"confirmed": False}, "CONFIRMED_GOAL_MAP_REQUIRED"),
        ]
        for factory, kwargs, code in cases:
            with self.subTest(code=code), tempfile.TemporaryDirectory() as root:
                context = factory(root, **kwargs)
                assert_code(self, code, lambda: self.build(root, FakeApi(action_goal()), {"name": "New"}, context=context))

    def test_changed_live_state_invalidates_confirmation(self):
        with tempfile.TemporaryDirectory() as root:
            result, context = self.build(root, FakeApi(action_goal()), {"name": "New lead"})
            plan = result["plan"]["artifact"]
            assert_code(self, "SOURCE_STATE_CHANGED", lambda: verify_plan_confirmation(
                result["plan"]["path"], confirmation=confirmation_phrase(plan),
                profile_id="business", provider_login="owner@example.test", client_id="customer-client-123",
                counter_id=123, counter_permission="edit", current_state=action_goal(name="Changed elsewhere"),
                current_context_sha256=context["artifact"]["contentSha256"], checked_at=NOW + timedelta(minutes=1),
            ))

    def test_changed_primary_goal_context_invalidates_confirmation(self):
        with tempfile.TemporaryDirectory() as root:
            result, _ = self.build(root, FakeApi(action_goal()), {"name": "New lead"})
            plan = result["plan"]["artifact"]
            changed_context = write_context(root, primary=99)
            assert_code(self, "PRIMARY_GOAL_CONTEXT_CHANGED", lambda: verify_plan_confirmation(
                result["plan"]["path"], confirmation=confirmation_phrase(plan),
                profile_id="business", provider_login="owner@example.test", client_id="customer-client-123",
                counter_id=123, counter_permission="edit", current_state=result["before"],
                current_context_sha256=changed_context["artifact"]["contentSha256"], checked_at=NOW + timedelta(minutes=1),
            ))

    def test_each_different_edit_gets_a_different_plan_sha(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_result, _ = self.build(first, FakeApi(action_goal()), {"name": "Lead A"})
            second_result, _ = self.build(second, FakeApi(action_goal()), {"name": "Lead B"})
            self.assertNotEqual(first_result["plan"]["artifact"]["contentSha256"], second_result["plan"]["artifact"]["contentSha256"])

    def test_contract_and_cli_expose_update_plan_without_goal_level_apply(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertTrue(validate("goal-update-spec", write_spec(root, {"name": "New"}))["valid"])
        from scripts.yandex_metrika_cli.app import parser
        cli = parser()
        parsed = cli.parse_args([
            "changes", "goals", "update-plan", "--project-root", ".", "--profile", "business",
            "--counter", "123", "--goal", "42", "--input", "spec.json", "--context", "context.json", "--json",
        ])
        self.assertEqual("update-plan", parsed.goals_command)
        with self.assertRaises(AdvisorError):
            cli.parse_args(["changes", "goals", "apply"])


if __name__ == "__main__":
    unittest.main()
