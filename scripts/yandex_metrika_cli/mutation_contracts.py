"""Closed registry for the first four Yandex Metrica goal mutations."""

from dataclasses import dataclass

from .api import counter_id, goal_id
from .errors import AdvisorError
from .goal_policy import validate_goal_candidate


@dataclass(frozen=True)
class MutationCapability:
    operation: str
    method: str
    path_template: str
    resource_mode: str

    def path(self, counter, resource_id=None):
        values = {"counterId": counter_id(counter)}
        if "{goalId}" in self.path_template:
            values["goalId"] = goal_id(resource_id)
        return self.path_template.format(**values)


CAPABILITIES = {
    "goal.create.action": MutationCapability("goal.create.action", "POST", "/management/v1/counter/{counterId}/goals", "create"),
    "goal.create.url": MutationCapability("goal.create.url", "POST", "/management/v1/counter/{counterId}/goals", "create"),
    "goal.update.action": MutationCapability("goal.update.action", "PUT", "/management/v1/counter/{counterId}/goal/{goalId}", "update"),
    "goal.update.url": MutationCapability("goal.update.url", "PUT", "/management/v1/counter/{counterId}/goal/{goalId}", "update"),
}

# Stage 8 intentionally exercised one owner-confirmed live mutation. The
# remaining operations are contract- and fake-provider-tested but must not be
# presented as live-verified until each receives its own controlled smoke.
LIVE_VERIFIED_OPERATIONS = frozenset({"goal.update.action"})


def live_compatibility_status():
    verified = sorted(LIVE_VERIFIED_OPERATIONS)
    unverified = sorted(set(CAPABILITIES) - LIVE_VERIFIED_OPERATIONS)
    return {
        "verifiedOperations": verified,
        "unverifiedOperations": unverified,
        "allOperationsVerified": not unverified,
        "evidence": "controlled-live-mutation-and-independent-readback-2026-08-26",
    }


def capability(operation):
    result = CAPABILITIES.get(operation)
    if result is None:
        raise AdvisorError("CAPABILITY_NOT_AVAILABLE", "The plan operation is outside the stage 5 mutation registry.")
    return result


def request_body(operation, candidate):
    registered = capability(operation)
    normalized = validate_goal_candidate(operation, candidate)["normalizedCandidate"]
    if registered.resource_mode == "create" and "id" in normalized:
        raise AdvisorError("PLAN_RESOURCE_MISMATCH", "A create request cannot contain an existing goal ID.")
    provider_goal = dict(normalized)
    if "is_favorite" in provider_goal:
        # Live Management API accepts the documented 0/1 representation here,
        # while the local contract remains a strict boolean.
        provider_goal["is_favorite"] = int(provider_goal["is_favorite"])
    return {"goal": provider_goal}
