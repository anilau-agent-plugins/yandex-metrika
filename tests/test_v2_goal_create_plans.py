import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.contracts import validate
from scripts.yandex_metrika_cli.goal_changes import analyze_duplicates, create_goal_plan
from scripts.yandex_metrika_cli.mutation_plans import read_mutation_artifact


NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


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
    def __init__(self, goals=None, permission="edit"):
        self.existing_goals = list(goals or [])
        self.permission = permission
        self.calls = []

    def counters(self, profile=None):
        self.calls.append(("GET counters", profile))
        return {"counters": [{"id": 123, "name": "Business", "permission": self.permission}]}

    def goals(self, counter, profile=None):
        self.calls.append(("GET goals", counter, profile))
        return {"goals": self.existing_goals}


def write_spec(root, value):
    path = Path(root) / "goal-spec.json"
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


def action_spec(**overrides):
    value = {
        "schemaVersion": 1,
        "artifactType": "goal-create-spec",
        "businessOutcome": "Полученная заявка от потенциального клиента",
        "goalType": "action",
        "name": "Отправка формы заявки",
        "eventName": "lead_form_sent",
    }
    value.update(overrides)
    return value


def url_spec(**overrides):
    value = {
        "schemaVersion": 1,
        "artifactType": "goal-create-spec",
        "businessOutcome": "Успешно завершённая отправка заявки",
        "goalType": "url",
        "name": "Страница благодарности",
        "pageCondition": {"operator": "contain", "value": "/thank-you"},
    }
    value.update(overrides)
    return value


