"""Builds the container images of `deploy/Dockerfile` for real.

They are built from `git archive HEAD`, like the image the owner pins, so these tests see the last
commit and not the working tree.
"""

import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.image

ROOT = Path(__file__).resolve().parents[2]


def _docker_reachable() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _build(tag: str, target: str | None) -> None:
    """Builds the image from `git archive HEAD` on standard input."""
    archive = subprocess.run(
        ["git", "archive", "HEAD"], cwd=ROOT, capture_output=True, check=True
    ).stdout
    command = ["docker", "build", "-f", "deploy/Dockerfile", "-t", tag]
    if target is not None:
        command += ["--target", target]
    command.append("-")
    result = subprocess.run(command, input=archive, capture_output=True)
    assert result.returncode == 0, result.stderr.decode(errors="replace")[-2000:]


def _delete(tag: str) -> None:
    subprocess.run(["docker", "rmi", "-f", tag], capture_output=True)


@pytest.fixture(scope="module")
def pipeline_tag() -> Iterator[str]:
    if not _docker_reachable():
        pytest.skip("Docker is not reachable")
    tag = f"boe-pipeline-test:{uuid.uuid4().hex[:12]}"
    try:
        _build(tag, "pipeline")
        yield tag
    finally:
        _delete(tag)


def _run(tag: str, *arguments: str) -> str:
    result = subprocess.run(
        ["docker", "run", "--rm", "--network", "none", tag, *arguments],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return result.stdout


def test_the_image_carries_the_repository_migrations(pipeline_tag: str) -> None:
    in_image = set(_run(pipeline_tag, "ls", "/app/migrations").split())
    in_repository = {p.name for p in (ROOT / "migrations").iterdir()}
    assert in_image == in_repository


def test_the_image_carries_pg_dump_16(pipeline_tag: str) -> None:
    assert _run(pipeline_tag, "pg_dump", "--version").startswith("pg_dump (PostgreSQL) 16")


def test_the_image_resolves_the_madrid_time_zone(pipeline_tag: str) -> None:
    code = (
        "from boe_agent.domain.calendar import today_in_madrid; "
        "from zoneinfo import ZoneInfo; print(ZoneInfo('Europe/Madrid')); print(today_in_madrid())"
    )
    output = _run(pipeline_tag, "uv", "run", "--no-sync", "python", "-c", code)
    assert "Europe/Madrid" in output


def test_the_default_migrations_directory_exists(pipeline_tag: str) -> None:
    code = (
        "from boe_agent.db.migrations import DEFAULT_DIRECTORY as d; "
        "print(d, d.is_dir())"
    )
    output = _run(pipeline_tag, "uv", "run", "--no-sync", "python", "-c", code)
    assert output.split() == ["/app/migrations", "True"]


def test_the_default_target_is_the_web() -> None:
    tag = f"boe-web-test:{uuid.uuid4().hex[:12]}"
    try:
        _build(tag, None)
        output = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{json .Config.Cmd}}", tag],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert "boe_agent.commands.web" in output
        assert "boe_agent.commands.pipeline" not in output
    finally:
        _delete(tag)
