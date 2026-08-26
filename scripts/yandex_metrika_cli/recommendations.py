"""Deterministic, evidence-bound recommendation engine."""

import hashlib
import json

POLICY = "conservative-v1"
MIN_SEGMENT_VISITS = 100
MIN_SEGMENT_SHARE = 0.05
MIN_TRAFFIC_ABSOLUTE = 50
MIN_RELATIVE_CHANGE = 20.0
MIN_CONVERSION_REACHES = 10
MIN_CONVERSION_PP = 1.0


def metric_value(metrics, values, name):
    try: return values[metrics.index(name)]
    except (ValueError, IndexError): return None


def find_metric(metrics, suffix=None, contains=None):
    for name in metrics:
        if suffix and name.endswith(suffix): return name
        if contains and contains in name: return name
    return None


def relative(current, previous):
    if not isinstance(current, (int, float)) or not isinstance(previous, (int, float)) or previous == 0: return None
    return ((current - previous) / abs(previous)) * 100


def response_quality(response):
    if not isinstance(response, dict): return {"level": "blocked", "reasons": ["response-missing"]}
    reasons = []
    returned_rows = len(response.get("data", [])) if isinstance(response.get("data"), list) else 0
    total_rows = response.get("total_rows")
    row_completeness = (returned_rows / total_rows) if isinstance(total_rows, int) and total_rows > 0 else None
    share = response.get("sample_share", 1.0)
    if response.get("sampled"): reasons.append("sampled-data")
    if isinstance(share, (int, float)) and share < 0.9: reasons.append("sample-share-below-90-percent")
    lag = response.get("data_lag", 0)
    if isinstance(lag, (int, float)) and lag > 86400: reasons.append("data-lag-over-24-hours")
    if response.get("contains_sensitive_data"): reasons.append("limited-disclosure-possible")
    if not isinstance(response.get("totals"), list): reasons.append("totals-missing")
    if row_completeness is not None and row_completeness < 1: reasons.append("rows-truncated-or-incomplete")
    if "sampled-data" in reasons or "sample-share-below-90-percent" in reasons or "totals-missing" in reasons:
        level = "low"
    elif reasons: level = "medium"
    else: level = "high"
    return {"level": level, "reasons": reasons or ["full-compatible-provider-response"],
            "sampled": bool(response.get("sampled")), "sampleShare": share,
            "sampleSize": response.get("sample_size"), "sampleSpace": response.get("sample_space"),
            "dataLagSeconds": lag, "containsSensitiveData": bool(response.get("contains_sensitive_data")),
            "totalRows": total_rows, "returnedRows": returned_rows, "rowCompleteness": row_completeness,
            "totalRowsRounded": bool(response.get("total_rows_rounded"))}


def merge_quality(current, previous):
    items = [response_quality(current), response_quality(previous)]
    order = {"high": 0, "medium": 1, "low": 2, "blocked": 3}
    level = max((item["level"] for item in items), key=lambda value: order[value])
    return {"level": level, "reasons": sorted(set(reason for item in items for reason in item["reasons"])),
            "current": items[0], "previous": items[1]}


def dimension_key(dimensions):
    values = []
    for item in dimensions or []:
        if isinstance(item, dict): value = item.get("name", item.get("id", item.get("value", "undefined")))
        else: value = item
        values.append(str(value))
    return " / ".join(values) if values else "all"


