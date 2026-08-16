"""Runtime diagnostics without installing anything silently."""

import platform
import shutil
import sys

from .paths import runtime_paths, source_root


def detect():
    supported = (3, 10) <= sys.version_info[:2] <= (3, 13)
    return {"python": {"executable": sys.executable, "version": platform.python_version(), "supported": supported},
            "platform": platform.system(), "sourceRoot": str(source_root()), "paths": {key: str(value) for key, value in runtime_paths().items()}}


def install_guide():
    return {"automaticInstallPerformed": False, "recommended": {
        "Windows": "Install Python 3.10-3.13 from python.org or winget after user approval.",
        "Darwin": "Install Python 3.10-3.13 from python.org or Homebrew after user approval.",
        "Linux": "Install Python 3.10-3.13 with the distribution package manager after user approval."},
        "secretServiceAvailable": shutil.which("secret-tool") is not None if platform.system() == "Linux" else None}
