"""Adaptive reports with normalized evidence and conservative recommendations."""

from datetime import date, timedelta
from pathlib import Path

from .artifacts import ArtifactStore
from .audit import default_period
from .errors import AdvisorError
from .recommendations import build_recommendations, normalize_panel

CORE = ["ym:s:visits", "ym:s:users", "ym:s:pageviews", "ym:s:bounceRate", "ym:s:pageDepth", "ym:s:avgVisitDurationSeconds"]
COMMON_PANELS = [
    ("executive", None, None, CORE),
    ("acquisition", None, ["ym:s:lastTrafficSource"], ["ym:s:visits", "ym:s:users", "ym:s:bounceRate"]),
    ("landing-pages", None, ["ym:s:startURL"], ["ym:s:visits", "ym:s:users", "ym:s:bounceRate"]),
    ("devices", None, ["ym:s:deviceCategory"], ["ym:s:visits", "ym:s:users", "ym:s:bounceRate"]),
    ("geography", None, ["ym:s:regionCountry"], ["ym:s:visits", "ym:s:users"]),
    ("new-returning", None, ["ym:s:isNewUser"], ["ym:s:visits", "ym:s:users"]),
]


def report_periods(date1=None, date2=None):
    if not (date1 and date2): return default_period()
    start, end = date.fromisoformat(date1), date.fromisoformat(date2)
    if end < start: raise AdvisorError("REPORT_PERIOD_INVALID", "date2 must not be earlier than date1.")
    length = (end - start).days + 1
    previous_end = start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=length - 1)
    return {"current": {"date1": date1, "date2": date2}, "previous": {"date1": previous_start.isoformat(), "date2": previous_end.isoformat()},
            "excludesCurrentDay": date2 < date.today().isoformat()}