def normalize_panel(name, current, previous, declared_metrics=None, declared_dimensions=None, *, preset=None, availability="ready", error=None):
    current_query = current.get("query", {}) if isinstance(current, dict) else {}
    previous_query = previous.get("query", {}) if isinstance(previous, dict) else {}
    def names(value, fallback):
        value = value or fallback or []
        return [item.strip() for item in value.split(",")] if isinstance(value, str) else list(value)
    metrics = names(current_query.get("metrics"), declared_metrics)
    dimensions = names(current_query.get("dimensions"), declared_dimensions)
    previous_metrics = names(previous_query.get("metrics"), declared_metrics)
    compatible = metrics == previous_metrics and current_query.get("attribution") == previous_query.get("attribution") and current_query.get("currency") == previous_query.get("currency")
    previous_rows = {dimension_key(row.get("dimensions")): row for row in (previous.get("data", []) if isinstance(previous, dict) else [])}
    rows = []
    for row in current.get("data", []) if isinstance(current, dict) else []:
        entity = dimension_key(row.get("dimensions")); old = previous_rows.get(entity, {})
        current_values = row.get("metrics", []); previous_values = old.get("metrics", [])
        comparisons = {}
        for index, metric in enumerate(metrics):
            value = current_values[index] if index < len(current_values) else None
            prior = previous_values[index] if index < len(previous_values) else None
            comparisons[metric] = {"current": value, "previous": prior,
                                   "absoluteChange": value - prior if isinstance(value, (int, float)) and isinstance(prior, (int, float)) else None,
                                   "relativeChangePercent": relative(value, prior)}
        rows.append({"entity": entity, "dimensions": row.get("dimensions", []), "metrics": comparisons})
    totals = {}
    current_totals = current.get("totals", []) if isinstance(current, dict) else []
    previous_totals = previous.get("totals", []) if isinstance(previous, dict) else []
    for index, metric in enumerate(metrics):
        value = current_totals[index] if index < len(current_totals) else None
        prior = previous_totals[index] if index < len(previous_totals) else None
        totals[metric] = {"current": value, "previous": prior,
                          "absoluteChange": value - prior if isinstance(value, (int, float)) and isinstance(prior, (int, float)) else None,
                          "relativeChangePercent": relative(value, prior)}
    return {"name": name, "preset": preset, "metrics": metrics, "dimensions": dimensions, "availability": availability,
            "error": error, "compatible": compatible, "quality": merge_quality(current, previous), "totals": totals, "rows": rows,
            "current": current, "previous": previous}


def evidence(panel, metric, entity="all"):
    values = panel["totals"].get(metric) if entity == "all" else next((row["metrics"].get(metric) for row in panel["rows"] if row["entity"] == entity), None)
    return {"panel": panel["name"], "entity": entity, "metric": metric, "values": values}


def signal_id(code, panel, entity):
    digest = hashlib.sha256(json.dumps([code, panel, entity], ensure_ascii=False).encode()).hexdigest()[:10]
    return f"{code}-{digest}"


def make_signal(code, panel, entity, category, priority, confidence, observation, meaning, action, verification, guardrails, evidence_items, *, eligible=True, magnitude=0):
    return {"id": signal_id(code, panel, entity), "code": code, "category": category, "priority": priority,
            "confidence": confidence, "observation": observation, "businessMeaning": meaning, "action": action,
            "verification": verification, "guardrails": guardrails, "evidence": evidence_items,
            "eligibleForRecommendation": eligible, "magnitude": magnitude}


def measurement_signals(baseline):
    signals = []
    if not baseline: return signals
    for issue in baseline.get("findings", {}).get("issues", []):
        severity = issue.get("severity", "medium"); code = issue.get("code", "MEASUREMENT_ISSUE")
        signals.append(make_signal(code, "baseline", "counter", "measurement", "P1" if severity == "high" else "P2", "high", issue.get("message", code),
            "Reliable business recommendations require trustworthy measurement.",
            {"type": "fix-measurement", "target": code},
            {"method": "Run a new baseline after the correction and require the issue to disappear."},
            ["Do not interpret downstream performance until the measurement issue is resolved."],
            [{"panel": "baseline", "entity": "counter", "metric": code, "values": {"severity": severity, "details": issue.get("evidence")}}], magnitude=100))
    return signals


