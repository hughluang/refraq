"""Multiprocess metric files are created during module initialization."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def test_metrics_create_multiprocess_directory_before_gauges(tmp_path: Path) -> None:
    directory = tmp_path / "prometheus"
    environment = os.environ.copy()
    environment["PROMETHEUS_MULTIPROC_DIR"] = str(directory)
    result = subprocess.run(
        [sys.executable, "-c", "import backend.core.metrics"],
        capture_output=True,
        env=environment,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert directory.is_dir()
    assert any(directory.glob("gauge_all_*.db"))
