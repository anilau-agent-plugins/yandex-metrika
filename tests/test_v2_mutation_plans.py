import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.yandex_metrika_cli.contracts import validate
from scripts.yandex_metrika_cli.app import parser
from scripts.yandex_metrika_cli.errors import AdvisorError
from scripts.yandex_metrika_cli.mutation_plans import (
    confirmation_phrase,
    create_live_snapshot,
    create_mutation_plan,
    mutation_history,
    mutation_lock,
    read_mutation_artifact,
    verify_plan_confirmation,
)


NOW = datetime(2026, 8, 16, 8, 0, tzinfo=timezone.utc)
BEFORE = {
    "id": 42,
    "name": "Заявка",
    "type": "action",
    "status": "Active",
    "conditions": [{"type": "exact", "url": "lead_sent"}],
}
AFTER = {
    "id": 42,
    "name": "Квалифицированная заявка",
    "type": "action",
    "status": "Active",
    "conditions": [{"type": "exact", "url": "qualified_lead"}],
}
BINDING = {
    "profile_id": "business",
    "provider_login": "owner@example.test",
    "client_id": "client-app-1234",
    "counter_id": 123,
    "counter_permission": "edit",
}


def build(root, *, created_at=NOW):
    snapshot = create_live_snapshot(
        root,
        **BINDING,
        resource_type="goal",
        resource_id=42,
        normalized_state=BEFORE,
        evidence_at=created_at,
    )
    plan = create_mutation_plan(
        root,
        operation="goal.update.action",
        snapshot_path=snapshot["path"],
        after=AFTER,
        created_at=created_at,
        **BINDING,
    )
    return snapshot, plan


