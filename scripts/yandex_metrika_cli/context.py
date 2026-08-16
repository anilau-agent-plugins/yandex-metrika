"""Business context assembled by the agent, not by asking the user for JSON."""

import json
from pathlib import Path
from urllib.parse import urlparse

from .artifacts import ArtifactStore
from .errors import AdvisorError
from .site import inspect_local, inspect_public

MODELS = {"lead-generation", "ecommerce", "content", "saas", "custom"}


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
    document = {"project": {"root": str(Path(project_root).resolve())}, "profileId": profile, "counterId": int(counter),
                "website": website, "business": {"model": model, "outcomes": outcomes, "timezone": answers.get("timezone"),
                "currency": answers.get("currency"), "confirmedByUser": bool(answers.get("confirmedByUser"))},
                "evidence": {"localSite": local, "publicSite": public},
                "limitations": ["Business facts are owner-confirmed unless supported by project or provider evidence."]}
    return ArtifactStore(project_root).write("project-profile", document)
