import json
import tempfile
import unittest
from pathlib import Path

from scripts.yandex_metrika_cli.artifacts import ArtifactStore
from scripts.yandex_metrika_cli.errors import AdvisorError


class ArtifactTests(unittest.TestCase):
    def test_write_read_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as root:
            result = ArtifactStore(root).write("project-profile", {"profileId": "p", "counterId": 1, "business": {}, "evidence": {}})
            loaded = ArtifactStore.read(result["path"], "project-profile")
            self.assertEqual(result["artifact"]["contentSha256"], loaded["contentSha256"])
            path = Path(result["path"]); value = json.loads(path.read_text(encoding="utf-8")); value["counterId"] = 2
            path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaises(AdvisorError) as raised: ArtifactStore.read(path)
            self.assertEqual("ARTIFACT_HASH_MISMATCH", raised.exception.code)

    def test_history_is_bounded(self):
        with tempfile.TemporaryDirectory() as root:
            store = ArtifactStore(root); store.write("business-report", {"profileId": "p", "counterId": 1})
            self.assertEqual(1, len(store.history("business-report")))
