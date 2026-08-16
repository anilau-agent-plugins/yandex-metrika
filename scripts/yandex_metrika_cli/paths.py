"""Keep source, credentials, cache and project evidence separate."""

import os
import platform
from pathlib import Path

from .errors import AdvisorError, EXIT_CONFIGURATION

ENV_HOME = "YANDEX_METRIKA_ADVISOR_HOME"


def source_root():
    return Path(__file__).resolve().parents[2]


def runtime_paths(*, env=None, system=None, home=None):
    environ = os.environ if env is None else env
    raw = environ.get(ENV_HOME)
    if raw is not None:
        override = Path(raw).expanduser()
        if not raw.strip() or not override.is_absolute():
            raise AdvisorError("INVALID_RUNTIME_HOME", f"{ENV_HOME} must be an absolute non-empty path.")
        base = override.resolve()
        return {"state": base / "state", "cache": base / "cache"}
    os_name = system or platform.system()
    user_home = home or Path.home()
    if os_name == "Windows":
        base = Path(environ.get("LOCALAPPDATA", user_home / "AppData" / "Local")) / "Anilau" / "YandexMetricaAdvisor"
        return {"state": base / "State", "cache": base / "Cache"}
    if os_name == "Darwin":
        return {"state": user_home / "Library" / "Application Support" / "Anilau" / "YandexMetricaAdvisor",
                "cache": user_home / "Library" / "Caches" / "Anilau" / "YandexMetricaAdvisor"}
    return {"state": Path(environ.get("XDG_STATE_HOME", user_home / ".local" / "state")) / "anilau" / "yandex-metrika-advisor",
            "cache": Path(environ.get("XDG_CACHE_HOME", user_home / ".cache")) / "anilau" / "yandex-metrika-advisor"}


def project_data_path(project_root):
    root = Path(project_root).expanduser()
    if not root.is_absolute():
        raise AdvisorError("INVALID_PROJECT_ROOT", "Project root must be absolute.", EXIT_CONFIGURATION)
    return root.resolve() / ".yandex-metrika-advisor"
