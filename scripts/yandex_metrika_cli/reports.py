"""Adaptive business reports and compatible-period comparisons."""

from datetime import date

from .artifacts import ArtifactStore
from .audit import default_period
from .errors import AdvisorError

CORE = ["ym:s:visits", "ym:s:users", "ym:s:pageviews", "ym:s:bounceRate", "ym:s:pageDepth", "ym:s:avgVisitDurationSeconds"]
PANELS = [
    ("executive", None, CORE),
    ("acquisition", ["ym:s:lastTrafficSource"], ["ym:s:visits", "ym:s:users", "ym:s:bounceRate"]),
    ("landing-pages", ["ym:s:startURL"], ["ym:s:visits", "ym:s:users", "ym:s:bounceRate"]),
    ("devices", ["ym:s:deviceCategory"], ["ym:s:visits", "ym:s:users", "ym:s:bounceRate"]),
    ("geography", ["ym:s:regionCountry"], ["ym:s:visits", "ym:s:users"]),
    ("new-returning", ["ym:s:isNewUser"], ["ym:s:visits", "ym:s:users"]),
]


def numeric_delta(current, previous):
    result = []
    for index, value in enumerate(current or []):
        old = previous[index] if index < len(previous or []) else None
        if isinstance(value, (int, float)) and isinstance(old, (int, float)):
            result.append({"current": value, "previous": old, "absoluteChange": value - old,
                           "relativeChangePercent": None if old == 0 else ((value - old) / abs(old)) * 100})
        else: result.append({"current": value, "previous": old, "absoluteChange": None, "relativeChangePercent": None})
    return result


def create_report(api, project_root, *, profile, counter, context_artifact, date1=None, date2=None):
    context = ArtifactStore.read(context_artifact, "project-profile")
    if int(context["counterId"]) != int(counter) or context["profileId"] != profile: raise AdvisorError("CONTEXT_BINDING_MISMATCH", "Context belongs to a different profile or counter.")
    periods = default_period(date.fromisoformat(date2) + __import__('datetime').timedelta(days=1) if date2 else None)
    if date1 and date2:
        start = date.fromisoformat(date1); end = date.fromisoformat(date2); length = (end - start).days + 1
        previous_end = start - __import__('datetime').timedelta(days=1); previous_start = previous_end - __import__('datetime').timedelta(days=length - 1)
        periods = {"current": {"date1": date1, "date2": date2}, "previous": {"date1": previous_start.isoformat(), "date2": previous_end.isoformat()}, "excludesCurrentDay": date2 < date.today().isoformat()}
    panels = []
    for name, dimensions, metrics in PANELS:
        current = api.report(counter, **periods["current"], profile=profile, metrics=metrics, dimensions=dimensions, limit=100)
        previous = api.report(counter, **periods["previous"], profile=profile, metrics=metrics, dimensions=dimensions, limit=100)
        panels.append({"name": name, "metrics": metrics, "dimensions": dimensions or [], "current": current, "previous": previous,
                       "totalComparison": numeric_delta(current.get("totals"), previous.get("totals"))})
    goals = api.goals(counter, profile).get("goals", [])
    favorite = [item for item in goals if item.get("is_favorite")][:3] or goals[:3]
    if favorite:
        metrics = []
        for goal in favorite: metrics.extend([f"ym:s:goal{goal['id']}reaches", f"ym:s:goal{goal['id']}conversionRate"])
        current = api.report(counter, **periods["current"], profile=profile, metrics=metrics)
        previous = api.report(counter, **periods["previous"], profile=profile, metrics=metrics)
        panels.append({"name": "business-goals", "goals": [{"id": item.get("id"), "name": item.get("name")} for item in favorite], "metrics": metrics,
                       "dimensions": [], "current": current, "previous": previous, "totalComparison": numeric_delta(current.get("totals"), previous.get("totals"))})
    if context["business"]["model"] == "ecommerce":
        current = api.report(counter, **periods["current"], profile=profile, preset="ecom_funnel")
        previous = api.report(counter, **periods["previous"], profile=profile, preset="ecom_funnel")
        panels.append({"name": "ecommerce-funnel", "preset": "ecom_funnel", "current": current, "previous": previous,
                       "totalComparison": numeric_delta(current.get("totals"), previous.get("totals"))})
    visits = next((item for item in panels if item["name"] == "executive"), {})
    comparisons = visits.get("totalComparison", [])
    notable = [item for item in comparisons if item.get("relativeChangePercent") is not None and abs(item["relativeChangePercent"]) >= 20]
    actions = ["Investigate the largest material change by source and landing page using the same period and attribution model."] if notable else ["Keep the current baseline and compare again after another complete period."]
    document = {"profileId": profile, "counterId": int(counter), "contextRef": context_artifact, "businessModel": context["business"]["model"], "periods": periods,
                "panels": panels, "summary": {"whatHappened": "Material changes are listed only where comparable numeric totals exist.",
                "whatCanBeClaimed": "The report describes associations in Metrica data; it does not establish causality.", "priorityActions": actions[:3]},
                "limitations": ["Small samples and incomplete provider data can make percentage changes unstable.", "Attribution must remain consistent between compared periods."]}
    store = ArtifactStore(project_root)
    result = store.write("business-report", document)
    journal = store.write("journal-entry", {"operation": "report create", "profileId": profile, "counterId": int(counter),
                          "result": "complete", "artifactRef": result["path"]})
    result["journalPath"] = journal["path"]
    return result


def compare_reports(first_path, second_path):
    first = ArtifactStore.read(first_path, "business-report"); second = ArtifactStore.read(second_path, "business-report")
    keys = ("profileId", "counterId", "businessModel")
    incompatible = [key for key in keys if first.get(key) != second.get(key)]
    if incompatible: raise AdvisorError("REPORTS_NOT_COMPARABLE", "Reports use incompatible definitions.", details={"fields": incompatible})
    return {"compatible": True, "firstSha256": first["contentSha256"], "secondSha256": second["contentSha256"],
            "firstPeriod": first["periods"]["current"], "secondPeriod": second["periods"]["current"],
            "note": "Use panel totals and sample sizes; this compatibility check does not infer causality."}
