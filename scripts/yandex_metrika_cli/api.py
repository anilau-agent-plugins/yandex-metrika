"""Typed allowlisted GET surfaces for Management and Reporting APIs."""

from urllib.parse import urlencode

from .errors import AdvisorError

BASE = "https://api-metrika.yandex.net"


def counter_id(value):
    text = str(value)
    if not text.isdigit() or int(text) <= 0: raise AdvisorError("COUNTER_ID_INVALID", "Counter ID must be a positive integer.")
    return text


def goal_id(value):
    text = str(value)
    if not text.isdigit() or int(text) <= 0: raise AdvisorError("GOAL_ID_INVALID", "Goal ID must be a positive integer.")
    return text


class MetrikaApi:
    def __init__(self, auth, transport): self.auth = auth; self.transport = transport

    def get(self, path, *, profile=None, params=None):
        _, token = self.auth.resolve(profile)
        query = "?" + urlencode(params, doseq=True) if params else ""
        return self.transport.request("GET", BASE + path + query, headers={"Authorization": f"OAuth {token}"})

    def counters(self, profile=None):
        return self.get("/management/v1/counters", profile=profile, params={"per_page": 1000, "field": "goals,filters,mirrors,grants,counter_flags"})

    def goals(self, value, profile=None): return self.get(f"/management/v1/counter/{counter_id(value)}/goals", profile=profile)

    def goal(self, value, goal, profile=None):
        return self.get(f"/management/v1/counter/{counter_id(value)}/goal/{goal_id(goal)}", profile=profile)

    def settings(self, value, profile=None):
        return self.get(f"/management/v1/counter/{counter_id(value)}", profile=profile,
                        params={"field": "goals,filters,mirrors,grants,counter_flags"})

    def report(self, value, date1, date2, *, profile=None, preset=None, metrics=None, dimensions=None, limit=100,
               attribution="lastsign", currency=None):
        params = {"ids": counter_id(value), "date1": date1, "date2": date2, "limit": min(max(int(limit), 1), 1000), "accuracy": "full"}
        if attribution not in {"first", "last", "lastsign", "last_yandex_direct_click"}:
            raise AdvisorError("ATTRIBUTION_INVALID", "Attribution is outside the supported allowlist.")
        params["attribution"] = attribution
        if currency:
            code = str(currency).upper()
            if len(code) != 3 or not code.isalpha(): raise AdvisorError("CURRENCY_INVALID", "Currency must be a three-letter code.")
            params["currency"] = code
        if preset: params["preset"] = preset
        if metrics: params["metrics"] = ",".join(metrics)
        if dimensions: params["dimensions"] = ",".join(dimensions)
        return self.get("/stat/v1/data", profile=profile, params=params)