class GoalCreatePlanTests(unittest.TestCase):
    def test_action_business_request_becomes_protected_plan(self):
        with tempfile.TemporaryDirectory() as root:
            api = FakeApi()
            spec_path = write_spec(root, action_spec())
            self.assertTrue(validate("goal-create-spec", spec_path)["valid"])
            result = create_goal_plan(api, FakeAuth(), root, profile_id="business", counter=123, spec_path=spec_path, created_at=NOW)
            plan = result["plan"]["artifact"]
            self.assertEqual([("GET counters", "business"), ("GET goals", 123, "business")], api.calls)
            self.assertEqual("goal.create.action", plan["operation"])
            self.assertEqual("lead_form_sent", plan["after"]["conditions"][0]["url"])
            self.assertEqual("javascript-event", plan["siteRequirement"]["kind"])
            self.assertIn("reachGoal", plan["siteRequirement"]["instruction"])
            self.assertFalse(plan["siteRequirement"]["productionCodeChanged"])
            self.assertTrue(result["applyAvailable"])
            self.assertFalse(result["networkMutationPerformed"])
            self.assertIn("has not changed", result["userExplanation"]["warning"])

    def test_url_business_request_becomes_protected_plan(self):
        with tempfile.TemporaryDirectory() as root:
            result = create_goal_plan(FakeApi(), FakeAuth(), root, profile_id="business", counter="123", spec_path=write_spec(root, url_spec()), created_at=NOW)
            plan = read_mutation_artifact(result["plan"]["path"], "mutation-plan")
            self.assertEqual("goal.create.url", plan["operation"])
            self.assertEqual({"type": "contain", "url": "/thank-you"}, plan["after"]["conditions"][0])
            self.assertEqual("page-view", plan["siteRequirement"]["kind"])
            self.assertIn("goal-collection", plan["resource"]["type"])

    def test_successful_live_write_readiness_removes_unproven_scope_warning(self):
        with tempfile.TemporaryDirectory() as root:
            result = create_goal_plan(
                FakeApi(), FakeAuth("verified-by-successful-goal-mutation-readback"), root,
                profile_id="business", counter=123, spec_path=write_spec(root, action_spec()), created_at=NOW,
            )
            warning_codes = [item["code"] for item in result["plan"]["artifact"]["warnings"]]
            self.assertNotIn("WRITE_SCOPE_DECLARED_NOT_PROVEN", warning_codes)

    def test_exact_semantic_duplicate_is_blocked_before_artifacts(self):
        existing = [{"id": 7, "name": "Old lead", "type": "action", "conditions": [{"type": "exact", "url": "lead_form_sent"}]}]
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(AdvisorError) as raised:
                create_goal_plan(FakeApi(existing), FakeAuth(), root, profile_id="business", counter=123, spec_path=write_spec(root, action_spec()), created_at=NOW)
            self.assertEqual("GOAL_SEMANTIC_DUPLICATE", raised.exception.code)
            self.assertEqual(7, raised.exception.details["matches"][0]["goalId"])
            self.assertFalse((Path(root) / ".yandex-metrika-advisor").exists())

    def test_similar_goal_is_reported_but_requires_review(self):
        existing = [{"id": 8, "name": "Отправка формы", "type": "action", "conditions": [{"type": "exact", "url": "lead_form_submit"}]}]
        with tempfile.TemporaryDirectory() as root:
            result = create_goal_plan(FakeApi(existing), FakeAuth(), root, profile_id="business", counter=123, spec_path=write_spec(root, action_spec()), created_at=NOW)
            self.assertEqual(8, result["duplicateAnalysis"]["similar"][0]["goalId"])
            codes = [warning["code"] for warning in result["plan"]["artifact"]["warnings"]]
            self.assertIn("SIMILAR_GOALS_REQUIRE_REVIEW", codes)

    def test_duplicate_analysis_is_deterministic(self):
        candidate = {"name": "Lead form sent", "type": "action", "conditions": [{"type": "exact", "url": "lead_form_sent"}]}
        goals = [
            {"id": 2, "name": "Lead form submit", "type": "action", "conditions": [{"type": "exact", "url": "lead_form_submit"}]},
            {"id": 1, "name": "Lead complete", "type": "action", "conditions": [{"type": "exact", "url": "lead_complete"}]},
        ]
        self.assertEqual(analyze_duplicates(goals, candidate), analyze_duplicates(list(reversed(goals)), candidate))

    def test_provider_goal_order_does_not_change_plan_sha(self):
        goals = [
            {"id": 9, "name": "Download", "type": "file", "conditions": [{"type": "file", "url": "guide.pdf"}]},
            {"id": 3, "name": "Other event", "type": "action", "conditions": [{"type": "exact", "url": "other_event"}]},
        ]
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            plan1 = create_goal_plan(FakeApi(goals), FakeAuth(), first, profile_id="business", counter=123, spec_path=write_spec(first, action_spec()), created_at=NOW)["plan"]["artifact"]
            plan2 = create_goal_plan(FakeApi(list(reversed(goals))), FakeAuth(), second, profile_id="business", counter=123, spec_path=write_spec(second, action_spec()), created_at=NOW)["plan"]["artifact"]
            self.assertEqual(plan1["contentSha256"], plan2["contentSha256"])

    def test_personal_data_and_secret_like_values_are_blocked(self):
        cases = [
            (action_spec(name="Lead user@example.com"), "GOAL_NAME_SENSITIVE"),
            (action_spec(name="Lead token=secret"), "GOAL_NAME_SENSITIVE"),
            (action_spec(businessOutcome="Заявка user@example.com"), "BUSINESS_OUTCOME_INVALID"),
            (action_spec(eventName="lead_user_12345"), "GOAL_EVENT_SENSITIVE"),
            (url_spec(pageCondition={"operator": "exact", "value": "/done?token=secret"}), "GOAL_URL_SENSITIVE"),
        ]
        for spec, error in cases:
            with self.subTest(error=error), tempfile.TemporaryDirectory() as root, self.assertRaises(AdvisorError) as raised:
                create_goal_plan(FakeApi(), FakeAuth(), root, profile_id="business", counter=123, spec_path=write_spec(root, spec), created_at=NOW)
            self.assertEqual(error, raised.exception.code)

    def test_goal_type_specific_fields_fail_closed(self):
        cases = [
            action_spec(pageCondition={"operator": "exact", "value": "/done"}),
            url_spec(eventName="lead_sent"),
            action_spec(raw={"method": "POST"}),
        ]
        for spec in cases:
            with self.subTest(spec=spec), tempfile.TemporaryDirectory() as root, self.assertRaises(AdvisorError):
                create_goal_plan(FakeApi(), FakeAuth(), root, profile_id="business", counter=123, spec_path=write_spec(root, spec), created_at=NOW)

    def test_read_only_counter_cannot_prepare_future_write_plan(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaises(AdvisorError) as raised:
            create_goal_plan(FakeApi(permission="view"), FakeAuth(), root, profile_id="business", counter=123, spec_path=write_spec(root, action_spec()), created_at=NOW)
        self.assertEqual("COUNTER_PERMISSION_INSUFFICIENT", raised.exception.code)


if __name__ == "__main__":
    unittest.main()