class MutationPlanTests(unittest.TestCase):
    def test_public_cli_exposes_protected_apply_without_raw_or_delete(self):
        parsed = parser().parse_args(["changes", "history", "--project-root", "C:\\project", "--json"])
        self.assertEqual("changes", parsed.group)
        self.assertEqual("history", parsed.command)
        applied = parser().parse_args(["changes", "apply", "--project-root", "C:\\project", "--plan", "plan.json", "--confirm", "Применить sha"])
        self.assertEqual("apply", applied.command)
        for command in (["changes", "delete"], ["changes", "bulk"], ["changes", "raw-request"]):
            with self.subTest(command=command), self.assertRaises(AdvisorError):
                parser().parse_args(command)

    def test_identical_inputs_have_identical_snapshot_and_plan_sha(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            snapshot1, plan1 = build(first)
            snapshot2, plan2 = build(second)
            self.assertEqual(snapshot1["artifact"]["contentSha256"], snapshot2["artifact"]["contentSha256"])
            self.assertEqual(plan1["artifact"]["contentSha256"], plan2["artifact"]["contentSha256"])
            self.assertEqual(plan1["artifact"]["planId"], plan2["artifact"]["planId"])
            self.assertEqual((NOW + timedelta(minutes=30)).isoformat().replace("+00:00", "Z"), plan1["artifact"]["expiresAt"])

    def test_plan_contains_fingerprints_not_identity_or_client_values(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan = build(root)
            serialized = json.dumps(plan["artifact"], ensure_ascii=False)
            self.assertNotIn(BINDING["provider_login"], serialized)
            self.assertNotIn(BINDING["client_id"], serialized)
            self.assertNotIn("token", serialized.lower())
            self.assertNotIn(str(Path(root).resolve()), serialized)

    def test_request_preview_uses_exact_provider_integer_favorite(self):
        with tempfile.TemporaryDirectory() as root:
            snapshot = create_live_snapshot(
                root, **BINDING, resource_type="goal", resource_id=42,
                normalized_state={**BEFORE, "is_favorite": False}, evidence_at=NOW,
            )
            plan = create_mutation_plan(
                root, operation="goal.update.action", snapshot_path=snapshot["path"],
                after={**AFTER, "is_favorite": True}, created_at=NOW, **BINDING,
            )
            self.assertIs(plan["artifact"]["after"]["is_favorite"], True)
            self.assertEqual(1, plan["artifact"]["requestPreview"]["goal"]["is_favorite"])

    def test_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan = build(root)
            path = Path(plan["path"])
            value = json.loads(path.read_text(encoding="utf-8"))
            value["after"]["name"] = "Подмена"
            path.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaises(AdvisorError) as raised:
                read_mutation_artifact(path, "mutation-plan")
            self.assertEqual("ARTIFACT_HASH_MISMATCH", raised.exception.code)

    def test_exact_full_sha_confirmation_is_required(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan = build(root)
            for confirmation in (plan["artifact"]["contentSha256"], "Применить " + plan["artifact"]["contentSha256"][:12], "применить " + plan["artifact"]["contentSha256"]):
                with self.subTest(confirmation=confirmation), self.assertRaises(AdvisorError) as raised:
                    verify_plan_confirmation(plan["path"], confirmation=confirmation, current_state=BEFORE, checked_at=NOW + timedelta(minutes=1), **BINDING)
                self.assertEqual("CONFIRMATION_SHA_MISMATCH", raised.exception.code)
            result = verify_plan_confirmation(
                plan["path"],
                confirmation=confirmation_phrase(plan["artifact"]),
                current_state=BEFORE,
                checked_at=NOW + timedelta(minutes=1),
                **BINDING,
            )
            self.assertEqual("CONFIRMED_LOCAL_ONLY", result["status"])
            self.assertFalse(result["networkRequestPerformed"])
            self.assertFalse(result["applyAvailable"])

    def test_expired_plan_is_blocked(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan = build(root)
            with self.assertRaises(AdvisorError) as raised:
                verify_plan_confirmation(
                    plan["path"], confirmation=confirmation_phrase(plan["artifact"]), current_state=BEFORE,
                    checked_at=NOW + timedelta(minutes=30), **BINDING,
                )
            self.assertEqual("PLAN_EXPIRED", raised.exception.code)

    def test_other_profile_login_client_counter_or_permission_is_blocked(self):
        changes = {
            "profile_id": "other",
            "provider_login": "other@example.test",
            "client_id": "other-client",
            "counter_id": 999,
            "counter_permission": "view",
        }
        with tempfile.TemporaryDirectory() as root:
            _, plan = build(root)
            for key, value in changes.items():
                binding = dict(BINDING); binding[key] = value
                with self.subTest(key=key), self.assertRaises(AdvisorError) as raised:
                    verify_plan_confirmation(
                        plan["path"], confirmation=confirmation_phrase(plan["artifact"]), current_state=BEFORE,
                        checked_at=NOW + timedelta(minutes=1), **binding,
                    )
                self.assertEqual("PLAN_BINDING_MISMATCH", raised.exception.code)

    def test_changed_source_state_is_blocked(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan = build(root)
            changed = {**BEFORE, "name": "Changed remotely"}
            with self.assertRaises(AdvisorError) as raised:
                verify_plan_confirmation(
                    plan["path"], confirmation=confirmation_phrase(plan["artifact"]), current_state=changed,
                    checked_at=NOW + timedelta(minutes=1), **BINDING,
                )
            self.assertEqual("SOURCE_STATE_CHANGED", raised.exception.code)

    def test_update_goal_id_must_match_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            snapshot = create_live_snapshot(root, **BINDING, resource_type="goal", resource_id=42, normalized_state=BEFORE, evidence_at=NOW)
            with self.assertRaises(AdvisorError) as raised:
                create_mutation_plan(
                    root, operation="goal.update.action", snapshot_path=snapshot["path"],
                    after={**AFTER, "id": 43}, created_at=NOW, **BINDING,
                )
            self.assertEqual("PLAN_RESOURCE_MISMATCH", raised.exception.code)

    def test_history_is_secret_free_and_contracts_validate(self):
        with tempfile.TemporaryDirectory() as root:
            snapshot, plan = build(root)
            verify_plan_confirmation(
                plan["path"], confirmation=confirmation_phrase(plan["artifact"]), current_state=BEFORE,
                checked_at=NOW + timedelta(minutes=1), project_root=root, **BINDING,
            )
            history = mutation_history(root)
            self.assertEqual(["SNAPSHOT_RECORDED", "PLAN_AWAITING_CONFIRMATION", "CONFIRMATION_VERIFIED"], [item["event"] for item in history])
            serialized = json.dumps(history, ensure_ascii=False).lower()
            self.assertNotIn("owner@example", serialized)
            self.assertNotIn("client-app", serialized)
            self.assertNotIn("oauth", serialized)
            self.assertNotIn(str(Path(root).resolve()).lower(), serialized)
            self.assertTrue(validate("live-resource-snapshot", snapshot["path"])["valid"])
            self.assertTrue(validate("mutation-plan", plan["path"])["valid"])
            journal_path = next((Path(root) / ".yandex-metrika-advisor" / "mutation-journal").glob("*.json"))
            self.assertTrue(validate("mutation-journal-entry", journal_path)["valid"])

    def test_local_profile_counter_lock_blocks_concurrent_processing(self):
        with tempfile.TemporaryDirectory() as root:
            with mutation_lock(root, profile_id="business", counter_id=123):
                with self.assertRaises(AdvisorError) as raised:
                    with mutation_lock(root, profile_id="business", counter_id=123):
                        pass
                self.assertEqual("MUTATION_LOCKED", raised.exception.code)
                with mutation_lock(root, profile_id="business", counter_id=124):
                    pass
            with mutation_lock(root, profile_id="business", counter_id=123):
                pass

    def test_secret_like_fields_are_rejected_before_write(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(AdvisorError) as raised:
                create_live_snapshot(
                    root, **BINDING, resource_type="goal", resource_id=42,
                    normalized_state={"authorization": "OAuth secret"}, evidence_at=NOW,
                )
            self.assertEqual("MUTATION_ARTIFACT_SECRET_DETECTED", raised.exception.code)
            self.assertFalse((Path(root) / ".yandex-metrika-advisor" / "live-resource-snapshots").exists())


if __name__ == "__main__":
    unittest.main()
