"""Immutable project evidence with canonical SHA-256."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .errors import AdvisorError
from .paths import project_data_path


def canonical(value): return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
def content_hash(value): return hashlib.sha256(canonical(value)).hexdigest()


class ArtifactStore:
    def __init__(self, project_root):
        self.root = project_data_path(Path(project_root))

    def write(self, artifact_type, document):
        payload = {"schemaVersion": 1, "artifactType": artifact_type, "generatedAt": datetime.now(timezone.utc).isoformat(), **document}
        payload["contentSha256"] = content_hash(payload)
        folder = self.root / (artifact_type + "s"); folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{payload['generatedAt'].replace(':', '').replace('+', '_')}-{payload['contentSha256'][:12]}.json"
        temporary = path.with_suffix(".tmp"); temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
        return {"path": str(path), "artifact": payload}

    @staticmethod
    def read(path, expected_type=None):
        try: value = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc: raise AdvisorError("ARTIFACT_INVALID", "Artifact cannot be read.") from exc
        claimed = value.pop("contentSha256", None); actual = content_hash(value); value["contentSha256"] = claimed
        if claimed != actual: raise AdvisorError("ARTIFACT_HASH_MISMATCH", "Artifact content does not match its SHA-256.")
        if expected_type and value.get("artifactType") != expected_type: raise AdvisorError("ARTIFACT_TYPE_MISMATCH", "Artifact has the wrong type.")
        return value

    def history(self, artifact_type):
        folder = self.root / (artifact_type + "s")
        if not folder.exists(): return []
        return [{"path": str(path), "name": path.name} for path in sorted(folder.glob("*.json"), reverse=True)[:100]]
