"""Static lint: the suite fails on unused imports, dead locals and tests that
shadow each other (a second `def test_x` in one file silently replaces the
first). Rules live in `pyproject.toml` under `[tool.ruff]`."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_python_sources_pass_pyflakes_checks():
    if importlib.util.find_spec("ruff") is None:
        pytest.skip("ruff is not installed; install requirements-test.txt")
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--output-format", "concise",
         "studio", "scripts", "tests_release"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
