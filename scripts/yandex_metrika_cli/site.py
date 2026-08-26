"""Bounded local source and public-site tag inspection."""

import re
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .errors import AdvisorError

TAG_PATTERNS = [re.compile(r"mc\.yandex\.ru/metrika/tag\.js", re.I), re.compile(r"ym\(\s*[\"']?(\d+)", re.I), re.compile(r"dataLayer.*ym", re.I)]
REACH_GOAL = re.compile(r"ym\(\s*[\"']?(\d+)[\"']?\s*,\s*[\"']reachGoal[\"']\s*,\s*[\"']([A-Za-z][A-Za-z0-9_.:-]{0,127})[\"']", re.I)
ENV_TARGET = re.compile(r"YANDEX_METRIKA_[A-Z0-9_]*TARGET\s*=\s*([A-Za-z][A-Za-z0-9_.:-]{0,127})", re.I)
CONFIG_TARGET = re.compile(r"(?:registration_target|payment_target)[\"']?\s*=>\s*env\([^,]+,\s*[\"']([A-Za-z][A-Za-z0-9_.:-]{0,127})[\"']", re.I)
EXTENSIONS = {".html", ".htm", ".php", ".js", ".ts", ".tsx", ".jsx", ".vue", ".blade.php"}


def inspect_local(project_root, counter=None, max_files=2000, max_bytes=8 * 1024 * 1024):
    root = Path(project_root).resolve()
    if not root.is_dir(): raise AdvisorError("PROJECT_ROOT_INVALID", "Project root is not a directory.")
    findings = []; events = set(); configured_events = set(); scanned = 0; consumed = 0; counter_text = str(counter) if counter else None
    for path in root.rglob("*"):
        if scanned >= max_files or consumed >= max_bytes: break
        if not path.is_file() or any(part in {".git", "node_modules", "vendor", ".yandex-metrika-advisor"} for part in path.parts): continue
        if path.suffix.lower() not in EXTENSIONS and not path.name.endswith(".blade.php"): continue
        try:
            size = path.stat().st_size
            if size > 512 * 1024: continue
            text = path.read_text(encoding="utf-8", errors="ignore"); consumed += size; scanned += 1
        except OSError: continue
        matched = any(pattern.search(text) for pattern in TAG_PATTERNS)
        for found_counter, event in REACH_GOAL.findall(text):
            if counter_text is None or found_counter == counter_text: events.add(event)
        configured_events.update(ENV_TARGET.findall(text))
        configured_events.update(CONFIG_TARGET.findall(text))
        if matched or (counter_text and counter_text in text): findings.append({"file": str(path.relative_to(root)), "tagSignal": matched, "counterSignal": bool(counter_text and counter_text in text)})
    return {"mode": "local", "projectRoot": str(root), "scannedFiles": scanned, "scannedBytes": consumed, "truncated": scanned >= max_files or consumed >= max_bytes, "findings": findings[:100], "literalReachGoalEvents": sorted(events), "configuredGoalEvents": sorted(configured_events)}


def inspect_public(url, counter=None):
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password: raise AdvisorError("SITE_URL_INVALID", "Public site inspection requires an HTTPS URL without credentials.")
    request = urllib.request.Request(url, headers={"User-Agent": "YandexMetricaAdvisor/1.0"}, method="GET")
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024: raise AdvisorError("SITE_RESPONSE_TOO_LARGE", "Public page exceeded the 1 MiB inspection limit.")
    text = raw.decode("utf-8", "ignore"); counter_text = str(counter) if counter else None
    events = sorted({event for found_counter, event in REACH_GOAL.findall(text) if counter_text is None or found_counter == counter_text})
    return {"mode": "public", "url": url, "tagSignal": any(pattern.search(text) for pattern in TAG_PATTERNS), "counterSignal": bool(counter_text and counter_text in text), "literalReachGoalEvents": events, "limitations": ["Only literal events in returned HTML were inspected; runtime, GTM and server-side tracking are not proven."]}
