from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_importing_app_does_not_initialize_storage(tmp_path):
    data_home = tmp_path / "isolated-vault"
    env = os.environ.copy()
    env["FHH_DATA_HOME"] = str(data_home)
    subprocess.run(
        [sys.executable, "-c", "import app"],
        cwd=ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert not data_home.exists()
