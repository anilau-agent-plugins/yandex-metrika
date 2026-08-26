"""Business context assembled by the agent, not by asking the user for JSON."""

import json
from pathlib import Path
from urllib.parse import urlparse

from .artifacts import ArtifactStore
from .errors import AdvisorError
from .site import inspect_local, inspect_public

MODELS = {"lead-generation", "ecommerce", "content", "saas", "custom"}
PRIMARY_WORDS = {
    "purchase", "order", "payment", "paid", "lead", "request", "application", "form",
    "call", "signup", "subscription", "trial", "demo", "заказ", "оплат", "покуп",
    "заяв", "лид", "форм", "звон", "регистрац", "подпис", "демо",
}
FUNNEL_WORDS = {
    "view", "click", "cart", "basket", "checkout", "register", "start", "contact",
    "просмотр", "клик", "корзин", "оформлен", "начал", "контакт",
}


def suggest_goal_roles(goals_document):
    """Return deterministic proposals; never mark them as owner-confirmed."""
    suggestions = []
    for goal in goals_document.get("goals", []):
        name = str(goal.get("name") or "")
        folded = name.casefold()
        role = "supporting"
        reasons = []
        if any(word in folded for word in PRIMARY_WORDS):
            role = "primary"; reasons.append("name-matches-business-outcome")
        elif any(word in folded for word in FUNNEL_WORDS) or goal.get("type") in {"number", "visit_duration", "step"}:
            role = "funnel-step"; reasons.append("name-or-type-matches-intermediate-action")
        if goal.get("is_favorite"):
            reasons.append("favorite-goal")
            if role == "supporting": role = "primary"
        if goal.get("status") not in {None, "Active", "active"}: reasons.append("non-active-status")
        suggestions.append({"goalId": goal.get("id"), "name": name, "type": goal.get("type"), "status": goal.get("status"),
                            "suggestedRole": role, "reasons": reasons or ["no-strong-role-signal"], "confirmedByUser": False})
    order = {"primary": 0, "funnel-step": 1, "supporting": 2}
    suggestions.sort(key=lambda item: (order[item["suggestedRole"]], str(item["name"]).casefold(), int(item["goalId"] or 0)))
    return {"suggestions": suggestions, "requiresUserConfirmation": True,
            "warning": "Names and types are hints only. Do not use a goal for business recommendations until the owner confirms its role."}


def validate_goal_map(value):
    if value is None: return None
    if not isinstance(value, dict): raise AdvisorError("GOAL_MAP_INVALID", "goalMap must be an object.")
    primary = value.get("primaryGoalId")
    if primary is not None and (not isinstance(primary, int) or primary <= 0): raise AdvisorError("GOAL_MAP_INVALID", "primaryGoalId must be a positive integer or null.")
    funnel = value.get("funnelGoalIds", []); supporting = value.get("supportingGoalIds", [])
    for name, items in (("funnelGoalIds", funnel), ("supportingGoalIds", supporting)):
        if not isinstance(items, list) or any(not isinstance(item, int) or item <= 0 for item in items) or len(items) != len(set(items)):
            raise AdvisorError("GOAL_MAP_INVALID", f"{name} must contain unique positive integer IDs.")
    all_ids = ([primary] if primary else []) + funnel + supporting
    if len(all_ids) != len(set(all_ids)): raise AdvisorError("GOAL_MAP_INVALID", "Goal roles must not overlap.")
    confirmed = value.get("confirmedByUser") is True
    if confirmed and primary is None and not funnel and not supporting:
        raise AdvisorError("GOAL_MAP_INVALID", "A confirmed goalMap must contain at least one goal.")
    return {"primaryGoalId": primary, "funnelGoalIds": funnel, "supportingGoalIds": supporting, "confirmedByUser": confirmed}


def create_context(project_root, input_path, *, counter, profile, site_url=None):
    try: answers = json.loads(Path(input_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc: raise AdvisorError("CONTEXT_INPUT_INVALID", "Structured context input is invalid.") from exc
    model = answers.get("businessModel")
    if model not in MODELS: raise AdvisorError("BUSINESS_MODEL_INVALID", f"businessModel must be one of: {', '.join(sorted(MODELS))}.")
    outcomes = answers.get("outcomes")
    if not isinstance(outcomes, list) or not outcomes or not all(isinstance(item, str) and item.strip() for item in outcomes):
        raise AdvisorError("BUSINESS_OUTCOMES_REQUIRED", "At least one confirmed business outcome is required.")
    website = site_url or answers.get("website")
    if website and (urlparse(website).scheme != "https" or not urlparse(website).hostname): raise AdvisorError("SITE_URL_INVALID", "Website must be HTTPS.")
    local = inspect_local(project_root, counter=counter)
    public = None
    if website:
        try: public = inspect_public(website, counter=counter)
        except Exception as exc: public = {"mode": "public", "url": website, "error": type(exc).__name__, "limitations": ["Public inspection did not complete."]}
    goal_map = validate_goal_map(answers.get("goalMap"))
    document = {"project": {"name": Path(project_root).resolve().name}, "profileId": profile, "counterId": int(counter),
                "website": website, "business": {"model": model, "outcomes": outcomes, "timezone": answers.get("timezone"),
                "currency": answers.get("currency"), "confirmedByUser": bool(answers.get("confirmedByUser")), "goalMap": goal_map},
                "evidence": {"localSite": local, "publicSite": public},
                "limitations": ["Business facts are owner-confirmed unless supported by project or provider evidence."]}
    return ArtifactStore(project_root).write("project-profile", document)