MEASUREMENT_CAPABILITIES = {
    "NO_GOALS": ("applicable", "goal.create.action-or-url", "Confirm whether the business result is a JavaScript event or a unique success page."),
    "PRIMARY_GOAL_URL_TOO_BROAD": ("applicable", "goal.update.url", "Confirm the narrow success-page condition that represents only the business result."),
    "COUNTER_SITE_MISMATCH": ("recommendation_only", None, "Review the confirmed canonical site; protected counter-setting apply is planned for 2.1.0."),
    "COUNTER_TIMEZONE_MISMATCH": ("recommendation_only", None, "Confirm which timezone defines the business day; protected counter-setting apply is planned for 2.1.0."),
    "PRIMARY_GOAL_EVENT_NOT_CONFIRMED": ("recommendation_only", None, "Inspect runtime or GTM and confirm that the exact event fires only after success."),
    "PRIMARY_GOAL_SERVER_SIDE_DELIVERY_NOT_CONFIRMED": ("recommendation_only", None, "Inspect the production conversion outbox and provider upload status for the exact event; source code alone is not delivery proof."),
    "PRIMARY_GOAL_INACTIVE": ("recommendation_only", None, "Confirm why the provider reports the primary goal as inactive; status changes are outside the current allowlist."),
    "PRIMARY_GOAL_TYPE_NOT_EDITABLE": ("recommendation_only", None, "Keep the goal unchanged or prepare a separately confirmed supported replacement goal."),
    "DUPLICATE_GOAL_DEFINITIONS": ("recommendation_only", None, "Confirm which goal owns the historical business meaning; deletion is not supported."),
    "PRIMARY_GOAL_MISSING": ("blocked", None, "Reconfirm the goal map against the current counter before planning any change."),
    "TAG_NOT_CONFIRMED": ("recommendation_only", None, "Verify the production tag and consent path; site-code changes are outside this plugin's Metrica mutation capability."),
    "COUNTER_SETTINGS_MISSING": ("blocked", None, "Restore read access to counter settings before recommending a change."),
    "NO_TRAFFIC": ("blocked", None, "Verify installation and wait for a completed period with visits before interpreting outcomes."),
}


def _business_task(context):
    outcomes = context.get("business", {}).get("outcomes") or []
    return "; ".join(str(item).strip() for item in outcomes if str(item).strip()) or "Improve reliable measurement for the confirmed project."


def enrich_action(signal, context):
    result = dict(signal)
    code = result.get("code")
    status, operation, decision = MEASUREMENT_CAPABILITIES.get(code, ("recommendation_only", None, "Review the evidence and choose one controlled next action."))
    if result.get("category") != "measurement":
        status, operation = "recommendation_only", None
        decision = "Choose one testable business or measurement hypothesis; do not mutate Metrica from correlation alone."
    target = result.get("action", {}).get("target") if isinstance(result.get("action"), dict) else None
    evidence_values = ((result.get("evidence") or [{}])[0].get("values") or {})
    evidence_details = evidence_values.get("details") or {}
    goal_id = evidence_details.get("goalId") or evidence_values.get("goalId")
    if code == "NO_GOALS": resource = {"type": "goal", "id": None, "fields": ["name", "type", "conditions"]}
    elif code == "PRIMARY_GOAL_URL_TOO_BROAD": resource = {"type": "goal", "id": goal_id or target, "fields": ["conditions"]}
    elif code == "COUNTER_SITE_MISMATCH": resource = {"type": "counter", "id": "selected", "fields": ["site2.site"]}
    elif code == "COUNTER_TIMEZONE_MISMATCH": resource = {"type": "counter", "id": "selected", "fields": ["time_zone_name"]}
    else: resource = {"type": "measurement-or-analysis", "id": target, "fields": []}
    result.update({
        "businessTask": _business_task(context),
        "affectedResource": resource,
        "expectedMeasurementBenefit": "Make the confirmed business outcome more reliably measurable or interpretable; this does not promise growth.",
        "risk": "high" if code in {"PRIMARY_GOAL_URL_TOO_BROAD", "PRIMARY_GOAL_MISSING", "PRIMARY_GOAL_INACTIVE"} else "medium",
        "effort": "medium" if status == "applicable" else "low",
        "capabilityStatus": status,
        "recommendedOperation": operation,
        "requiredBusinessDecision": decision,
        "technicalReadback": {"required": bool(operation), "method": "Independent GET must match the immutable plan exactly." if operation else "Re-run the bounded audit after the external or later-release correction."},
        "completedPeriodValidation": {"minimumCompletedDays": 7, "method": "Keep definitions stable and compare the confirmed outcome over a completed period; extend to 30 days when volume is insufficient."},
        "nextBestAction": decision,
    })
    return result


