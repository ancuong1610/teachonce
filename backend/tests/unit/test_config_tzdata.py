import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]

SCRIPT = """
import zoneinfo
assert zoneinfo.TZPATH == (), zoneinfo.TZPATH
from app.core.config import settings
assert settings.trial_timezone == "Europe/Berlin"
zoneinfo.ZoneInfo("Europe/Berlin")
"""


def test_settings_load_without_system_timezone_database(tmp_path):
    """Only the tzdata package may serve Europe/Berlin (as on Windows)."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("TEACHONCE_")}
    env["PYTHONTZPATH"] = ""
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND_DIR), str(BACKEND_DIR.parent / "ai" / "src")])
    # tmp_path as cwd keeps a local .env file out of the settings.
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr[-2000:]
