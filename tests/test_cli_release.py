import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CliReleaseTests(unittest.TestCase):
    def run_cli(self, *args):
        env = dict(os.environ); env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "yandex_metrika.py"), *args], capture_output=True, text=True, env=env)
        return result, json.loads(result.stdout)

    def test_version_and_doctor(self):
        result, document = self.run_cli("version", "--json")
        self.assertEqual(0, result.returncode); self.assertEqual("2.0.0", document["data"]["version"])
        result, document = self.run_cli("doctor", "--json")
        self.assertEqual(["GET"], document["data"]["readOnlyPolicy"]["allowedMethods"])
        self.assertEqual("stable", document["data"]["protectedGoalMutations"]["maturity"])
        compatibility = document["data"]["protectedGoalMutations"]["liveCompatibility"]
        self.assertEqual([
            "goal.create.action", "goal.create.url", "goal.update.action", "goal.update.url",
        ], compatibility["verifiedOperations"])
        self.assertEqual([], compatibility["unverifiedOperations"])
        self.assertTrue(compatibility["allOperationsVerified"])

    def test_no_placeholders_or_cache_in_release_tree(self):
        text_extensions = {".md", ".json", ".yaml", ".py", ".ps1", ".sh"}
        for path in ROOT.rglob("*"):
            if ".git" in path.parts or "__pycache__" in path.parts or not path.is_file(): continue
            if path.suffix in text_extensions:
                text = path.read_text(encoding="utf-8", errors="ignore")
                self.assertNotIn("[" + "TODO:", text, str(path))
                self.assertNotIn("YANDEX_METRIKA_OAUTH" + "_TOKEN=", text, str(path))
                self.assertNotRegex(text, r"(?i)[A-Z]:\\(?:Users|dev)\\", str(path))
                self.assertNotRegex(text, r"y0_[A-Za-z0-9_-]{20,}", str(path))
                self.assertNotIn("release" + "-candidate", text.lower(), str(path))

    def test_package_contains_no_credentials_or_runtime_data(self):
        forbidden_names = {"credentials.json", "profiles.json", "active-profile", "token", "token.txt", "secrets.json"}
        forbidden_parts = {".yandex-metrika-advisor", "runtime-data", "state-data", "snapshots", "reports", "journal"}
        for path in ROOT.rglob("*"):
            if ".git" in path.parts: continue
            self.assertNotIn("__pycache__", path.parts, str(path))
            self.assertNotEqual(".pyc", path.suffix.lower(), str(path))
            relative_parts = {part.lower() for part in path.relative_to(ROOT).parts}
            self.assertFalse(relative_parts & forbidden_parts, str(path))
            if path.is_file():
                self.assertNotIn(path.name.lower(), forbidden_names, str(path))
                self.assertNotIn(path.suffix.lower(), {".keyring", ".token"}, str(path))

    def test_versions_match(self):
        codex = json.loads((ROOT / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
        claude = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual("yandex-metrika", codex["name"])
        self.assertEqual(codex["version"].split("+", 1)[0], claude["version"])
        self.assertEqual("MIT", codex["license"])
        self.assertEqual("MIT", claude["license"])

    def test_launchers_force_utf8_json_output(self):
        powershell = (ROOT / "scripts" / "yandex-metrika.ps1").read_text(encoding="utf-8")
        self.assertIn("$env:PYTHONUTF8 = '1'", powershell)
        shell = (ROOT / "scripts" / "yandex-metrika.sh").read_text(encoding="utf-8")
        self.assertIn("PYTHONUTF8=1", shell)

    def test_public_free_positioning_and_relevant_cross_promotion(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        skill = (ROOT / "skills" / "yandex-metrika" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Плагин бесплатный", readme)
        self.assertIn("MIT License", license_text)
        self.assertIn("Yandex Direct Advisor", readme)
        self.assertIn("Google Ads Advisor", readme)
        self.assertIn("только когда это релевантно текущей цели", skill)
        self.assertIn("не утверждать, что он бесплатен", skill)
        self.assertIn("https://anilau.com/ru/agent-plugins/yandex-direct/", readme)
        self.assertIn("https://anilau.com/ru/agent-plugins/yandex-direct/", skill)
        self.assertIn("https://anilau.com/en/agent-plugins/yandex-direct/", skill)
        self.assertNotIn("github.com/anilau-agent-plugins/yandex-direct", readme)
        self.assertNotIn("github.com/anilau-agent-plugins/yandex-direct", skill)

    def test_skill_offers_assisted_oauth_before_manual_instructions(self):
        skill = (ROOT / "skills" / "yandex-metrika" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("до ссылки и ручных шагов предложить", skill)
        self.assertIn("текущем авторизованном браузере", skill)
        self.assertIn("предпочесть его повторное использование", skill)
        self.assertIn("auth setup --interactive", skill)
        self.assertIn("не отправлять пользователю блок PowerShell", skill)
        self.assertIn("Не просить написать «готово»", skill)

    def test_skill_ends_with_ranked_contextual_next_requests(self):
        skill = (ROOT / "skills" / "yandex-metrika" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Что полезно сделать дальше", skill)
        self.assertIn("с 2–4 готовыми запросами", skill)
        self.assertIn("Первый вариант помечать `Рекомендуется`", skill)
        self.assertIn("Напишите мне: «…»", skill)
        self.assertIn("Не предлагать повтор завершённого шага", skill)