def _order(signals):
    priority_order = {"P1": 0, "P2": 1, "P3": 2}; confidence_order = {"high": 0, "medium": 1, "low": 2}
    return sorted(signals, key=lambda item: (priority_order[item["priority"]], confidence_order[item["confidence"]], -item["magnitude"], item["id"]))


def build_measurement_guidance(baseline, context):
    ordered = _order([enrich_action(item, context) for item in measurement_signals(baseline)])
    return {
        "policy": "outcome-guided-v2",
        "businessTask": _business_task(context),
        "recommendations": ordered[:3],
        "observations": ordered[3:],
        "nextBestAction": ordered[0]["nextBestAction"] if ordered else "Build the adaptive report and keep measurement definitions stable.",
    }


def traffic_signals(panels, total_visits):
    signals = []
    for panel in panels:
        if panel["name"] not in {"executive", "acquisition", "landing-pages", "devices", "content-entrance", "content-popular"}: continue
        metric = find_metric(panel["metrics"], suffix=":visits") or find_metric(panel["metrics"], contains="pageviews")
        if not metric: continue
        candidates = [("all", panel["totals"].get(metric))] if panel["name"] == "executive" else [(row["entity"], row["metrics"].get(metric)) for row in panel["rows"]]
        for entity, values in candidates:
            if not values: continue
            current, previous, change = values.get("current"), values.get("previous"), values.get("relativeChangePercent")
            share = (current / total_visits) if isinstance(current, (int, float)) and total_visits else 1.0
            enough = entity == "all" or (isinstance(current, (int, float)) and current >= MIN_SEGMENT_VISITS and share >= MIN_SEGMENT_SHARE)
            material = isinstance(values.get("absoluteChange"), (int, float)) and abs(values["absoluteChange"]) >= MIN_TRAFFIC_ABSOLUTE and isinstance(change, (int, float)) and abs(change) >= MIN_RELATIVE_CHANGE
            if not material: continue
            high_quality = panel["quality"]["level"] == "high" and panel["compatible"]
            eligible = enough and high_quality
            direction = "increased" if change > 0 else "decreased"
            signals.append(make_signal("TRAFFIC_CHANGE", panel["name"], entity, "traffic", "P3", "high" if eligible else "low",
                f"Traffic for {entity} {direction} by {abs(change):.1f}% ({previous} → {current}).",
                "This changes the volume available to produce business outcomes, but does not explain the cause or value of that traffic.",
                {"type": "investigate-segment", "target": entity, "compareBy": ["primary-goal", "landing-page", "source"]},
                {"method": "Compare the same segment over the next equal completed period using the same attribution."},
                ["Do not call traffic growth beneficial without a confirmed outcome.", "Do not infer a cause from this change alone."],
                [evidence(panel, metric, entity)], eligible=eligible, magnitude=abs(change)))
    return signals


