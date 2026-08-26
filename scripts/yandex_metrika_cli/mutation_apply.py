"""Single-use goal mutation apply with preflight, readback and immutable receipts."""

import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .artifacts import ArtifactStore, content_hash
from .errors import AdvisorError
from .goal_changes import _counter_access, _normalize_goal_collection
from .goal_updates import _current_candidate
from .mutation_contracts import capability, request_body
from .mutation_plans import (
    _iso, _journal, _write_immutable, confirmation_phrase, identity_binding, mutation_lock,
    read_mutation_artifact, verify_plan_confirmation,
)
from .mutation_transport import MutationTransport
from .paths import project_data_path


def _attempt_path(project_root, plan_sha):
    folder = project_data_path(Path(project_root)) / "mutation-attempts"
    return folder / f"{plan_sha}.json"


def _assert_not_attempted(project_root, plan_sha):
    if _attempt_path(project_root, plan_sha).exists():
        raise AdvisorError("OPERATION_ALREADY_ATTEMPTED", "This immutable plan already has a mutation attempt; use reconciliation instead.")


def _create_attempt_marker(project_root, plan, attempted_at):
    attempt_id = secrets.token_hex(16)
    path = _attempt_path(project_root, plan["contentSha256"])
    path.parent.mkdir(parents=True, exist_ok=True)
    marker = {
        "schemaVersion": 1,
        "planSha256": plan["contentSha256"],
        "attemptId": attempt_id,
        "attemptedAt": _iso(attempted_at),
    }
    try:
        with path.open("x", encoding="utf-8") as handle:
            json.dump(marker, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise AdvisorError("OPERATION_ALREADY_ATTEMPTED", "This immutable plan already has a mutation attempt; use reconciliation instead.") from exc
    return marker


def _context_sha(path):
    return ArtifactStore.read(path, "project-profile")["contentSha256"] if path else None


def _profile_binding(auth, api, plan):
    profile_id = plan["binding"]["profileId"]
    profile, token = auth.resolve(profile_id)
    if "metrika:write" not in profile.get("declaredScopes", []):
        raise AdvisorError("WRITE_SCOPE_NOT_READY", "This profile was not authorized with the declared metrika:write scope.")
    permission = _counter_access(api, profile_id, plan["binding"]["counterId"])
    binding = identity_binding(
        profile_id=profile["id"], provider_login=profile["login"], client_id=profile["clientId"],
        counter_id=plan["binding"]["counterId"], counter_permission=permission,
    )
    if binding != plan["binding"]:
        raise AdvisorError("PLAN_BINDING_MISMATCH", "Profile, account, OAuth application, permission or counter differs from the plan.")
    return profile, token, permission


def _current_state(api, plan, profile_id):
    counter = plan["binding"]["counterId"]
    registered = capability(plan["operation"])
    if registered.resource_mode == "update":
        response = api.goal(counter, plan["resource"]["id"], profile_id)
        goal = response.get("goal") if isinstance(response, dict) else None
        return _current_candidate(goal)
    response = api.goals(counter, profile_id)
    goals = response.get("goals", []) if isinstance(response, dict) else []
    return _normalize_goal_collection(goals)


def _normalize_actual(goal):
    if not isinstance(goal, dict) or goal.get("type") not in {"action", "url"}:
        return None
    try:
        return _current_candidate(goal)
    except AdvisorError:
        return None


def _matches(actual, expected):
    normalized = _normalize_actual(actual)
    if normalized is None:
        return False, None
    projected = {key: normalized.get(key) for key in expected}
    return projected == expected, normalized


def readback_plan(api, plan, profile_id):
    counter = plan["binding"]["counterId"]
    expected = plan["after"]
    registered = capability(plan["operation"])
    try:
        if registered.resource_mode == "update":
            response = api.goal(counter, plan["resource"]["id"], profile_id)
            goal = response.get("goal") if isinstance(response, dict) else None
            matches, actual = _matches(goal, expected)
            return {
                "state": "VERIFIED" if matches else "MISMATCH",
                "resourceId": plan["resource"]["id"],
                "actualStateSha256": content_hash(actual) if actual else None,
                "expectedStateSha256": content_hash(expected),
            }
        response = api.goals(counter, profile_id)
        goals = response.get("goals", []) if isinstance(response, dict) else []
        matches = []
        for goal in goals:
            same, actual = _matches(goal, expected)
            if same:
                matches.append((goal.get("id"), actual))
        if len(matches) == 1:
            resource_id, actual = matches[0]
            return {"state": "VERIFIED", "resourceId": resource_id, "actualStateSha256": content_hash(actual), "expectedStateSha256": content_hash(expected)}
        return {
            "state": "NOT_FOUND" if not matches else "AMBIGUOUS",
            "resourceId": None,
            "matchCount": len(matches),
            "actualStateSha256": None,
            "expectedStateSha256": content_hash(expected),
        }
    except AdvisorError as exc:
        return {"state": "UNAVAILABLE", "errorCode": exc.code, "resourceId": None, "actualStateSha256": None, "expectedStateSha256": content_hash(expected)}


def _write_receipt(project_root, plan, marker, *, delivery, readback, final_state, mutation_count, reconciles=None, at=None):
    reviewed_at = at or datetime.now(timezone.utc)
    follow_up = {
        "status": "SCHEDULED" if final_state == "VERIFIED" else ("BLOCKED_PENDING_RECONCILIATION" if final_state == "UNRESOLVED" else "NEW_PLAN_REQUIRED"),
        "minimumCompletedDays": 7,
        "earliestReviewDate": (reviewed_at + timedelta(days=7)).date().isoformat() if final_state == "VERIFIED" else None,
        "excludesCurrentDay": True,
        "method": (plan.get("verification") or {}).get("measurementCheck") or "Keep the definition stable and verify the confirmed outcome over completed days.",
        "businessEffectProven": False,
    }
    document = {
        "schemaVersion": 1,
        "artifactType": "mutation-receipt",
        "attemptId": marker["attemptId"],
        "planSha256": plan["contentSha256"],
        "operation": plan["operation"],
        "binding": plan["binding"],
        "resource": {"type": "goal", "id": readback.get("resourceId") or plan["resource"].get("id")},
        "attemptedAt": marker["attemptedAt"],
        "delivery": delivery,
        "readback": readback,
        "finalState": final_state,
        "networkMutationCount": mutation_count,
        "reconcilesReceiptSha256": reconciles,
        "measurementFollowUp": follow_up,
    }
    result = _write_immutable(project_root, "mutation-receipts", document)
    _journal(
        project_root, event="RECONCILIATION_RECORDED" if reconciles else "APPLY_RECEIPT_RECORDED",
        binding=plan["binding"], generated_at=reviewed_at,
        snapshot_sha=plan["sourceSnapshotSha256"], plan_sha=plan["contentSha256"],
        receipt_sha=result["artifact"]["contentSha256"], attempt_id=marker["attemptId"], final_state=final_state,
    )
    return result


def apply_plan(api, auth, project_root, *, plan_path, confirmation, context_path=None, transport=None, attempted_at=None):
    plan = read_mutation_artifact(plan_path, "mutation-plan")
    if confirmation != confirmation_phrase(plan):
        raise AdvisorError("CONFIRMATION_SHA_MISMATCH", "Confirmation must contain the exact full plan SHA-256.")
    registered = capability(plan["operation"])
    now = attempted_at or datetime.now(timezone.utc)
    profile_id = plan["binding"]["profileId"]
    _assert_not_attempted(project_root, plan["contentSha256"])
    with mutation_lock(project_root, profile_id=profile_id, counter_id=plan["binding"]["counterId"]):
        _assert_not_attempted(project_root, plan["contentSha256"])
        profile, token, permission = _profile_binding(auth, api, plan)
        current = _current_state(api, plan, profile_id)
        if plan.get("requestPreview") != request_body(plan["operation"], plan["after"]):
            raise AdvisorError("PLAN_REQUEST_PREVIEW_MISMATCH", "The exact provider request no longer matches the immutable plan preview.")
        verify_plan_confirmation(
            plan_path,
            confirmation=confirmation,
            profile_id=profile["id"], provider_login=profile["login"], client_id=profile["clientId"],
            counter_id=plan["binding"]["counterId"], counter_permission=permission,
            current_state=current, current_context_sha256=_context_sha(context_path), checked_at=now,
            project_root=project_root,
        )
        marker = _create_attempt_marker(project_root, plan, now)
        _journal(
            project_root, event="APPLY_ATTEMPT_STARTED", binding=plan["binding"], generated_at=now,
            snapshot_sha=plan["sourceSnapshotSha256"], plan_sha=plan["contentSha256"], attempt_id=marker["attemptId"],
        )
        delivery = {"state": "SENT", "providerStatus": None}
        error = None
        try:
            response = (transport or MutationTransport()).send(
                plan["operation"], counter=plan["binding"]["counterId"],
                resource_id=plan["resource"].get("id") if registered.resource_mode == "update" else None,
                candidate=plan["after"], token=token,
            )
            delivery = {"state": "RESPONDED", "providerStatus": response["status"]}
        except AdvisorError as exc:
            error = exc
            delivery = {
                "state": "RESPONDED" if exc.code == "MUTATION_REJECTED_BY_PROVIDER" else "UNKNOWN",
                "providerStatus": exc.details.get("status"),
                "errorCode": exc.code,
            }
            for key in ("providerErrorCode", "providerErrorMessage"):
                if key in exc.details:
                    delivery[key] = exc.details[key]
        except Exception as exc:
            error = AdvisorError("DELIVERY_UNKNOWN_RECONCILIATION_REQUIRED", "An unexpected local failure occurred after delivery may have started; do not retry.")
            delivery = {"state": "UNKNOWN", "providerStatus": None, "errorCode": error.code, "reason": type(exc).__name__}
        readback = readback_plan(api, plan, profile_id)
        if readback["state"] == "VERIFIED":
            final_state = "VERIFIED"
        elif error and error.code == "MUTATION_REJECTED_BY_PROVIDER" and readback["state"] in {"MISMATCH", "NOT_FOUND"}:
            final_state = "FAILED_SAFE"
        else:
            final_state = "UNRESOLVED"
        receipt = _write_receipt(
            project_root, plan, marker, delivery=delivery, readback=readback,
            final_state=final_state, mutation_count=1, at=now,
        )
        write_readiness_recorded = False
        if final_state == "VERIFIED" and hasattr(auth, "mark_write_verified"):
            try:
                auth.mark_write_verified(profile_id)
                write_readiness_recorded = True
            except AdvisorError:
                pass
        return {
            "status": final_state,
            "planSha256": plan["contentSha256"],
            "attemptId": marker["attemptId"],
            "receipt": receipt,
            "networkMutationCount": 1,
            "automaticRetryPerformed": False,
            "writeReadinessRecorded": write_readiness_recorded,
            "nextAction": "completed-period-measurement-check" if final_state == "VERIFIED" else "read-only-reconciliation",
        }


def reconcile_receipt(api, auth, project_root, *, receipt_path, reconciled_at=None):
    receipt = read_mutation_artifact(receipt_path, "mutation-receipt")
    if receipt["finalState"] != "UNRESOLVED":
        raise AdvisorError("RECONCILIATION_NOT_REQUIRED", "Only an unresolved receipt can be reconciled.")
    plan_folder = project_data_path(Path(project_root)) / "mutation-plans"
    plan_path = plan_folder / f"{receipt['planSha256']}.json"
    plan = read_mutation_artifact(plan_path, "mutation-plan")
    profile, _ = auth.resolve(plan["binding"]["profileId"])
    if identity_binding(
        profile_id=profile["id"], provider_login=profile["login"], client_id=profile["clientId"],
        counter_id=plan["binding"]["counterId"], counter_permission=plan["binding"]["counterPermission"],
    ) != plan["binding"]:
        raise AdvisorError("PLAN_BINDING_MISMATCH", "The current profile identity differs from the unresolved plan.")
    readback = readback_plan(api, plan, profile["id"])
    final_state = "VERIFIED" if readback["state"] == "VERIFIED" else "UNRESOLVED"
    marker = {"attemptId": receipt["attemptId"], "attemptedAt": receipt["attemptedAt"]}
    result = _write_receipt(
        project_root, plan, marker,
        delivery={key: receipt["delivery"][key] for key in ("state", "providerStatus", "errorCode", "providerErrorCode", "providerErrorMessage") if key in receipt["delivery"]},
        readback=readback, final_state=final_state, mutation_count=0,
        reconciles=receipt["contentSha256"], at=reconciled_at or datetime.now(timezone.utc),
    )
    return {"status": final_state, "receipt": result, "networkMutationCount": 0, "automaticRetryPerformed": False}
