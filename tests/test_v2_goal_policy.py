import json
import unittest
from pathlib import Path

from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.goal_policy import capability_registry, validate_goal_candidate


FIXTURES = Path(__file__).parent / "fixtures" / "v2_goal_policy"


class V2GoalPolicyTests(unittest.TestCase):
    def test_registry_is_fail_closed_and_contains_only_four_narrow_operations(self):
        registry = capability_registry()
        self.assertFalse(registry["networkEnabled"])
        self.assertEqual(
            {
                "goal.create.action",
                "goal.create.url",
                "goal.update.action",
                "goal.update.url",
            },
            set(registry["operations"]),
        )
        self.assertIn("goal.delete", registry["globallyExcluded"])

    def test_every_allowed_operation_has_official_source_and_fixed_endpoint(self):
        registry = capability_registry()
        self.assertTrue(registry["officialSources"]["create"].startswith("https://yandex.com/dev/metrika/"))
        self.assertTrue(registry["officialSources"]["update"].startswith("https://yandex.com/dev/metrika/"))
        for operation, rule in registry["operations"].items():
            self.assertIn(rule["method"], {"POST", "PUT"})
            self.assertTrue(rule["endpointTemplate"].startswith("/management/v1/counter/"))
            self.assertNotIn("http", rule["endpointTemplate"])
            self.assertIn(rule["goalType"], {"action", "url"})

    def test_valid_fixtures_are_deterministically_accepted_without_network(self):
        fixtures = json.loads((FIXTURES / "valid.json").read_text(encoding="utf-8"))
        for fixture in fixtures:
            with self.subTest(operation=fixture["operation"]):
                result = validate_goal_candidate(fixture["operation"], fixture["payload"])
                self.assertTrue(result["valid"])
                self.assertFalse(result["networkEnabled"])
                self.assertEqual(fixture["payload"], result["normalizedCandidate"])

    def test_invalid_fixtures_fail_closed_with_stable_errors(self):
        fixtures = json.loads((FIXTURES / "invalid.json").read_text(encoding="utf-8"))
        for fixture in fixtures:
            with self.subTest(case=fixture["case"]), self.assertRaises(AdvisorError) as raised:
                validate_goal_candidate(fixture["operation"], fixture["payload"])
            self.assertEqual(fixture["error"], raised.exception.code)

    def test_unknown_root_and_condition_fields_are_blocked(self):
        base = {"name": "Lead", "type": "action", "conditions": [{"type": "exact", "url": "lead_sent"}]}
        for field in ("flag", "goal_source", "status", "steps", "method", "endpoint"):
            candidate = {**base, field: "x"}
            with self.subTest(field=field), self.assertRaises(AdvisorError) as raised:
                validate_goal_candidate("goal.create.action", candidate)
            self.assertEqual("V2_FIELD_NOT_ALLOWED", raised.exception.code)
        candidate = {**base, "conditions": [{"type": "exact", "url": "lead_sent", "raw": {}}]}
        with self.assertRaises(AdvisorError) as raised:
            validate_goal_candidate("goal.create.action", candidate)
        self.assertEqual("V2_FIELD_NOT_ALLOWED", raised.exception.code)

    def test_create_cannot_smuggle_id_and_update_requires_positive_id(self):
        create = {"id": 10, "name": "Lead", "type": "action", "conditions": [{"type": "exact", "url": "lead"}]}
        with self.assertRaises(AdvisorError) as raised:
            validate_goal_candidate("goal.create.action", create)
        self.assertEqual("V2_FIELD_NOT_ALLOWED", raised.exception.code)
        update = {"id": 0, "name": "Lead", "type": "action", "status": "Active", "conditions": [{"type": "exact", "url": "lead"}]}
        with self.assertRaises(AdvisorError) as raised:
            validate_goal_candidate("goal.update.action", update)
        self.assertEqual("GOAL_ID_INVALID", raised.exception.code)


if __name__ == "__main__":
    unittest.main()
