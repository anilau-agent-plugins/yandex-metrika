"""JSON envelope and defensive redaction."""

import json
import re
from datetime import datetime, timezone

SECRET_KEYS = re.compile(r"token|secret|authorization|password|cookie", re.I)


def redact(value):
    if isinstance(value, dict):
        return {key: ("[REDACTED]" if SECRET_KEYS.search(str(key)) else redact(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def envelope(operation, status, data=None, error=None):
    return {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "operation": operation,
        "status": status,
        "data": redact(data),
        "error": error.as_dict() if error else None,
    }


def emit(document):
    print(json.dumps(document, ensure_ascii=False, indent=2))
