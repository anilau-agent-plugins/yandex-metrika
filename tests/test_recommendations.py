import unittest

from scripts.yandex_metrika_cli.context import suggest_goal_roles, validate_goal_map
from scripts.yandex_metrika_cli.recommendations import build_recommendations, normalize_panel


def response(metrics, totals, rows=None, *, sampled=False):
    return {"query": {"metrics": metrics, "dimensions": ["source"], "attribution": "lastsign", "currency": "RUB"},
            "totals": totals, "data": rows or [], "sampled": sampled, "sample_share": .5 if sampled else 1,
            "sample_size": 500, "sample_space": 1000, "data_lag": 0, "contains_sensitive_data": False,
            "total_rows": len(rows or [])}


class RecommendationTests(unittest.TestCase):
    def test_goal_suggestions_are_deterministic_and_unconfirmed(self):
        goals = {"goals": [{"id": 2, "name": "Отправка заявки", "is_favorite": True}, {"id": 1, "name": "Просмотр контактов"}]}
        first = suggest_goal_roles(goals); second = suggest_goal_roles(goals)
        self.assertEqual(first, second); self.assertTrue(first["requiresUserConfirmation"])
        self.assertEqual("primary", first["suggestions"][0]["suggestedRole"])
        self.assertTrue(all(not item["confirmedByUser"] for item in first["suggestions"]))

    def test_goal_map_rejects_overlapping_roles(self):
        with self.assertRaises(Exception):
            validate_goal_map({"primaryGoalId": 10, "funnelGoalIds": [10], "confirmedByUser": True})

    def test_large_primary_conversion_drop_is_ranked(self):
        metrics = ["ym:s:visits", "ym:s:goal10reaches", "ym:s:goal10conversionRate"]
        current = response(metrics, [1000, 30, 3.0]); previous = response(metrics, [1000, 60, 6.0])
        panel = normalize_panel("primary-goal-overall", current, previous, metrics)
        context = {"business": {"goalMap": {"primaryGoalId": 10, "confirmedByUser": True}}}
        result = build_recommendations([panel], context)
        self.assertEqual("PRIMARY_CONVERSION_CHANGE", result["recommendations"][0]["code"])
        self.assertLessEqual(len(result["recommendations"]), 3)

    def test_small_sample_and_sampling_move_signal_to_observations(self):
        metrics = ["ym:s:visits"]
        rows_now = [{"dimensions": [{"name": "Search"}], "metrics": [80]}]
        rows_old = [{"dimensions": [{"name": "Search"}], "metrics": [20]}]
        panel = normalize_panel("acquisition", response(metrics, [80], rows_now, sampled=True), response(metrics, [20], rows_old, sampled=True), metrics, ["source"])
        context = {"business": {"goalMap": None}}
        result = build_recommendations([panel], context)
        self.assertEqual([], result["recommendations"]); self.assertTrue(result["observations"])

    def test_same_input_has_same_order(self):
        metrics = ["ym:s:visits"]
        current = response(metrics, [150]); previous = response(metrics, [50])
        panel = normalize_panel("executive", current, previous, metrics)
        context = {"business": {"goalMap": None}}
        a = build_recommendations([panel], context); b = build_recommendations([panel], context)
        self.assertEqual([item["id"] for item in a["signals"]], [item["id"] for item in b["signals"]])
        self.assertNotIn("guarantee", str(a).lower())

    def test_ecommerce_purchase_change_does_not_claim_profit(self):
        metrics = ["ym:s:ecommercePurchases", "ym:s:ecommerceRevenue"]
        panel = normalize_panel("ecommerce-purchase", response(metrics, [20, 50000]), response(metrics, [40, 80000]), metrics)
        context = {"business": {"model": "ecommerce", "goalMap": None}}
        result = build_recommendations([panel], context)
        card = next(item for item in result["recommendations"] if item["code"] == "ECOM_OUTCOME_CHANGE")
        self.assertIn("not establish", card["businessMeaning"]); self.assertIn("profit", " ".join(card["guardrails"]))

    def test_saas_confirmed_stage_drop_is_recommended(self):
        metrics = ["ym:s:visits", "ym:s:goal1reaches", "ym:s:goal1conversionRate", "ym:s:goal2reaches", "ym:s:goal2conversionRate"]
        panel = normalize_panel("saas-confirmed-funnel", response(metrics, [1000, 200, 20, 40, 4]), response(metrics, [1000, 200, 20, 100, 10]), metrics)
        panel["goalOrder"] = [1, 2]
        context = {"business": {"model": "saas", "goalMap": {"primaryGoalId": 2, "funnelGoalIds": [1], "confirmedByUser": True}}}
        result = build_recommendations([panel], context)
        self.assertEqual("SAAS_FUNNEL_CHANGE", result["recommendations"][0]["code"])
