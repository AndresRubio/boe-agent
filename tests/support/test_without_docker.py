"""The suite without Docker: what needs a database skips, and the layer that does not never
asks for one. `DOCKER_HOST` points where nobody listens."""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]


def _pytest_without_docker(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "BOE_"))}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *arguments],
        cwd=ROOT, env={**environment, "DOCKER_HOST": "tcp://127.0.0.1:1"},
        capture_output=True, text=True, timeout=120, check=False)


def test_what_asks_for_the_database_is_skipped():
    done = _pytest_without_docker("tests/db/test_lock.py")
    assert done.returncode == 0, done.stdout[-2000:]
    assert re.search(r"\d+ skipped", done.stdout), done.stdout[-2000:]
    assert "passed" not in done.stdout and "error" not in done.stdout, done.stdout[-2000:]


def test_the_layer_without_a_database_does_not_ask_for_one():
    """`-m "not db"` leaves out what reaches the container even without the marker, and
    `test_web_logging.py` mixes both kinds."""
    done = _pytest_without_docker("-m", "not db", "tests/web/test_web_logging.py")
    assert done.returncode == 0, done.stdout[-2000:]
    assert re.search(r"\d+ passed, \d+ deselected", done.stdout), done.stdout[-2000:]
    assert "skipped" not in done.stdout, done.stdout[-2000:]
