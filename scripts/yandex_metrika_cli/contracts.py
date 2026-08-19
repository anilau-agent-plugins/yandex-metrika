"""Small dependency-free validator for public artifact contracts."""

import json
from pathlib import Path

from .artifacts import ArtifactStore
from .errors import AdvisorError
from .paths import source_root

SCHEMAS = {
    "credential-profile", "project-profile", "baseline-snapshot", "business-report", "journal-entry",
    "live-resource-snapshot", "mutation-plan", "mutation-journal-entry",
    "goal-create-spec", "goal-update-spec", "mutation-receipt",
}


def validate(schema, input_path):
    if schema not in SCHEMAS: raise AdvisorError("SCHEMA_UNKNOWN", "Unknown contract schema.")
    try: value = json.loads(Path(input_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc: raise AdvisorError("CONTRACT_INVALID", "Input is not valid JSON.") from exc
    definition = json.loads((source_root() / "contracts" / f"{schema}.schema.json").read_text(encoding="utf-8"))
    missing = [key for key in definition.get("required", []) if key not in value]
    if missing: raise AdvisorError("CONTRACT_INVALID", "Required fields are missing.", details={"fields": missing})
    if value.get("schemaVersion") != 1 or value.get("artifactType") != schema:
        raise AdvisorError("CONTRACT_INVALID", "schemaVersion or artifactType does not match the contract.")
    if "contentSha256" in value: ArtifactStore.read(input_path, schema)
    serialized = json.dumps(value, ensure_ascii=False).lower()
    for forbidden in ("oauth_token", "authorization: oauth", "client_secret", "password"):
        if forbidden in serialized: raise AdvisorError("CONTRACT_SECRET_DETECTED", "A secret-like field was found in the artifact.")
    return {"schema": schema, "valid": True}