def fetch_panel(api, counter, profile, periods, name, *, metrics=None, dimensions=None, preset=None,
                attribution="lastsign", currency=None, optional=False):
    options = {"profile": profile, "limit": 100, "attribution": attribution}
    if currency: options["currency"] = currency
    if preset: options["preset"] = preset
    else:
        options["metrics"] = metrics
        if dimensions: options["dimensions"] = dimensions
    try:
        current = api.report(counter, **periods["current"], **options)
        previous = api.report(counter, **periods["previous"], **options)
        return normalize_panel(name, current, previous, metrics, dimensions, preset=preset)
    except Exception as exc:
        if not optional: raise
        error = {"code": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
        return normalize_panel(name, {}, {}, metrics, dimensions, preset=preset, availability="unavailable", error=error)


def _confirmed_goal_map(context):
    goal_map = context.get("business", {}).get("goalMap") or {}
    return goal_map if goal_map.get("confirmedByUser") is True else {}


def _goal_metrics(goal_id):
    return ["ym:s:visits", f"ym:s:goal{goal_id}reaches", f"ym:s:goal{goal_id}conversionRate"]


def model_panels(api, counter, profile, periods, context):
    business = context.get("business", {}); model = business.get("model", "custom")
    goal_map = _confirmed_goal_map(context); primary = goal_map.get("primaryGoalId"); currency = business.get("currency")
    panels = []
    if primary:
        for suffix, dimension in (("overall", None), ("sources", ["ym:s:lastTrafficSource"]),
                                  ("landing-pages", ["ym:s:startURL"]), ("devices", ["ym:s:deviceCategory"])):
            panels.append(fetch_panel(api, counter, profile, periods, f"primary-goal-{suffix}", metrics=_goal_metrics(primary), dimensions=dimension, optional=True))
    if model == "ecommerce":
        for name, preset in (("ecommerce-funnel", "ecom_funnel"), ("ecommerce-purchase", "purchase"), ("ecommerce-top-products", "top_products")):
            panels.append(fetch_panel(api, counter, profile, periods, name, preset=preset, currency=currency, optional=True))
    elif model == "content":
        panels.append(fetch_panel(api, counter, profile, periods, "content-entrance", preset="content_entrance", optional=True))
        panels.append(fetch_panel(api, counter, profile, periods, "content-popular", preset="popular", optional=True))
    elif model == "saas" and goal_map.get("funnelGoalIds"):
        ordered = list(goal_map["funnelGoalIds"])
        if primary and primary not in ordered: ordered.append(primary)
        metrics = ["ym:s:visits"]
        for goal_id in ordered: metrics.extend([f"ym:s:goal{goal_id}reaches", f"ym:s:goal{goal_id}conversionRate"])
        panel = fetch_panel(api, counter, profile, periods, "saas-confirmed-funnel", metrics=metrics, optional=True)
        panel["goalOrder"] = ordered; panels.append(panel)
    if currency and (primary or model == "ecommerce"):
        panels.append(fetch_panel(api, counter, profile, periods, "economics", preset="expenses", currency=currency, optional=True))
    return panels


def bind_baseline(path, profile, counter, context):
    if not path: return None
    baseline = ArtifactStore.read(path, "baseline-snapshot"); mismatches = []
    if baseline.get("profileId") != profile: mismatches.append("profileId")
    if int(baseline.get("counterId", 0)) != int(counter): mismatches.append("counterId")
    context_sha = baseline.get("projectEvidenceSha256")
    context_ref = baseline.get("projectEvidenceRef")
    if context_sha:
        if context_sha != context.get("contentSha256"): mismatches.append("contextSha256")
    elif context_ref:
        try:
            candidate = Path(context_ref)
            if not candidate.is_absolute(): candidate = Path(path).parent.parent / "project-profiles" / candidate
            if ArtifactStore.read(candidate, "project-profile").get("contentSha256") != context.get("contentSha256"): mismatches.append("contextSha256")
        except AdvisorError: mismatches.append("contextSha256")
    else: mismatches.append("contextSha256")
    if mismatches:
        raise AdvisorError("BASELINE_BINDING_MISMATCH", "Baseline belongs to different report definitions.", details={"fields": sorted(set(mismatches))})
    return baseline


def create_report(api, project_root, *, profile, counter, context_artifact, date1=None, date2=None, baseline_artifact=None):
    context = ArtifactStore.read(context_artifact, "project-profile")
    if int(context["counterId"]) != int(counter) or context["profileId"] != profile:
        raise AdvisorError("CONTEXT_BINDING_MISMATCH", "Context belongs to a different profile or counter.")
    baseline = bind_baseline(baseline_artifact, profile, counter, context); periods = report_periods(date1, date2)
    panels = [fetch_panel(api, counter, profile, periods, name, preset=preset, dimensions=dimensions, metrics=metrics)
              for name, preset, dimensions, metrics in COMMON_PANELS]
    panels.extend(model_panels(api, counter, profile, periods, context))
    advisory = build_recommendations(panels, context, baseline); count = advisory["reliableActionCount"]
    summary = {"whatHappened": f"Found {count} reliable priority action(s) under the conservative policy." if count else "No reliable priority action passed the conservative evidence thresholds.",
               "whatCanBeClaimed": "The report identifies measured associations, not causes or guaranteed business effects.",
               "priorityActions": [item["action"] for item in advisory["recommendations"]]}
    definitions = {"attribution": "lastsign", "currency": context["business"].get("currency"),
                   "durationDays": (date.fromisoformat(periods["current"]["date2"]) - date.fromisoformat(periods["current"]["date1"])).days + 1,
                   "completedDaysOnly": periods["excludesCurrentDay"]}
    document = {"profileId": profile, "counterId": int(counter), "contextRef": Path(context_artifact).name, "contextSha256": context["contentSha256"],
                "baselineRef": Path(baseline_artifact).name if baseline_artifact is not None else None, "baselineSha256": baseline.get("contentSha256") if baseline else None,
                "businessModel": context["business"]["model"], "periods": periods, "comparisonDefinitions": definitions,
                "panels": panels, "summary": summary,
                "limitations": ["Small samples, sampling, lag and limited disclosure can hide low-frequency segments.",
                                "CPA, ROI and cost ratios reflect transmitted data and do not prove accounting profitability."],
                **{key: advisory[key] for key in ("recommendationPolicy", "dataQuality", "signals", "recommendations", "observations", "dataGaps")}}
    store = ArtifactStore(project_root); result = store.write("business-report", document)
    journal = store.write("journal-entry", {"operation": "report create", "profileId": profile, "counterId": int(counter), "result": "complete", "artifactRef": Path(result["path"]).name})
    result["journalPath"] = journal["path"]
    return result


def compare_reports(first_path, second_path):
    first = ArtifactStore.read(first_path, "business-report"); second = ArtifactStore.read(second_path, "business-report")
    fields = ("profileId", "counterId", "businessModel", "contextSha256", "comparisonDefinitions")
    incompatible = [key for key in fields if first.get(key) != second.get(key)]
    if incompatible: raise AdvisorError("REPORTS_NOT_COMPARABLE", "Reports use incompatible definitions.", details={"fields": incompatible})
    return {"compatible": True, "firstSha256": first["contentSha256"], "secondSha256": second["contentSha256"],
            "firstPeriod": first["periods"]["current"], "secondPeriod": second["periods"]["current"],
            "note": "Use normalized evidence and sample quality; this compatibility check does not infer causality."}
