"""Typed read-only discovery and protected plan builder for new goals."""

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from .api import counter_id as validated_counter_id
from .errors import AdvisorError
from .goal_policy import CONTROL_CHARACTER, EMAIL, PHONE, SECRET_ASSIGNMENT, SENSITIVE_URL_VALUE, validate_goal_candidate
from .mutation_plans import create_live_snapshot, create_mutation_plan

SPEC_FIELDS = {
    "schemaVersion", "artifactType", "businessOutcome", "goalType", "name",
    "eventName", "pageCondition", "defaultPrice", "favorite",
}
WRITE_PERMISSIONS = {"own", "edit"}
PROVEN_WRITE_READINESS = {"verified", "verified-by-successful-goal-mutation-readback"}


def _fail(code, message, **details):
    raise AdvisorError(code, message, details=details)


def _read_spec(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdvisorError("GOAL_SPEC_INVALID", "Goal plan input must be valid local JSON.") from exc
    if not isinstance(value, dict):
        _fail("GOAL_SPEC_INVALID", "Goal plan input must be an object.")
    unknown = sorted(set(value) - SPEC_FIELDS)
    if unknown:
        _fail("V2_FIELD_NOT_ALLOWED", "Goal plan input contains unknown fields.", fields=unknown)
    required = {"schemaVersion", "artifactType", "businessOutcome", "goalType", "name"}
    missing = sorted(required - set(value))
    if missing:
        _fail("GOAL_SPEC_INVALID", "Goal plan input is missing required fields.", fields=missing)
    if value["schemaVersion"] != 1 or value["artifactType"] != "goal-create-spec":
        _fail("GOAL_SPEC_INVALID", "Goal plan input has an unsupported contract version or type.")
    outcome = value["businessOutcome"]
    if (not isinstance(outcome, str) or not outcome.strip() or len(outcome) > 500
            or CONTROL_CHARACTER.search(outcome) or EMAIL.search(outcome) or PHONE.search(outcome)
            or SENSITIVE_URL_VALUE.search(outcome) or SECRET_ASSIGNMENT.search(outcome)):
        _fail("BUSINESS_OUTCOME_INVALID", "Business outcome must be short and contain no personal data or secrets.")
    if value["goalType"] not in {"action", "url"}:
        _fail("GOAL_TYPE_NOT_ALLOWED", "Version 2.0 supports only JavaScript event and page URL goals.")
    return value


def _candidate(spec):
    common = {"name": spec["name"], "type": spec["goalType"]}
    if "defaultPrice" in spec:
        common["default_price"] = spec["defaultPrice"]
    if "favorite" in spec:
        common["is_favorite"] = spec["favorite"]
    if spec["goalType"] == "action":
        if set(spec) & {"pageCondition"} or "eventName" not in spec:
            _fail("GOAL_SPEC_INVALID", "JavaScript goal requires eventName and cannot contain pageCondition.")
        common["conditions"] = [{"type": "exact", "url": spec["eventName"]}]
        operation = "goal.create.action"
    else:
        if set(spec) & {"eventName"} or not isinstance(spec.get("pageCondition"), dict):
            _fail("GOAL_SPEC_INVALID", "URL goal requires pageCondition and cannot contain eventName.")
        condition = spec["pageCondition"]
        if set(condition) != {"operator", "value"}:
            _fail("GOAL_SPEC_INVALID", "Page condition requires only operator and value.")
        common["conditions"] = [{"type": condition["operator"], "url": condition["value"]}]
        operation = "goal.create.url"
    return operation, validate_goal_candidate(operation, common)["normalizedCandidate"]


def _normalized_conditions(goal):
    result = []
    for condition in goal.get("conditions") or []:
        if isinstance(condition, dict):
            result.append((str(condition.get("type", "")).strip(), str(condition.get("url", "")).strip()))
    return tuple(sorted(result))


def _name(value):
    return " ".join(str(value or "").casefold().split())


def analyze_duplicates(existing_goals, candidate):
    exact = []
    similar = []
    candidate_name = _name(candidate["name"])
    candidate_conditions = _normalized_conditions(candidate)
    candidate_value = candidate_conditions[0][1] if candidate_conditions else ""
    for goal in existing_goals:
        if not isinstance(goal, dict) or goal.get("type") != candidate["type"]:
            continue
        goal_id = goal.get("id")
        conditions = _normalized_conditions(goal)
        if conditions == candidate_conditions:
            exact.append({"goalId": goal_id, "name": goal.get("name"), "reason": "same-type-and-condition"})
            continue
        name_score = SequenceMatcher(None, candidate_name, _name(goal.get("name"))).ratio()
        value = conditions[0][1] if conditions else ""
        condition_score = SequenceMatcher(None, candidate_value, value).ratio() if candidate_value and value else 0.0
        score = max(name_score, condition_score)
        if score >= 0.72:
            similar.append({
                "goalId": goal_id,
                "name": goal.get("name"),
                "reason": "similar-name" if name_score >= condition_score else "similar-condition",
                "score": round(score, 3),
            })
    return {
        "exact": sorted(exact, key=lambda item: (str(item["goalId"]), _name(item["name"]))),
        "similar": sorted(similar, key=lambda item: (-item["score"], str(item["goalId"])))[:5],
    }


def _normalize_goal_collection(goals):
    fields = ("id", "name", "type", "conditions", "default_price", "is_favorite", "status", "goal_source")
    normalized = [{key: goal.get(key) for key in fields if key in goal} for goal in goals if isinstance(goal, dict)]
    return sorted(normalized, key=lambda item: (str(item.get("id", "")), _name(item.get("name"))))


def _counter_access(api, profile_id, selected_counter):
    response = api.counters(profile_id)
    counters = response.get("counters", []) if isinstance(response, dict) else []
    found = next((item for item in counters if str(item.get("id")) == str(selected_counter)), None)
    if not found:
        _fail("COUNTER_NOT_ACCESSIBLE", "Selected counter is not available to this profile.")
    permission = str(found.get("permission") or "").lower()
    if permission not in WRITE_PERMISSIONS:
        _fail("COUNTER_PERMISSION_INSUFFICIENT", "Creating a goal requires owner or edit access.", permission=permission or "unknown")
    return permission


def _site_requirement(counter, candidate):
    condition = candidate["conditions"][0]
    if candidate["type"] == "action":
        return {
            "kind": "javascript-event",
            "eventName": condition["url"],
            "instruction": f"После подтверждённого бизнес-действия сайт должен вызвать ym({counter}, 'reachGoal', '{condition['url']}').",
            "productionCodeChanged": False,
        }
    return {
        "kind": "page-view",
        "operator": condition["type"],
        "value": condition["url"],
        "instruction": "После успешного бизнес-действия пользователь должен попасть на страницу, соответствующую этому условию.",
        "productionCodeChanged": False,
    }


def create_goal_plan(api, auth, project_root, *, profile_id, counter, spec_path, created_at=None):
    selected_counter = int(validated_counter_id(counter))
    profile, _ = auth.resolve(profile_id)
    permission = _counter_access(api, profile_id, selected_counter)
    spec = _read_spec(spec_path)
    operation, candidate = _candidate(spec)
    response = api.goals(selected_counter, profile_id)
    goals = response.get("goals", []) if isinstance(response, dict) else []
    duplicates = analyze_duplicates(goals, candidate)
    if duplicates["exact"]:
        _fail(
            "GOAL_SEMANTIC_DUPLICATE",
            "An equivalent goal already exists; a second goal would fragment measurement.",
            matches=duplicates["exact"],
        )
    normalized_goals = _normalize_goal_collection(goals)
    binding = {
        "profile_id": profile["id"],
        "provider_login": profile["login"],
        "client_id": profile["clientId"],
        "counter_id": selected_counter,
        "counter_permission": permission,
    }
    snapshot = create_live_snapshot(
        project_root,
        **binding,
        resource_type="goal-collection",
        resource_id=selected_counter,
        normalized_state=normalized_goals,
        evidence_at=created_at,
    )
    site_requirement = _site_requirement(selected_counter, candidate)
    warnings = []
    if duplicates["similar"]:
        warnings.append({"code": "SIMILAR_GOALS_REQUIRE_REVIEW", "matches": duplicates["similar"]})
    if profile.get("writeReadiness") not in PROVEN_WRITE_READINESS:
        warnings.append({"code": "WRITE_SCOPE_DECLARED_NOT_PROVEN"})
    verification = {
        "providerReadback": "Find exactly one goal with the planned type, name and condition after apply.",
        "siteCheck": site_requirement,
        "measurementCheck": "After data accumulates, verify goal reaches only on the confirmed business outcome.",
    }
    plan = create_mutation_plan(
        project_root,
        operation=operation,
        snapshot_path=snapshot["path"],
        after=candidate,
        created_at=created_at,
        policy_decisions=["semantic-duplicate-check-passed", "typed-goal-create-spec"],
        warnings=warnings,
        business_context={"outcome": spec["businessOutcome"].strip()},
        site_requirement=site_requirement,
        verification=verification,
        **binding,
    )
    return {
        "selectedProfile": auth.public(profile),
        "selectedCounter": selected_counter,
        "duplicateAnalysis": duplicates,
        "snapshot": snapshot,
        "plan": plan,
        "applyAvailable": True,
        "networkMutationPerformed": False,
        "userExplanation": {
            "businessOutcome": spec["businessOutcome"].strip(),
            "goal": candidate,
            "siteRequirement": site_requirement,
            "verification": verification,
            "warning": "The plan is local only and has not changed Yandex Metrica.",
        },
    }
