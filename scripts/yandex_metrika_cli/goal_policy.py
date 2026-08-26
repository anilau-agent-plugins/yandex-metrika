"""Offline fail-closed policy for the future v2 goal capabilities.

Stage 1 intentionally exposes no CLI command and performs no network request.
"""

import json
import math
import re
from copy import deepcopy

from .errors import AdvisorError
from .paths import source_root

EVENT_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$")
CONTROL_CHARACTER = re.compile(r"[\x00-\x1f\x7f]")
EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
PHONE = re.compile(r"(?:\+?\d[\s().-]*){7,}")
SENSITIVE_URL_VALUE = re.compile(
    r"(?:^|[?&])(token|access_token|session|sid|password|passwd|email|phone|user_id|order_id)=",
    re.IGNORECASE,
)
SECRET_ASSIGNMENT = re.compile(r"(?:token|access_token|session|sid|password|passwd|secret)\s*=", re.IGNORECASE)
DYNAMIC_EVENT_ID = re.compile(r"(?:^|[_.:-])(?:user|order|client|customer|lead)[_.:-]?\d{3,}(?:$|[_.:-])", re.IGNORECASE)
UUID_VALUE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", re.IGNORECASE)


def capability_registry():
    path = source_root() / "policies" / "v2-goal-capabilities.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _reject(code, message, **details):
    raise AdvisorError(code, message, details=details)


def _validate_name(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 255 or CONTROL_CHARACTER.search(value):
        _reject("GOAL_NAME_INVALID", "Goal name must be 1-255 visible characters.")
    if EMAIL.search(value) or PHONE.search(value) or SENSITIVE_URL_VALUE.search(value) or SECRET_ASSIGNMENT.search(value):
        _reject("GOAL_NAME_SENSITIVE", "Goal name must not contain personal data, secrets or per-user identifiers.")


def _validate_price(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        _reject("GOAL_DEFAULT_PRICE_INVALID", "Default goal value must be a finite non-negative number.")


def _validate_event(value):
    if not isinstance(value, str) or not EVENT_IDENTIFIER.fullmatch(value):
        _reject("GOAL_EVENT_INVALID", "JavaScript event must be a stable identifier of at most 128 characters.")
    if EMAIL.search(value) or PHONE.search(value) or DYNAMIC_EVENT_ID.search(value) or UUID_VALUE.search(value):
        _reject("GOAL_EVENT_SENSITIVE", "JavaScript event must not contain personal or per-user data.")


def _validate_url_condition(operator, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 2048 or CONTROL_CHARACTER.search(value):
        _reject("GOAL_URL_INVALID", "Page condition must contain a bounded visible URL or path.")
    if SENSITIVE_URL_VALUE.search(value):
        _reject("GOAL_URL_SENSITIVE", "Page condition must not contain secrets or user-specific identifiers.")
    normalized = value.strip().lower()
    if operator in {"contain", "start"} and normalized in {"/", ".", "http://", "https://"}:
        _reject("GOAL_URL_TOO_BROAD", "Page condition would match too much traffic.")


def validate_goal_candidate(operation, payload):
    """Validate a future goal candidate without creating a plan or touching the network."""
    registry = capability_registry()
    rule = registry["operations"].get(operation)
    if rule is None:
        _reject("V2_OPERATION_NOT_ALLOWED", "The requested v2 operation is not in the capability allowlist.", operation=operation)
    if not isinstance(payload, dict):
        _reject("GOAL_PAYLOAD_INVALID", "Goal candidate must be an object.")

    unknown = sorted(set(payload) - set(rule["allowedFields"]))
    if unknown:
        _reject("V2_FIELD_NOT_ALLOWED", "Goal candidate contains fields outside the allowlist.", fields=unknown)
    missing = sorted(set(rule["requiredFields"]) - set(payload))
    if missing:
        _reject("GOAL_REQUIRED_FIELD_MISSING", "Goal candidate is missing required fields.", fields=missing)

    if payload.get("type") != rule["goalType"]:
        _reject("GOAL_TYPE_MISMATCH", "Goal type does not match the selected capability.")
    _validate_name(payload.get("name"))

    if "id" in payload and (isinstance(payload["id"], bool) or not isinstance(payload["id"], int) or payload["id"] <= 0):
        _reject("GOAL_ID_INVALID", "Updated goal ID must be a positive integer.")
    if "default_price" in payload:
        _validate_price(payload["default_price"])
    if "is_favorite" in payload and not isinstance(payload["is_favorite"], bool):
        _reject("GOAL_FAVORITE_INVALID", "Favorite flag must be boolean.")
    if "status" in payload and payload["status"] != "Active":
        _reject("GOAL_STATUS_NOT_PRESERVABLE", "Stage 8 can only echo the live Active status during an update; status changes are forbidden.")

    conditions = payload.get("conditions")
    if not isinstance(conditions, list) or len(conditions) != 1 or not isinstance(conditions[0], dict):
        _reject("GOAL_CONDITIONS_INVALID", "Stage 1 permits exactly one explicit goal condition.")
    condition = conditions[0]
    unknown_condition = sorted(set(condition) - {"type", "url"})
    if unknown_condition:
        _reject("V2_FIELD_NOT_ALLOWED", "Goal condition contains fields outside the allowlist.", fields=unknown_condition)
    if set(condition) != {"type", "url"}:
        _reject("GOAL_CONDITIONS_INVALID", "Goal condition requires type and url fields.")
    if condition["type"] not in rule["conditionTypes"]:
        _reject("GOAL_CONDITION_TYPE_NOT_ALLOWED", "Condition type is outside the operation allowlist.")

    if rule["goalType"] == "action":
        _validate_event(condition["url"])
    else:
        _validate_url_condition(condition["type"], condition["url"])

    return {
        "valid": True,
        "operation": operation,
        "goalType": rule["goalType"],
        "networkEnabled": registry["networkEnabled"],
        "normalizedCandidate": deepcopy(payload),
    }
