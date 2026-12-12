"""Ensure frontend Console Module Identity artifacts match the backend seed."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_generated_console_module_catalog_is_current() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "backend.admin.console.codegen", "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