def conversion_signals(panels, primary_goal_id):
    signals = []
    if not primary_goal_id: return signals
    for panel in panels:
        if not panel["name"].startswith("primary-goal"): continue
        conversion = find_metric(panel["metrics"], contains=f"goal{primary_goal_id}conversionRate")
        reaches = find_metric(panel["metrics"], contains=f"goal{primary_goal_id}reaches")
        visits = find_metric(panel["metrics"], suffix=":visits")
        if not conversion or not reaches: continue
        candidates = [("all", panel["totals"])] if not panel["rows"] else [(row["entity"], row["metrics"]) for row in panel["rows"]]
        total_visits = panel["totals"].get(visits, {}).get("current") if visits else None
        for entity, values in candidates:
            rate = values.get(conversion); reached = values.get(reaches); volume = values.get(visits) if visits else None
            if not rate or not reached: continue
            current, previous, change = rate.get("current"), rate.get("previous"), rate.get("relativeChangePercent")
            pp = rate.get("absoluteChange")
            segment_visits = volume.get("current") if volume else total_visits
            share = segment_visits / total_visits if isinstance(segment_visits, (int, float)) and total_visits else 1.0
            enough = (entity == "all" or (segment_visits is not None and segment_visits >= MIN_SEGMENT_VISITS and share >= MIN_SEGMENT_SHARE)) and \
                     all(isinstance(reached.get(key), (int, float)) and reached[key] >= MIN_CONVERSION_REACHES for key in ("current", "previous"))
            material = isinstance(pp, (int, float)) and abs(pp) >= MIN_CONVERSION_PP and isinstance(change, (int, float)) and abs(change) >= MIN_RELATIVE_CHANGE
            if not material: continue
            eligible = enough and panel["quality"]["level"] == "high" and panel["compatible"]
            direction = "increased" if change > 0 else "decreased"
            signals.append(make_signal("PRIMARY_CONVERSION_CHANGE", panel["name"], entity, "primary-outcome", "P2", "high" if eligible else "low",
                f"Confirmed primary-goal conversion for {entity} {direction} by {abs(change):.1f}% ({previous:.2f}% → {current:.2f}%).",
                "This is directly associated with the owner-confirmed business outcome, but the report does not establish why it changed.",
                {"type": "review-primary-goal-segment", "target": entity, "goalId": primary_goal_id},
                {"method": "Change one testable factor, then compare goal conversion and reaches over the next equal completed period."},
                ["Keep goal definition and attribution unchanged.", "Check lead/order quality outside Metrica before scaling."],
                [evidence(panel, conversion, entity), evidence(panel, reaches, entity)], eligible=eligible, magnitude=abs(change)))
    return signals


def ecommerce_funnel_signals(panel):
    if not panel or panel["availability"] != "ready": return []
    metrics = panel["metrics"]
    stages = [name for name in metrics if name.endswith("Uniq") or name.endswith(":users")]
    signals = []
    for first, second in zip(stages, stages[1:]):
        a, b = panel["totals"].get(first), panel["totals"].get(second)
        if not a or not b or not all(isinstance(x, (int, float)) for x in (a.get("current"), a.get("previous"), b.get("current"), b.get("previous"))): continue
        if a["current"] < MIN_SEGMENT_VISITS or a["previous"] == 0 or a["current"] == 0: continue
        current_rate = b["current"] / a["current"] * 100; previous_rate = b["previous"] / a["previous"] * 100
        pp = current_rate - previous_rate; rel = relative(current_rate, previous_rate)
        if pp > -10 or rel is None or rel > -MIN_RELATIVE_CHANGE: continue
        eligible = panel["quality"]["level"] == "high" and panel["compatible"]
        signals.append(make_signal("ECOM_FUNNEL_WORSENED", panel["name"], f"{first}->{second}", "ecommerce-funnel", "P2", "high" if eligible else "low",
            f"The reach ratio between {first} and {second} decreased from {previous_rate:.1f}% to {current_rate:.1f}%.",
            "This identifies where the reported ecommerce funnel weakened; it does not prove a UX or technical cause.",
            {"type": "investigate-ecommerce-stage", "target": second},
            {"method": "Check implementation and user journey for this stage, make one change, and repeat the equal-period comparison."},
            ["Goal/event counts are not a user-level causal funnel.", "Check order quality and cancellations outside Metrica."],
            [evidence(panel, first), evidence(panel, second)], eligible=eligible, magnitude=abs(pp)))
    return signals


