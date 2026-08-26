"""Evidence-first read-only baseline audit."""

from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from .artifacts import ArtifactStore
from .recommendations import build_measurement_guidance


def default_period(today=None, days=30):
    current = today or date.today(); end = current - timedelta(days=1); start = end - timedelta(days=days - 1)
    previous_end = start - timedelta(days=1); previous_start = previous_end - timedelta(days=days - 1)
    return {"current": {"date1": start.isoformat(), "date2": end.isoformat()}, "previous": {"date1": previous_start.isoformat(), "date2": previous_end.isoformat()}, "excludesCurrentDay": True}


def completeness(settings, goals, traffic, site_evidence):
    issues = []; facts = []
    counter = settings.get("counter", {})
    if counter: facts.append("Counter settings are readable.")
    else: issues.append({"severity": "high", "code": "COUNTER_SETTINGS_MISSING", "message": "Counter settings were not returned."})
    goal_list = goals.get("goals", [])
    if goal_list: facts.append(f"{len(goal_list)} goals are visible.")
    else: issues.append({"severity": "high", "code": "NO_GOALS", "message": "No configured goals were found; business conversions cannot be evaluated."})
    totals = traffic.get("totals", [])
    if totals and totals[0] > 0: facts.append("The selected period contains sessions.")
    else: issues.append({"severity": "high", "code": "NO_TRAFFIC", "message": "No sessions were returned for the selected period."})
    local_findings = ((site_evidence or {}).get("localSite") or {}).get("findings", [])
    public_signal = ((site_evidence or {}).get("publicSite") or {}).get("tagSignal")
    if local_findings or public_signal: facts.append("A tag installation signal was found in the project or returned HTML.")
    else: issues.append({"severity": "medium", "code": "TAG_NOT_CONFIRMED", "message": "Tag installation was not confirmed by the bounded inspection."})
    return facts, issues


def _host(value):
    text = str(value or "").strip().lower()
    if not text: return None
    parsed = urlparse(text if "://" in text else "https://" + text)
    return (parsed.hostname or "").removeprefix("www.") or None


def assess_configuration(settings, goals, context):
    counter = settings.get("counter", {}) if isinstance(settings, dict) else {}
    goal_list = goals.get("goals", []) if isinstance(goals, dict) else []
    business = (context or {}).get("business", {})
    goal_map = business.get("goalMap") or {}
    issues = []; checks = []
    expected_site = _host((context or {}).get("website"))
    actual_site = _host((counter.get("site2") or {}).get("site") or counter.get("site"))
    if expected_site and actual_site:
        status = "match" if expected_site == actual_site else "mismatch"
        checks.append({"setting": "site", "status": status, "expected": expected_site, "actual": actual_site})
        if status == "mismatch": issues.append({"severity": "high", "code": "COUNTER_SITE_MISMATCH", "message": "The counter site differs from the owner-confirmed project website.", "evidence": {"expected": expected_site, "actual": actual_site}})
    else: checks.append({"setting": "site", "status": "not-confirmed"})
    expected_timezone = business.get("timezone"); actual_timezone = counter.get("time_zone_name")
    if expected_timezone and actual_timezone:
        status = "match" if expected_timezone == actual_timezone else "mismatch"
        checks.append({"setting": "time_zone_name", "status": status, "expected": expected_timezone, "actual": actual_timezone})
        if status == "mismatch": issues.append({"severity": "medium", "code": "COUNTER_TIMEZONE_MISMATCH", "message": "The counter timezone differs from the owner-confirmed business timezone.", "evidence": {"expected": expected_timezone, "actual": actual_timezone}})
    else: checks.append({"setting": "time_zone_name", "status": "not-confirmed"})
    for field in ("filter_robots", "autogoals_enabled"):
        value = counter.get(field)
        checks.append({"setting": field, "status": "observed" if value is not None else "not-returned", "value": value})
    primary_id = goal_map.get("primaryGoalId") if goal_map.get("confirmedByUser") is True else None
    primary = next((item for item in goal_list if item.get("id") == primary_id), None) if primary_id else None
    if primary_id and not primary:
        issues.append({"severity": "high", "code": "PRIMARY_GOAL_MISSING", "message": "The owner-confirmed primary goal is absent from the current counter.", "evidence": {"goalId": primary_id}})
    if primary:
        if primary.get("type") not in {"action", "url"}:
            issues.append({"severity": "medium", "code": "PRIMARY_GOAL_TYPE_NOT_EDITABLE", "message": "The primary goal type is outside the protected v2 goal-change capability.", "evidence": {"goalId": primary_id, "type": primary.get("type")}})
        if primary.get("status") not in {None, "active", "Active"}:
            issues.append({"severity": "high", "code": "PRIMARY_GOAL_INACTIVE", "message": "The primary goal is not active in the provider response.", "evidence": {"goalId": primary_id, "status": primary.get("status")}})
        conditions = primary.get("conditions") or []
        if primary.get("type") == "url" and any(item.get("type") in {"contain", "start"} and str(item.get("url") or "").strip() in {"", "/"} for item in conditions if isinstance(item, dict)):
            issues.append({"severity": "high", "code": "PRIMARY_GOAL_URL_TOO_BROAD", "message": "The primary URL goal condition can match almost the whole site.", "evidence": {"goalId": primary_id, "conditions": conditions}})
        if primary.get("type") == "action" and conditions:
            event = str(conditions[0].get("url") or "")
            local_site = (((context or {}).get("evidence") or {}).get("localSite") or {})
            site_events = set(local_site.get("literalReachGoalEvents", []))
            configured_events = set(local_site.get("configuredGoalEvents", []))
            if event and event not in site_events:
                if event in configured_events:
                    issues.append({"severity": "medium", "code": "PRIMARY_GOAL_SERVER_SIDE_DELIVERY_NOT_CONFIRMED", "message": "The primary event is configured for server-side delivery, but the bounded project scan cannot prove that production uploads complete successfully.", "evidence": {"goalId": primary_id, "eventName": event, "integrationMode": "server-side-config-reference"}})
                else:
                    issues.append({"severity": "medium", "code": "PRIMARY_GOAL_EVENT_NOT_CONFIRMED", "message": "The primary JavaScript event was not found as a literal reachGoal call or configured server-side target in the bounded project scan.", "evidence": {"goalId": primary_id, "eventName": event}})
    signatures = {}
    for item in goal_list:
        signature = (item.get("type"), tuple(sorted((str(condition.get("type")), str(condition.get("url"))) for condition in item.get("conditions") or [] if isinstance(condition, dict))))
        if signature[1]: signatures.setdefault(signature, []).append(item.get("id"))
    duplicates = [sorted(ids) for ids in signatures.values() if len(ids) > 1]
    if duplicates: issues.append({"severity": "medium", "code": "DUPLICATE_GOAL_DEFINITIONS", "message": "Several goals use the same type and condition, which can fragment interpretation.", "evidence": {"goalIdGroups": sorted(duplicates)}})
    return {"checks": checks, "issues": issues}


