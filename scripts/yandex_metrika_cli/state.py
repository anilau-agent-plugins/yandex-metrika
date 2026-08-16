"""Atomic non-secret profile metadata."""

import json
import os
from contextlib import contextmanager
from pathlib import Path

from .errors import AdvisorError
from .paths import runtime_paths


def empty_state():
    return {"schemaVersion": 1, "activeProfileId": None, "profiles": {}}


class StateStore:
    def __init__(self, *, state_dir=None, env=None):
        self.root = Path(state_dir) if state_dir else runtime_paths(env=env)["state"]
        self.path = self.root / "auth-state.json"
        self.lock_path = self.root / "auth-state.lock"

    @contextmanager
    def locked(self):
        self.root.mkdir(parents=True, exist_ok=True)
        try: os.chmod(self.root, 0o700)
        except OSError: pass
        with self.lock_path.open("a+b") as handle:
            if handle.tell() == 0: handle.write(b"\0"); handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try: yield
                finally: handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try: yield
                finally: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _read(self):
        if not self.path.exists(): return empty_state()
        try: value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc: raise AdvisorError("AUTH_STATE_CORRUPT", "Authorization index is unreadable.") from exc
        if value.get("schemaVersion") != 1 or not isinstance(value.get("profiles"), dict):
            raise AdvisorError("AUTH_STATE_CORRUPT", "Authorization index has an unsupported format.")
        return value

    def read(self):
        with self.locked(): return self._read()

    def update(self, operation):
        with self.locked():
            state = self._read(); result = operation(state)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            try: os.chmod(temporary, 0o600)
            except OSError: pass
            os.replace(temporary, self.path)
            return result