def ecommerce_outcome_signals(panel):
    if not panel or panel["availability"] != "ready": return []
    signals = []
    for metric in panel["metrics"]:
        folded = metric.casefold()
        if not any(word in folded for word in ("purchase", "revenue")): continue
        values = panel["totals"].get(metric, {}); change = values.get("relativeChangePercent")
        current, previous = values.get("current"), values.get("previous")
        if not all(isinstance(value, (int, float)) for value in (current, previous, change)): continue
        absolute = values.get("absoluteChange")
        threshold = MIN_CONVERSION_REACHES if "purchase" in folded else 1
        if current < threshold or previous < threshold or abs(change) < MIN_RELATIVE_CHANGE: continue
        eligible = panel["quality"]["level"] == "high" and panel["compatible"] and previous != 0
        direction = "increased" if change > 0 else "decreased"
        signals.append(make_signal("ECOM_OUTCOME_CHANGE", panel["name"], "all", "ecommerce-outcome", "P2",
            "high" if eligible else "low", f"Reported {metric} {direction} by {abs(change):.1f}% ({previous} → {current}).",
            "The reported commerce outcome changed, but margin, cancellations and the cause are not established.",
            {"type": "review-ecommerce-outcome", "target": metric},
            {"method": "Validate orders outside Metrica and compare the same metric after one controlled action in an equal completed period."},
            ["Do not infer margin or profit.", "Keep ecommerce implementation, attribution and currency unchanged."],
            [evidence(panel, metric)], eligible=eligible, magnitude=abs(change) + abs(absolute or 0) / 1000))
    return signals


def saas_funnel_signals(panel):
    if not panel or panel["availability"] != "ready": return []
    goal_order = panel.get("goalOrder", [])
    reach_metrics = [find_metric(panel["metrics"], contains=f"goal{goal_id}reaches") for goal_id in goal_order]
    signals = []
    for first_id, second_id, first, second in zip(goal_order, goal_order[1:], reach_metrics, reach_metrics[1:]):
        if not first or not second: continue
        a, b = panel["totals"].get(first, {}), panel["totals"].get(second, {})
        values = (a.get("current"), a.get("previous"), b.get("current"), b.get("previous"))
        if not all(isinstance(value, (int, float)) for value in values) or min(values) < MIN_CONVERSION_REACHES: continue
        current_rate = b["current"] / a["current"] * 100; previous_rate = b["previous"] / a["previous"] * 100
        pp = current_rate - previous_rate; change = relative(current_rate, previous_rate)
        if change is None or abs(pp) < MIN_CONVERSION_PP or abs(change) < MIN_RELATIVE_CHANGE: continue
        eligible = panel["quality"]["level"] == "high" and panel["compatible"]
        direction = "increased" if change > 0 else "decreased"
        signals.append(make_signal("SAAS_FUNNEL_CHANGE", panel["name"], f"{first_id}->{second_id}", "saas-funnel", "P2",
            "high" if eligible else "low", f"Confirmed stage passage {first_id} → {second_id} {direction} from {previous_rate:.1f}% to {current_rate:.1f}%.",
            "The confirmed goal sequence changed; this does not establish the product or acquisition cause.",
            {"type": "review-saas-stage", "targetGoalId": second_id},
            {"method": "Validate both goal definitions, change one factor, then repeat the equal-period stage comparison."},
            ["Goal sequence is an aggregate proxy, not a user cohort.", "Returning users must not be called retention."],
            [evidence(panel, first), evidence(panel, second)], eligible=eligible, magnitude=abs(change)))
    return signals


