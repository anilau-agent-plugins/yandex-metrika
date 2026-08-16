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


def context(root, model="lead-generation", profile="main", counter=1):
    return ArtifactStore(root).write("project-profile", {"project": {"root": root}, "profileId": profile, "counterId": counter,
        "website": "https://example.com", "business": {"model": model, "outcomes": ["lead"], "confirmedByUser": True},
        "evidence": {"localSite": {"findings": [{"file": "index.html"}]}, "publicSite": None}})["path"]


class AuditReportTests(unittest.TestCase):
    def test_default_period_excludes_current_day(self):
        period = default_period(date(2026, 8, 16))
        self.assertEqual("2026-08-15", period["current"]["date2"])
        self.assertEqual("2026-07-17", period["current"]["date1"])

    def test_baseline_writes_snapshot_and_journal(self):
        with tempfile.TemporaryDirectory() as root:
            result = baseline(FakeApi(), root, profile="main", counter=1, context_artifact=context(root), today=date(2026, 8, 16))
            self.assertTrue(Path(result["path"]).exists()); self.assertTrue(Path(result["journalPath"]).exists())
            self.assertEqual("complete", result["artifact"]["completeness"])

    def test_adaptive_report_adds_goal_panel(self):
        with tempfile.TemporaryDirectory() as root:
            result = create_report(FakeApi(), root, profile="main", counter=1, context_artifact=context(root), date1="2026-07-01", date2="2026-07-30")
            names = [item["name"] for item in result["artifact"]["panels"]]
            self.assertIn("business-goals", names); self.assertNotIn("ecommerce-funnel", names)

    def test_ecommerce_is_conditional(self):
        with tempfile.TemporaryDirectory() as root:
            result = create_report(FakeApi(), root, profile="main", counter=1, context_artifact=context(root, "ecommerce"), date1="2026-07-01", date2="2026-07-30")
            self.assertIn("ecommerce-funnel", [item["name"] for item in result["artifact"]["panels"]])

    def test_compare_rejects_other_counter(self):
        with tempfile.TemporaryDirectory() as root:
            first = ArtifactStore(root).write("business-report", {"profileId": "p", "counterId": 1, "businessModel": "custom", "periods": {"current": {}}, "panels": [], "summary": {}, "limitations": []})["path"]
            second = ArtifactStore(root).write("business-report", {"profileId": "p", "counterId": 2, "businessModel": "custom", "periods": {"current": {}}, "panels": [], "summary": {}, "limitations": []})["path"]
            with self.assertRaises(Exception): compare_reports(first, second)
