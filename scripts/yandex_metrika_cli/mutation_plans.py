"""Immutable snapshots and plans for protected goal changes.

This module deliberately has no transport dependency and cannot apply a change.
"""

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .artifacts import canonical, content_hash
from .errors import AdvisorError
from .goal_policy import validate_goal_candidate
from .mutation_contracts import request_body
from .paths import project_data_path

PLAN_TTL = timedelta(minutes=30)
CONFIRMATION_PREFIX = "Применить"
SECRET_MARKERS = ("oauth_token", "authorization", "client_secret", "password", "access_token")


def _utc(value=None):
    result = value or datetime.now(timezone.utc)
    if result.tzinfo is None:
        raise AdvisorError("TIMEZONE_REQUIRED", "Plan timestamps must include a timezone.")
    return result.astimezone(timezone.utc)


def _iso(value):
    return _utc(value).isoformat().replace("+00:00", "Z")


def _parse(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise AdvisorError("ARTIFACT_INVALID", "Artifact contains an invalid timestamp.") from exc
    return _utc(result)


def _fingerprint(value):
    if not isinstance(value, str) or not value:
        raise AdvisorError("PLAN_BINDING_INVALID", "Identity bindings must be non-empty strings.")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def identity_binding(*, profile_id, provider_login, client_id, counter_id, counter_permission):
    if not isinstance(counter_id, int) or isinstance(counter_id, bool) or counter_id <= 0:
        raise AdvisorError("PLAN_BINDING_INVALID", "Counter ID must be a positive integer.")
    if not all(isinstance(value, str) and value for value in (profile_id, counter_permission)):
        raise AdvisorError("PLAN_BINDING_INVALID", "Profile and counter permission are required.")
    return {
        "profileId": profile_id,
        "loginFingerprint": _fingerprint(provider_login),
        "clientFingerprint": _fingerprint(client_id),
        "counterId": counter_id,
        "counterPermission": counter_permission,
    }


def _artifact_without_hash(value):
    return {key: item for key, item in value.items() if key != "contentSha256"}


def _assert_safe(document):
    found = []
    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                lowered = str(key).lower()
                found.extend(marker for marker in SECRET_MARKERS if marker in lowered)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and re_secret_value(value):
            found.append("secret-value")
    walk(document)
    if found:
        raise AdvisorError("MUTATION_ARTIFACT_SECRET_DETECTED", "Mutation artifact contains a secret-like field.", details={"markers": sorted(set(found))})


def re_secret_value(value):
    parts = value.strip().split()
    return len(parts) == 2 and parts[0].lower() in {"oauth", "bearer"} and len(parts[1]) >= 8


def _write_immutable(project_root, folder_name, document):
    _assert_safe(document)
    payload = dict(document)
    payload["contentSha256"] = content_hash(payload)
    folder = project_data_path(Path(project_root)) / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{payload['contentSha256']}.json"
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(encoded)
    except FileExistsError:
        existing = read_mutation_artifact(path, payload["artifactType"])
        if existing != payload:
            raise AdvisorError("IMMUTABLE_ARTIFACT_CONFLICT", "An immutable artifact path already contains different data.")
    return {"path": str(path), "artifact": payload}


def read_mutation_artifact(path, expected_type=None):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdvisorError("ARTIFACT_INVALID", "Mutation artifact cannot be read.") from exc
    claimed = value.get("contentSha256")
    if claimed != content_hash(_artifact_without_hash(value)):
        raise AdvisorError("ARTIFACT_HASH_MISMATCH", "Artifact content does not match its SHA-256.")
    if expected_type and value.get("artifactType") != expected_type:
        raise AdvisorError("ARTIFACT_TYPE_MISMATCH", "Artifact has the wrong type.")
    _assert_safe(value)
    return value


def _journal(project_root, *, event, binding, generated_at, snapshot_sha=None, plan_sha=None,
             receipt_sha=None, attempt_id=None, final_state=None):
    document = {
        "schemaVersion": 1,
        "artifactType": "mutation-journal-entry",
        "generatedAt": _iso(generated_at),
        "event": event,
        "profileId": binding["profileId"],
        "counterId": binding["counterId"],
        "snapshotSha256": snapshot_sha,
        "planSha256": plan_sha,
    }
    if receipt_sha is not None: document["receiptSha256"] = receipt_sha
    if attempt_id is not None: document["attemptId"] = attempt_id
    if final_state is not None: document["finalState"] = final_state
    return _write_immutable(project_root, "mutation-journal", document)


def create_live_snapshot(project_root, *, profile_id, provider_login, client_id, counter_id,
                         counter_permission, resource_type, resource_id, normalized_state, evidence_at=None):
    binding = identity_binding(profile_id=profile_id, provider_login=provider_login, client_id=client_id,
                               counter_id=counter_id, counter_permission=counter_permission)
    evidence = _utc(evidence_at)
    document = {
        "schemaVersion": 1,
        "artifactType": "live-resource-snapshot",
        "evidenceAt": _iso(evidence),
        "binding": binding,
        "resource": {"type": str(resource_type), "id": resource_id},
        "normalizedState": normalized_state,
        "stateSha256": content_hash(normalized_state),
    }
    result = _write_immutable(project_root, "live-resource-snapshots", document)
    _journal(project_root, event="SNAPSHOT_RECORDED", binding=binding, generated_at=evidence,
             snapshot_sha=result["artifact"]["contentSha256"])
    return result


def _diff(before, after):
    if not isinstance(before, dict):
        return [{"field": "goal", "before": before, "after": after}]
    return [
        {"field": key, "before": before.get(key), "after": after.get(key)}
        for key in sorted(set(before) | set(after))
        if before.get(key) != after.get(key)
    ]


def create_mutation_plan(project_root, *, operation, snapshot_path, after, profile_id, provider_login,
                         client_id, counter_id, counter_permission, created_at=None, ttl=PLAN_TTL,
                         policy_decisions=None, warnings=None, business_context=None,
                         site_requirement=None, verification=None):
    if ttl != PLAN_TTL:
        raise AdvisorError("PLAN_TTL_NOT_ALLOWED", "Protected goal plans use a fixed 30-minute lifetime.")
    snapshot = read_mutation_artifact(snapshot_path, "live-resource-snapshot")
    binding = identity_binding(profile_id=profile_id, provider_login=provider_login, client_id=client_id,
                               counter_id=counter_id, counter_permission=counter_permission)
    if binding != snapshot["binding"]:
        raise AdvisorError("PLAN_BINDING_MISMATCH", "Profile, account, OAuth application, permission or counter differs from the snapshot.")
    validation = validate_goal_candidate(operation, after)
    resource_id = snapshot["resource"]["id"]
    if operation.startswith("goal.update.") and after.get("id") != resource_id:
        raise AdvisorError("PLAN_RESOURCE_MISMATCH", "Updated goal ID differs from the live snapshot.")
    created = _utc(created_at)
    expires = created + ttl
    before = snapshot["normalizedState"]
    core = {
        "schemaVersion": 1,
        "artifactType": "mutation-plan",
        "state": "AWAITING_CONFIRMATION",
        "operation": operation,
        "riskClass": "measurement-configuration",
        "binding": binding,
        "resource": snapshot["resource"],
        "sourceSnapshotSha256": snapshot["contentSha256"],
        "sourceStateSha256": snapshot["stateSha256"],
        "before": before,
        "after": validation["normalizedCandidate"],
        "diff": _diff(before, after),
        "requestPreview": request_body(operation, validation["normalizedCandidate"]),
        "preconditions": ["binding-unchanged", "source-state-unchanged", "plan-not-expired", "exact-sha-confirmation"],
        "policyDecisions": ["goal-policy-accepted", "network-disabled-until-apply", "single-resource-only", *(policy_decisions or [])],
        "warnings": list(warnings or []),
        "businessContext": business_context,
        "siteRequirement": site_requirement,
        "verification": verification,
        "createdAt": _iso(created),
        "expiresAt": _iso(expires),
        "confirmation": {"mode": "exact-full-sha256", "prefix": CONFIRMATION_PREFIX, "shaSource": "contentSha256"},
    }
    core["planId"] = content_hash(core)[:32]
    result = _write_immutable(project_root, "mutation-plans", core)
    _journal(project_root, event="PLAN_AWAITING_CONFIRMATION", binding=binding, generated_at=created,
             snapshot_sha=snapshot["contentSha256"], plan_sha=result["artifact"]["contentSha256"])
    return result


def confirmation_phrase(plan):
    return f"{plan['confirmation']['prefix']} {plan['contentSha256']}"


def verify_plan_confirmation(plan_path, *, confirmation, profile_id, provider_login, client_id,
                             counter_id, counter_permission, current_state, checked_at=None, project_root=None,
                             current_context_sha256=None):
    plan = read_mutation_artifact(plan_path, "mutation-plan")
    if confirmation != confirmation_phrase(plan):
        raise AdvisorError("CONFIRMATION_SHA_MISMATCH", "Confirmation must contain the exact full plan SHA-256.")
    checked = _utc(checked_at)
    if checked >= _parse(plan["expiresAt"]):
        raise AdvisorError("PLAN_EXPIRED", "The 30-minute plan has expired and must be rebuilt from live state.")
    binding = identity_binding(profile_id=profile_id, provider_login=provider_login, client_id=client_id,
                               counter_id=counter_id, counter_permission=counter_permission)
    if binding != plan["binding"]:
        raise AdvisorError("PLAN_BINDING_MISMATCH", "Profile, account, OAuth application, permission or counter differs from the plan.")
    if content_hash(current_state) != plan["sourceStateSha256"]:
        raise AdvisorError("SOURCE_STATE_CHANGED", "The resource changed after the plan was prepared.")
    expected_context = (plan.get("businessContext") or {}).get("contextSha256")
    if expected_context and current_context_sha256 != expected_context:
        raise AdvisorError("PRIMARY_GOAL_CONTEXT_CHANGED", "Confirmed business goal context changed after the plan was prepared.")
    result = {
        "status": "CONFIRMED_LOCAL_ONLY",
        "planSha256": plan["contentSha256"],
        "networkRequestPerformed": False,
        "applyAvailable": False,
    }
    if project_root is not None:
        _journal(project_root, event="CONFIRMATION_VERIFIED", binding=binding, generated_at=checked,
                 snapshot_sha=plan["sourceSnapshotSha256"], plan_sha=plan["contentSha256"])
    return result


def mutation_history(project_root):
    folder = project_data_path(Path(project_root)) / "mutation-journal"
    if not folder.exists():
        return []
    entries = [read_mutation_artifact(path, "mutation-journal-entry") for path in folder.glob("*.json")]
    event_order = {
        "SNAPSHOT_RECORDED": 0, "PLAN_AWAITING_CONFIRMATION": 1, "CONFIRMATION_VERIFIED": 2,
        "APPLY_ATTEMPT_STARTED": 3, "APPLY_RECEIPT_RECORDED": 4, "RECONCILIATION_RECORDED": 5,
    }
    return sorted(entries, key=lambda item: (item["generatedAt"], event_order.get(item["event"], 99), item["contentSha256"]))


@contextmanager
def mutation_lock(project_root, *, profile_id, counter_id):
    key = hashlib.sha256(f"{profile_id}:{counter_id}".encode("utf-8")).hexdigest()
    folder = project_data_path(Path(project_root)) / "mutation-locks"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{key}.lock"
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise AdvisorError("MUTATION_LOCKED", "Another local plan for this profile and counter is already being processed.") from exc
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"profileId": profile_id, "counterId": counter_id}, handle, separators=(",", ":"))
        yield
    finally:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