def economy_signals(panel):
    if not panel or panel["availability"] != "ready": return [], ["economics-unavailable"]
    expense = find_metric(panel["metrics"], contains="expenses")
    revenue = find_metric(panel["metrics"], contains="Revenue")
    roi = find_metric(panel["metrics"], contains="ROI")
    cpa = find_metric(panel["metrics"], contains="CPA")
    if not expense or not isinstance(panel["totals"].get(expense, {}).get("current"), (int, float)) or panel["totals"][expense]["current"] <= 0:
        return [], ["nonzero-advertising-expenses-not-returned"]
    if not revenue or not isinstance(panel["totals"].get(revenue, {}).get("current"), (int, float)) or panel["totals"][revenue]["current"] <= 0:
        return [], ["confirmed-revenue-or-goal-value-not-returned"]
    signals = []
    metric = roi or cpa
    values = panel["totals"].get(metric, {}) if metric else {}
    change = values.get("relativeChangePercent")
    worsened = (roi and isinstance(change, (int, float)) and change <= -MIN_RELATIVE_CHANGE) or (cpa and isinstance(change, (int, float)) and change >= MIN_RELATIVE_CHANGE)
    if worsened:
        eligible = panel["quality"]["level"] == "high" and panel["compatible"]
        signals.append(make_signal("ECONOMICS_WORSENED", panel["name"], "all", "economics", "P2", "high" if eligible else "low",
            f"Provider-reported {metric} worsened by {abs(change):.1f}% while nonzero costs and value were available.",
            "The transmitted cost/value relationship weakened; this is not the same as accounting profit.",
            {"type": "review-paid-source-economics", "target": "expense-report"},
            {"method": "Validate cost and value imports, then compare the same currency and attribution after one controlled action."},
            ["Do not infer margin or profit without business cost data.", "Provider metrics depend on uploaded and attributed data."],
            [evidence(panel, expense), evidence(panel, revenue), evidence(panel, metric)], eligible=eligible, magnitude=abs(change)))
    return signals, []


def build_recommendations(panels, context, baseline=None):
    goal_map = context.get("business", {}).get("goalMap") or {}
    confirmed = goal_map.get("confirmedByUser") is True
    primary = goal_map.get("primaryGoalId") if confirmed else None
    data_gaps = []
    if not confirmed: data_gaps.append("owner-confirmed-goal-map-missing")
    if not baseline: data_gaps.append("baseline-not-bound")
    ready = [panel for panel in panels if panel.get("availability") == "ready"]
    blocked = [panel["name"] for panel in panels if panel.get("availability") != "ready"]
    if blocked: data_gaps.extend(f"panel-unavailable:{name}" for name in blocked)
    executive = next((panel for panel in ready if panel["name"] == "executive"), None)
    visit_metric = find_metric(executive["metrics"], suffix=":visits") if executive else None
    total_visits = executive["totals"].get(visit_metric, {}).get("current") if executive and visit_metric else None
    signals = measurement_signals(baseline)
    signals.extend(traffic_signals(ready, total_visits))
    signals.extend(conversion_signals(ready, primary))
    signals.extend(ecommerce_funnel_signals(next((panel for panel in ready if panel["name"] == "ecommerce-funnel"), None)))
    signals.extend(ecommerce_outcome_signals(next((panel for panel in ready if panel["name"] == "ecommerce-purchase"), None)))
    signals.extend(saas_funnel_signals(next((panel for panel in ready if panel["name"] == "saas-confirmed-funnel"), None)))
    economic, economic_gaps = economy_signals(next((panel for panel in panels if panel["name"] == "economics"), None))
    signals.extend(economic); data_gaps.extend(economic_gaps)
    ordered = _order([enrich_action(item, context) for item in signals])
    recommendations = [item for item in ordered if item["eligibleForRecommendation"] and item["confidence"] == "high"][:3]
    selected = {item["id"] for item in recommendations}
    observations = [item for item in ordered if item["id"] not in selected]
    quality_levels = [panel["quality"]["level"] for panel in ready]
    overall = "high" if quality_levels and all(value == "high" for value in quality_levels) else "limited"
    return {"recommendationPolicy": POLICY, "dataQuality": {"overall": overall, "panels": {panel["name"]: panel["quality"] for panel in panels}},
            "signals": ordered, "recommendations": recommendations, "observations": observations,
            "dataGaps": sorted(set(data_gaps)), "reliableActionCount": len(recommendations)}