def baseline(api, project_root, *, profile, counter, context_artifact=None, today=None):
    period = default_period(today)
    settings = api.settings(counter, profile); goals = api.goals(counter, profile)
    traffic = api.report(counter, **period["current"], profile=profile, preset="traffic", limit=100)
    context = ArtifactStore.read(context_artifact, "project-profile") if context_artifact else None
    site_evidence = context.get("evidence") if context else None
    facts, issues = completeness(settings, goals, traffic, site_evidence)
    assessment = assess_configuration(settings, goals, context)
    issues.extend(assessment["issues"])
    recommendations = []
    if any(item["code"] == "NO_GOALS" for item in issues): recommendations.append("Confirm the business conversion and prepare a version 2 goal plan.")
    if any(item["code"] == "TAG_NOT_CONFIRMED" for item in issues): recommendations.append("Verify the production tag and consent behavior before interpreting performance.")
    if not recommendations: recommendations.append("Use the adaptive report to identify the largest evidence-backed opportunity.")
    document = {"profileId": profile, "counterId": int(counter), "period": period, "providerEvidence": {"settings": settings, "goals": goals, "traffic": traffic}, "configurationAssessment": assessment,
                "projectEvidenceRef": Path(context_artifact).name if context_artifact is not None else None,
                "projectEvidenceSha256": context.get("contentSha256") if context else None,
                "findings": {"confirmedFacts": facts, "issues": issues, "assumptions": [], "ownerConfirmations": context.get("business") if context else None},
                "recommendations": recommendations[:3], "completeness": "complete" if not issues else "partial",
                "limitations": ["A baseline describes measurement readiness; it does not prove causes or business profitability."]}
    document["actionGuidance"] = build_measurement_guidance(document, context or {})
    store = ArtifactStore(project_root)
    result = store.write("baseline-snapshot", document)
    journal = store.write("journal-entry", {"operation": "audit baseline", "profileId": profile, "counterId": int(counter),
                          "result": document["completeness"], "artifactRef": Path(result["path"]).name})
    result["journalPath"] = journal["path"]
    return result
