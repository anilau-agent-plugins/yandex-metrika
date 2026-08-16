"""Evidence-first read-only baseline audit."""

from datetime import date, timedelta

from .artifacts import ArtifactStore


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


def baseline(api, project_root, *, profile, counter, context_artifact=None, today=None):
    period = default_period(today)
    settings = api.settings(counter, profile); goals = api.goals(counter, profile)
    traffic = api.report(counter, **period["current"], profile=profile, preset="traffic", limit=100)
    context = ArtifactStore.read(context_artifact, "project-profile") if context_artifact else None
    site_evidence = context.get("evidence") if context else None
    facts, issues = completeness(settings, goals, traffic, site_evidence)
    recommendations = []
    if any(item["code"] == "NO_GOALS" for item in issues): recommendations.append("Confirm the business conversion and prepare a version 2 goal plan.")
    if any(item["code"] == "TAG_NOT_CONFIRMED" for item in issues): recommendations.append("Verify the production tag and consent behavior before interpreting performance.")
    if not recommendations: recommendations.append("Use the adaptive report to identify the largest evidence-backed opportunity.")
    document = {"profileId": profile, "counterId": int(counter), "period": period, "providerEvidence": {"settings": settings, "goals": goals, "traffic": traffic},
                "projectEvidenceRef": context_artifact, "findings": {"confirmedFacts": facts, "issues": issues, "assumptions": [], "ownerConfirmations": context.get("business") if context else None},
                "recommendations": recommendations[:3], "completeness": "complete" if not issues else "partial",
                "limitations": ["A baseline describes measurement readiness; it does not prove causes or business profitability."]}
    store = ArtifactStore(project_root)
    result = store.write("baseline-snapshot", document)
    journal = store.write("journal-entry", {"operation": "audit baseline", "profileId": profile, "counterId": int(counter),
                          "result": document["completeness"], "artifactRef": result["path"]})
    result["journalPath"] = journal["path"]
    return result
