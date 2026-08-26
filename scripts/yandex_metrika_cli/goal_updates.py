"""Read live state and prepare an immutable protected plan for one existing goal."""

import json
from pathlib import Path

from .api import counter_id as validated_counter_id, goal_id as validated_goal_id
from .artifacts import ArtifactStore
from .errors import AdvisorError
from .goal_changes import PROVEN_WRITE_READINESS, _counter_access, _site_requirement, analyze_duplicates
from .goal_policy import CONTROL_CHARACTER, EMAIL, PHONE, SECRET_ASSIGNMENT, SENSITIVE_URL_VALUE, validate_goal_candidate
from .mutation_plans import create_live_snapshot, create_mutation_plan

SPEC_FIELDS = {"schemaVersion", "artifactType", "businessReason", "goalId", "expectedGoalType", "changes"}
CHANGE_FIELDS = {"name", "eventName", "pageCondition", "defaultPrice", "favorite"}


def _fail(code, message, **details):
    raise AdvisorError(code, message, details=details)


def _read_spec(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AdvisorError("GOAL_UPDATE_SPEC_INVALID", "Goal update input must be valid local JSON.") from exc
    if not isinstance(value, dict):
        _fail("GOAL_UPDATE_SPEC_INVALID", "Goal update input must be an object.")
    unknown = sorted(set(value) - SPEC_FIELDS)
    if unknown:
        _fail("V2_FIELD_NOT_ALLOWED", "Goal update input contains unknown fields.", fields=unknown)
    required = SPEC_FIELDS
    missing = sorted(required - set(value))
    if missing:
        _fail("GOAL_UPDATE_SPEC_INVALID", "Goal update input is missing required fields.", fields=missing)
    if value["schemaVersion"] != 1 or value["artifactType"] != "goal-update-spec":
        _fail("GOAL_UPDATE_SPEC_INVALID", "Goal update input has an unsupported contract version or type.")
    if value["expectedGoalType"] not in {"action", "url"}:
        _fail("GOAL_TYPE_NOT_ALLOWED", "Version 2.0 supports only JavaScript event and page URL goals.")
    if not isinstance(value["goalId"], int) or isinstance(value["goalId"], bool) or value["goalId"] <= 0:
        _fail("GOAL_ID_INVALID", "Goal ID must be a positive integer.")
    reason = value["businessReason"]
    if (not isinstance(reason, str) or not reason.strip() or len(reason) > 500
            or CONTROL_CHARACTER.search(reason) or EMAIL.search(reason) or PHONE.search(reason)
            or SENSITIVE_URL_VALUE.search(reason) or SECRET_ASSIGNMENT.search(reason)):
        _fail("BUSINESS_REASON_INVALID", "Business reason must be short and contain no personal data or secrets.")
    changes = value["changes"]
    if not isinstance(changes, dict) or not changes:
        _fail("GOAL_UPDATE_SPEC_INVALID", "At least one explicit change is required.")
    unknown_changes = sorted(set(changes) - CHANGE_FIELDS)
    if unknown_changes:
        _fail("V2_FIELD_NOT_ALLOWED", "Goal update contains fields outside the allowlist.", fields=unknown_changes)
    return value


def _load_context(path, *, profile_id, counter_id):
    context = ArtifactStore.read(path, "project-profile")
    if context.get("profileId") != profile_id or int(context.get("counterId", 0)) != counter_id:
        _fail("PLAN_CONTEXT_BINDING_MISMATCH", "Business context belongs to another profile or counter.")
    goal_map = (context.get("business") or {}).get("goalMap")
    if not isinstance(goal_map, dict) or goal_map.get("confirmedByUser") is not True:
        _fail("CONFIRMED_GOAL_MAP_REQUIRED", "A user-confirmed goal map is required before changing a goal definition.")
    return context, goal_map


def _current_candidate(goal):
    if not isinstance(goal, dict):
        _fail("GOAL_LIVE_STATE_INVALID", "Yandex did not return a valid goal object.")
    if goal.get("goal_source") not in {None, "user"}:
        _fail("GOAL_PROVIDER_MANAGED", "Automatically managed goals are outside the protected update allowlist.")
    goal_type = goal.get("type")
    if goal_type not in {"action", "url"}:
        _fail("GOAL_TYPE_NOT_ALLOWED", "Version 2.0 can change only JavaScript event and page URL goals.")
    candidate = {
        "id": goal.get("id"),
        "name": goal.get("name"),
        "type": goal_type,
        "conditions": goal.get("conditions"),
    }
    if "default_price" in goal:
        candidate["default_price"] = goal["default_price"]
    if "is_favorite" in goal:
        favorite = goal["is_favorite"]
        if isinstance(favorite, bool):
            candidate["is_favorite"] = favorite
        elif isinstance(favorite, int) and favorite in {0, 1}:
            candidate["is_favorite"] = bool(favorite)
        else:
            _fail("GOAL_FAVORITE_INVALID", "Yandex returned an unsupported favorite flag.")
    status = goal.get("status")
    if status != "Active":
        _fail("GOAL_STATUS_NOT_PRESERVABLE", "The live goal status cannot be safely preserved by the protected update allowlist.", status=status)
    candidate["status"] = status
    return validate_goal_candidate(f"goal.update.{goal_type}", candidate)["normalizedCandidate"]


def _apply_changes(current, spec):
    if spec["expectedGoalType"] != current["type"]:
        _fail("GOAL_TYPE_MISMATCH", "The live goal type differs from the explicitly expected type; hidden type changes are forbidden.")
    changes = spec["changes"]
    if current["type"] == "action" and "pageCondition" in changes:
        _fail("GOAL_TYPE_CHANGE_NOT_ALLOWED", "An action goal cannot be changed into a URL goal.")
    if current["type"] == "url" and "eventName" in changes:
        _fail("GOAL_TYPE_CHANGE_NOT_ALLOWED", "A URL goal cannot be changed into an action goal.")
    after = dict(current)
    if "name" in changes:
        after["name"] = changes["name"]
    if "defaultPrice" in changes:
        after["default_price"] = changes["defaultPrice"]
    if "favorite" in changes:
        after["is_favorite"] = changes["favorite"]
    if "eventName" in changes:
        after["conditions"] = [{"type": "exact", "url": changes["eventName"]}]
    if "pageCondition" in changes:
        condition = changes["pageCondition"]
        if not isinstance(condition, dict) or set(condition) != {"operator", "value"}:
            _fail("GOAL_UPDATE_SPEC_INVALID", "Page condition requires only operator and value.")
        after["conditions"] = [{"type": condition["operator"], "url": condition["value"]}]
    validated = validate_goal_candidate(f"goal.update.{current['type']}", after)["normalizedCandidate"]
    if validated == current:
        _fail("GOAL_NO_CHANGES", "The requested values are identical to the current live goal.")
    return validated


def update_goal_plan(api, auth, project_root, *, profile_id, counter, goal, spec_path, context_path, created_at=None):
    selected_counter = int(validated_counter_id(counter))
    selected_goal = int(validated_goal_id(goal))
    profile, _ = auth.resolve(profile_id)
    permission = _counter_access(api, profile_id, selected_counter)
    context, goal_map = _load_context(context_path, profile_id=profile["id"], counter_id=selected_counter)
    spec = _read_spec(spec_path)
    if spec["goalId"] != selected_goal:
        _fail("PLAN_RESOURCE_MISMATCH", "Goal ID in the typed input differs from the selected goal.")

    goals_response = api.goals(selected_counter, profile_id)
    all_goals = goals_response.get("goals", []) if isinstance(goals_response, dict) else []

    # The selected resource is the final provider read. Everything after this line is
    # deterministic local validation and immutable artifact creation.
    live_response = api.goal(selected_counter, selected_goal, profile_id)
    live_goal = live_response.get("goal") if isinstance(live_response, dict) else None
    current = _current_candidate(live_goal)
    if current["id"] != selected_goal:
        _fail("PLAN_RESOURCE_MISMATCH", "Yandex returned another goal than the selected resource.")
    after = _apply_changes(current, spec)

    other_goals = [item for item in all_goals if str(item.get("id")) != str(selected_goal)]
    duplicates = analyze_duplicates(other_goals, after)
    if duplicates["exact"]:
        _fail("GOAL_SEMANTIC_DUPLICATE", "The changed condition would duplicate another existing goal.", matches=duplicates["exact"])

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
        resource_type="goal",
        resource_id=selected_goal,
        normalized_state=current,
        evidence_at=created_at,
    )
    primary_goal_id = goal_map.get("primaryGoalId")
    is_primary = primary_goal_id == selected_goal
    definition_changed = current.get("conditions") != after.get("conditions")
    warnings = []
    if is_primary and definition_changed:
        warnings.append({
            "code": "CONFIRMED_PRIMARY_GOAL_CHANGE",
            "message": "This changes a user-confirmed primary business goal and can make old and new periods incompatible.",
        })
    elif is_primary:
        warnings.append({
            "code": "CONFIRMED_PRIMARY_GOAL_METADATA_CHANGE",
            "message": "This changes display metadata of the confirmed primary goal; its firing definition and historical comparability stay unchanged.",
        })
    if definition_changed:
        warnings.append({"code": "HISTORICAL_DEFINITION_DISCONTINUITY"})
    if duplicates["similar"]:
        warnings.append({"code": "SIMILAR_GOALS_REQUIRE_REVIEW", "matches": duplicates["similar"]})
    if profile.get("writeReadiness") not in PROVEN_WRITE_READINESS:
        warnings.append({"code": "WRITE_SCOPE_DECLARED_NOT_PROVEN"})
    site_requirement = _site_requirement(selected_counter, after)
    verification = {
        "providerReadback": f"Read goal {selected_goal} directly and compare its normalized state with the complete planned target.",
        "siteCheck": site_requirement,
        "measurementCheck": "After apply, compare only periods whose goal definitions are compatible.",
    }
    plan = create_mutation_plan(
        project_root,
        operation=f"goal.update.{current['type']}",
        snapshot_path=snapshot["path"],
        after=after,
        created_at=created_at,
        policy_decisions=["live-goal-read", "goal-type-preserved", "live-active-status-echoed", "single-goal-only", "goal-map-read-only"],
        warnings=warnings,
        business_context={
            "reason": spec["businessReason"].strip(),
            "contextSha256": context["contentSha256"],
            "primaryGoalId": primary_goal_id,
            "targetIsConfirmedPrimary": is_primary,
            "goalMapMutationPerformed": False,
        },
        site_requirement=site_requirement,
        verification=verification,
        **binding,
    )
    return {
        "selectedProfile": auth.public(profile),
        "selectedCounter": selected_counter,
        "selectedGoal": selected_goal,
        "before": current,
        "after": after,
        "diff": plan["artifact"]["diff"],
        "duplicateAnalysis": duplicates,
        "confirmedPrimaryGoal": is_primary,
        "goalMapMutationPerformed": False,
        "snapshot": snapshot,
        "plan": plan,
        "applyAvailable": True,
        "networkMutationPerformed": False,
        "userExplanation": {
            "whatChanges": plan["artifact"]["diff"],
            "businessMeaning": spec["businessReason"].strip(),
            "historicalImpact": "Changing a condition affects future measurement; old data is not recalculated." if definition_changed else "The firing condition is unchanged.",
            "verification": verification,
            "warning": "The plan is local only and has not changed Yandex Metrica or the project goal map.",
        },
    }
