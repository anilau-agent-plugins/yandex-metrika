import tempfile
import unittest
from datetime import date

from scripts.yandex_metrika_cli.artifacts import ArtifactStore
from scripts.yandex_metrika_cli.audit import baseline
from scripts.yandex_metrika_cli.recommendations import build_recommendations, normalize_panel


def goal(goal_id=10, *, goal_type="action", condition_type="exact", value="lead_sent", status="Active"):
    return {"id": goal_id, "name": "Confirmed lead", "type": goal_type, "status": status,
            "conditions": [{"type": condition_type, "url": value}]}


class FakeApi:
    def __init__(self, goals=None, settings=None):
        self.goal_state = list(goals or [])
        self.setting_state = settings or {"id": 1, "site": "example.com", "time_zone_name": "Europe/Moscow", "filter_robots": 1, "autogoals_enabled": False}

    def settings(self, counter, profile=None): return {"counter": dict(self.setting_state)}
    def goals(self, counter, profile=None): return {"goals": list(self.goal_state)}
    def report(self, counter, date1, date2, **kwargs):
        return {"totals": [500], "data": [], "sampled": False, "query": {"ids": [int(counter)], "date1": date1, "date2": date2}}


def context(root, *, primary=10, events=None, configured_events=None, website="https://example.com", timezone="Europe/Moscow"):
    goal_map = {"primaryGoalId": primary, "funnelGoalIds": [], "supportingGoalIds": [], "confirmedByUser": True} if primary else None
    return ArtifactStore(root).write("project-profile", {
        "profileId": "main", "counterId": 1, "website": website,
        "business": {"model": "lead-generation", "outcomes": ["Qualified lead"], "timezone": timezone, "currency": "RUB", "confirmedByUser": True, "goalMap": goal_map},
        "evidence": {"localSite": {"findings": [{"file": "index.html", "tagSignal": True}], "literalReachGoalEvents": list(events or []), "configuredGoalEvents": list(configured_events or [])}, "publicSite": None},
    })["path"]


class OutcomeGuidanceTests(unittest.TestCase):
    def test_correct_configuration_does_not_recommend_cosmetic_change(self):
        with tempfile.TemporaryDirectory() as root:
            result = baseline(FakeApi([goal()]), root, profile="main", counter=1, context_artifact=context(root, events=["lead_sent"]), today=date(2026, 8, 19))["artifact"]
            self.assertEqual([], result["configurationAssessment"]["issues"])
            self.assertEqual([], result["actionGuidance"]["recommendations"])
            self.assertIn("adaptive report", result["actionGuidance"]["nextBestAction"])

    def test_no_goals_becomes_applicable_guidance_but_not_an_apply(self):
        with tempfile.TemporaryDirectory() as root:
            result = baseline(FakeApi([]), root, profile="main", counter=1, context_artifact=context(root, primary=None), today=date(2026, 8, 19))["artifact"]
            card = result["actionGuidance"]["recommendations"][0]
            self.assertEqual("NO_GOALS", card["code"])
            self.assertEqual("applicable", card["capabilityStatus"])
            self.assertEqual("goal.create.action-or-url", card["recommendedOperation"])
            self.assertIn("Confirm", card["requiredBusinessDecision"])
            self.assertEqual(["name", "type", "conditions"], card["affectedResource"]["fields"])

    def test_broad_primary_url_goal_is_actionable_only_after_exact_business_choice(self):
        with tempfile.TemporaryDirectory() as root:
            result = baseline(FakeApi([goal(goal_type="url", condition_type="contain", value="/")]), root, profile="main", counter=1, context_artifact=context(root), today=date(2026, 8, 19))["artifact"]
            card = next(item for item in result["actionGuidance"]["recommendations"] if item["code"] == "PRIMARY_GOAL_URL_TOO_BROAD")
            self.assertEqual("applicable", card["capabilityStatus"])
            self.assertEqual("goal.update.url", card["recommendedOperation"])
            self.assertEqual(10, card["affectedResource"]["id"])
            self.assertEqual(["conditions"], card["affectedResource"]["fields"])
            self.assertIn("narrow success-page", card["requiredBusinessDecision"])

    def test_counter_setting_mismatches_are_recommendation_only_until_2_1(self):
        settings = {"id": 1, "site": "wrong.example", "time_zone_name": "Asia/Tokyo", "filter_robots": 0, "autogoals_enabled": True}
        with tempfile.TemporaryDirectory() as root:
            result = baseline(FakeApi([goal()], settings), root, profile="main", counter=1, context_artifact=context(root, events=["lead_sent"]), today=date(2026, 8, 19))["artifact"]
            cards = {item["code"]: item for item in result["actionGuidance"]["recommendations"]}
            self.assertEqual("recommendation_only", cards["COUNTER_SITE_MISMATCH"]["capabilityStatus"])
            self.assertIsNone(cards["COUNTER_SITE_MISMATCH"]["recommendedOperation"])
            self.assertEqual(["site2.site"], cards["COUNTER_SITE_MISMATCH"]["affectedResource"]["fields"])
            self.assertIn("2.1.0", cards["COUNTER_TIMEZONE_MISMATCH"]["nextBestAction"])

    def test_missing_confirmed_primary_goal_blocks_mutation_guidance(self):
        with tempfile.TemporaryDirectory() as root:
            result = baseline(FakeApi([goal(11)]), root, profile="main", counter=1, context_artifact=context(root, primary=10), today=date(2026, 8, 19))["artifact"]
            card = next(item for item in result["actionGuidance"]["recommendations"] if item["code"] == "PRIMARY_GOAL_MISSING")
            self.assertEqual("blocked", card["capabilityStatus"])
            self.assertIsNone(card["recommendedOperation"])

    def test_server_side_target_is_not_misreported_as_missing_client_event(self):
        with tempfile.TemporaryDirectory() as root:
            result = baseline(FakeApi([goal()]), root, profile="main", counter=1, context_artifact=context(root, configured_events=["lead_sent"]), today=date(2026, 8, 19))["artifact"]
            card = result["actionGuidance"]["recommendations"][0]
            self.assertEqual("PRIMARY_GOAL_SERVER_SIDE_DELIVERY_NOT_CONFIRMED", card["code"])
            self.assertIn("production conversion outbox", card["requiredBusinessDecision"])

    def test_report_recommendations_carry_full_outcome_loop_without_auto_mutation(self):
        metrics = ["ym:s:visits", "ym:s:goal10reaches", "ym:s:goal10conversionRate"]
        def response(totals):
            return {"query": {"metrics": metrics, "attribution": "lastsign", "currency": "RUB"}, "totals": totals, "data": [], "sampled": False, "sample_share": 1, "data_lag": 0, "contains_sensitive_data": False, "total_rows": 0}
        panel = normalize_panel("primary-goal-overall", response([1000, 30, 3]), response([1000, 60, 6]), metrics)
        context_value = {"business": {"outcomes": ["Qualified lead"], "goalMap": {"primaryGoalId": 10, "confirmedByUser": True}}}
        first = build_recommendations([panel], context_value); second = build_recommendations([panel], context_value)
        card = first["recommendations"][0]
        self.assertEqual("recommendation_only", card["capabilityStatus"])
        self.assertIsNone(card["recommendedOperation"])
        self.assertEqual("Qualified lead", card["businessTask"])
        self.assertTrue(card["completedPeriodValidation"]["minimumCompletedDays"] >= 7)
        self.assertEqual(card, second["recommendations"][0])
        self.assertNotIn("guarantee", str(card).lower())


if __name__ == "__main__": unittest.main()
