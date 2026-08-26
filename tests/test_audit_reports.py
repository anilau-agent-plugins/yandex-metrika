import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.yandex_metrika_cli.artifacts import ArtifactStore
from scripts.yandex_metrika_cli.audit import baseline, default_period
from scripts.yandex_metrika_cli.reports import compare_reports, create_report


class FakeApi:
    def settings(self, counter, profile=None): return {"counter": {"id": int(counter), "name": "Site", "code_options": {"ecommerce": True}}}
    def goals(self, counter, profile=None): return {"goals": [{"id": 10, "name": "Lead", "is_favorite": True}]}
    def report(self, counter, date1, date2, **kwargs):
        previous = date2 < "2026-07-01"
        return {"totals": [80 if previous else 100, 60 if previous else 70], "data": [], "sampled": False,
                "query": {"ids": [int(counter)], "date1": date1, "date2": date2}}


def context(root, model="lead-generation", profile="main", counter=1, goal_map=None):
    return ArtifactStore(root).write("project-profile", {"project": {"root": root}, "profileId": profile, "counterId": counter,
        "website": "https://example.com", "business": {"model": model, "outcomes": ["lead"], "confirmedByUser": True, "goalMap": goal_map},
        "evidence": {"localSite": {"findings": [{"file": "index.html"}]}, "publicSite": None}})["path"]


class AuditReportTests(unittest.TestCase):
    def test_default_period_excludes_current_day(self):
        period = default_period(date(2026, 8, 16))
        self.assertEqual("2026-08-15", period["current"]["date2"])
        self.assertEqual("2026-07-17", period["current"]["date1"])

    def test_baseline_writes_snapshot_and_journal(self):
        with tempfile.TemporaryDirectory() as root:
            context_path = Path(context(root))
            result = baseline(FakeApi(), Path(root), profile="main", counter=1, context_artifact=context_path, today=date(2026, 8, 16))
            self.assertTrue(Path(result["path"]).exists()); self.assertTrue(Path(result["journalPath"]).exists())
            self.assertEqual("complete", result["artifact"]["completeness"])
            self.assertEqual(context_path.name, result["artifact"]["projectEvidenceRef"])
            self.assertEqual(ArtifactStore.read(context_path, "project-profile")["contentSha256"], result["artifact"]["projectEvidenceSha256"])
            self.assertNotIn(str(Path(root).resolve()), json.dumps(result["artifact"]))

    def test_unconfirmed_context_does_not_use_goal_for_business_advice(self):
        with tempfile.TemporaryDirectory() as root:
            result = create_report(FakeApi(), root, profile="main", counter=1, context_artifact=context(root), date1="2026-07-01", date2="2026-07-30")
            names = [item["name"] for item in result["artifact"]["panels"]]
            self.assertNotIn("primary-goal-overall", names); self.assertIn("owner-confirmed-goal-map-missing", result["artifact"]["dataGaps"])

    def test_confirmed_primary_goal_adds_specialized_panels(self):
        with tempfile.TemporaryDirectory() as root:
            goal_map = {"primaryGoalId": 10, "funnelGoalIds": [], "supportingGoalIds": [], "confirmedByUser": True}
            context_path = Path(context(root, goal_map=goal_map))
            result = create_report(FakeApi(), Path(root), profile="main", counter=1, context_artifact=context_path, date1="2026-07-01", date2="2026-07-30")
            self.assertIn("primary-goal-sources", [item["name"] for item in result["artifact"]["panels"]])
            self.assertEqual(context_path.name, result["artifact"]["contextRef"])
            self.assertNotIn(str(Path(root).resolve()), json.dumps(result["artifact"]))

    def test_ecommerce_is_conditional(self):
        with tempfile.TemporaryDirectory() as root:
            result = create_report(FakeApi(), root, profile="main", counter=1, context_artifact=context(root, "ecommerce"), date1="2026-07-01", date2="2026-07-30")
            self.assertIn("ecommerce-funnel", [item["name"] for item in result["artifact"]["panels"]])

    def test_baseline_requires_same_context_sha(self):
        with tempfile.TemporaryDirectory() as root:
            first_context = context(root)
            baseline_result = baseline(FakeApi(), root, profile="main", counter=1, context_artifact=first_context, today=date(2026, 8, 16))
            other_context = context(root, goal_map={"primaryGoalId": 10, "funnelGoalIds": [], "supportingGoalIds": [], "confirmedByUser": True})
            with self.assertRaises(Exception):
                create_report(FakeApi(), root, profile="main", counter=1, context_artifact=other_context,
                              baseline_artifact=baseline_result["path"], date1="2026-07-01", date2="2026-07-30")

    def test_compare_rejects_other_counter(self):
        with tempfile.TemporaryDirectory() as root:
            first = ArtifactStore(root).write("business-report", {"profileId": "p", "counterId": 1, "businessModel": "custom", "periods": {"current": {}}, "panels": [], "summary": {}, "limitations": []})["path"]
            second = ArtifactStore(root).write("business-report", {"profileId": "p", "counterId": 2, "businessModel": "custom", "periods": {"current": {}}, "panels": [], "summary": {}, "limitations": []})["path"]
            with self.assertRaises(Exception): compare_reports(first, second)
