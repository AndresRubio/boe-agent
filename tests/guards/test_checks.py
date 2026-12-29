"""The automatic checks (git hook, GitHub Actions workflow and the documented smoke layer)
still do what they say: ruff, mypy and the offline suite.

The files are read as text because the project has no YAML reader. `uses:` comes in
several YAML forms, so `uses_in` stops at a line it cannot read.
"""

import os
import re
import shlex
import tomllib
from pathlib import Path

import pytest

from tests.support.chunks import SHARD_VARIABLE

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".githooks" / "pre-commit"
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"
DEPENDABOT = ROOT / ".github" / "dependabot.yml"
PYTHON_VERSION_FILE = ROOT / ".python-version"
PYPROJECT = ROOT / "pyproject.toml"
AGENTS = ROOT / "AGENTS.md"
TESTING_PAGE = ROOT / "docs" / "testing.md"


ACCEPTED_ACTIONS = {"actions/checkout", "astral-sh/setup-uv"}
# `\b` and no line anchor, because the key can follow `- `, sit inside braces or be quoted.
USES_WORD = re.compile(r"\buses\b")
USAGE = re.compile(r"""\buses["']?\s*:\s*["']?([^\s@]+)@([^\s"',}]+)""")
COMMENTED_VERSION = re.compile(r"#\s*(v\d+(?:\.\d+)*)$")
LATEST_KNOWN = re.compile(r"""version:\s*["']?latest-known["']?""")


def command_lines(text: str) -> list[str]:
    """The lines that are not comments, stripped."""
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith("#")]


def uses_in(text: str) -> list[tuple[str, str, str | None]]:
    """Each `uses:` of the text as (action, ref, version in the line's comment).

    A line naming `uses` that does not yield an `action@ref` stops the guard: a value on
    the next line, a local action, an explicit key or the word in a step's name.
    """
    uses: list[tuple[str, str, str | None]] = []
    for line in command_lines(text):
        found = USAGE.findall(line)
        assert len(found) == len(USES_WORD.findall(line)), f"unread `uses`: {line!r}"
        version = COMMENTED_VERSION.search(line)
        uses += [(action, ref, version[1] if version else None) for action, ref in found]
    return uses


def workflow_uses() -> list[tuple[str, str, str | None]]:
    return uses_in(WORKFLOW.read_text(encoding="utf-8"))


def setup_uv_steps_without_latest_known(text: str) -> int:
    """How many setup-uv steps lack `version: latest-known`. A step runs from a `- ` line to
    the next one."""
    steps: list[list[str]] = []
    for line in command_lines(text):
        if line.startswith("- ") or not steps:
            steps.append([])
        steps[-1].append(line)
    return sum(1 for step in steps
               if any(action == "astral-sh/setup-uv" for action, _, _ in uses_in("\n".join(step)))
               and not any(LATEST_KNOWN.fullmatch(line) for line in step))


@pytest.mark.parametrize(("text", "expected"), [
    ("- uses: a/b@c", [("a/b", "c", None)]),
    ("-  uses: a/b@c", [("a/b", "c", None)]),
    ("- name: step\n  uses: a/b@c", [("a/b", "c", None)]),
    ("- {uses: a/b@c}", [("a/b", "c", None)]),
    ("- {uses: a/b@c, with: {version: x}}", [("a/b", "c", None)]),
    ('- "uses": a/b@c', [("a/b", "c", None)]),
    ("- 'uses': a/b@c", [("a/b", "c", None)]),
    ("- uses : a/b@c", [("a/b", "c", None)]),
    ('- uses: "a/b@c"', [("a/b", "c", None)]),
    ("- uses: 'a/b@c'", [("a/b", "c", None)]),
    ("- uses: a/b@c # v7.0.1", [("a/b", "c", "v7.0.1")]),
    ("- uses: a/b@c #v7", [("a/b", "c", "v7")]),
    ("- uses: a/b@c # v7.0.1 old", [("a/b", "c", None)]),
    ("- reuses: a/b@c", []),
    ("- name: usestamp", []),
])
def test_uses_in_reads_the_key_in_every_form_yaml_accepts(
        text: str, expected: list[tuple[str, str, str | None]]) -> None:
    """Each form needs one alternative of the three patterns. The last two glue `uses` to
    another word, so it is not the key."""
    assert uses_in(text) == expected


@pytest.mark.parametrize("text", [
    "- uses:\n    a/b@c",
    "- uses: ./local-action",
    "- uses: ./local-action # a/b@c",
    "? uses\n: a/b@c",
    "- name: the step that uses",
])
def test_uses_in_stops_at_what_it_cannot_read(text: str) -> None:
    """GitHub would run the first three, and the guard cannot say which action or version."""
    with pytest.raises(AssertionError, match="unread"):
        uses_in(text)


@pytest.mark.parametrize(("text", "without"), [
    ("- uses: astral-sh/setup-uv@c\n  with:\n    version: latest-known", 0),
    ('- uses: astral-sh/setup-uv@c\n  with:\n    version: "latest-known"', 0),
    ("- uses: astral-sh/setup-uv@c\n  with:\n    version: 'latest-known'", 0),
    ("- uses: astral-sh/setup-uv@c", 1),
    ("- uses: actions/checkout@c\n  with:\n    version: latest-known\n- uses: astral-sh/setup-uv@c", 1),
])
def test_setup_uv_steps_without_latest_known_looks_at_every_step(text: str, without: int) -> None:
    """The quotes setup-uv's documentation uses count, and a line in another step does not."""
    assert setup_uv_steps_without_latest_known(text) == without


def test_the_hook_exists_and_is_executable() -> None:
    """Git only runs a hook that exists and is executable."""
    assert HOOK.is_file()
    assert os.access(HOOK, os.X_OK)


def test_the_hook_starts_with_a_shebang_and_fails_fast() -> None:
    """Without `set -e` a failing ruff would not stop a commit that mypy passes."""
    lines = command_lines(HOOK.read_text(encoding="utf-8"))
    assert HOOK.read_text(encoding="utf-8").startswith("#!/bin/sh\n")
    assert "set -e" in lines


def test_the_hook_runs_ruff_and_mypy_and_not_the_suite() -> None:
    """Only the fast checks: the suite needs Docker and runs in CI."""
    lines = command_lines(HOOK.read_text(encoding="utf-8"))
    assert "uv run --frozen ruff check" in lines
    assert "uv run --frozen mypy" in lines
    assert not any("pytest" in line for line in lines)


def test_the_workflow_runs_ruff_mypy_and_the_offline_suite() -> None:
    lines = command_lines(WORKFLOW.read_text(encoding="utf-8"))
    assert "- run: uv run ruff check" in lines
    assert "- run: uv run mypy" in lines
    assert "- run: uv run pytest -n auto" in lines


def test_the_workflow_jobs_cover_every_shard() -> None:
    """A shard list that is not 1 to M would leave tests unrun with CI green. `fail-fast:
    false` lets every shard report its failures."""
    text = WORKFLOW.read_text(encoding="utf-8")
    listing = re.search(r"^\s*shard: \[([0-9, ]+)\]$", text, re.MULTILINE)
    total = re.search(rf"^\s*{SHARD_VARIABLE}: \$\{{\{{ matrix\.shard \}}\}}/([0-9]+)$", text, re.MULTILINE)
    assert listing and total, "the workflow no longer writes the shard list or its total"
    assert [int(n) for n in listing[1].split(",")] == list(range(1, int(total[1]) + 1))
    assert "fail-fast: false" in command_lines(text)


def test_workflow_installs_from_the_lockfile_and_pins_no_other_python() -> None:
    """`--locked` fails on a stale `uv.lock`, and Python comes from `.python-version`."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "- run: uv sync --extra dev --locked" in command_lines(text)
    assert "python-version:" not in text
    assert "actions/setup-python" not in text


def test_the_workflow_never_runs_the_live_api_tests() -> None:
    """`-m network` sends requests to BDNS and BOE, which only the owner launches."""
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "-m network" not in text
    assert "-m model" not in text


def test_workflow_runs_on_main_prs_and_by_hand_with_least_privilege() -> None:
    """`push` only on main, so a pull request commit runs once. No other trigger:
    `pull_request_target` would run with the base repository's permissions."""
    lines = command_lines(WORKFLOW.read_text(encoding="utf-8"))
    triggers = lines[lines.index("on:") + 1:lines.index("permissions:")]
    assert triggers == ["push:", "branches: [main]", "pull_request:", "workflow_dispatch:"]
    assert "permissions:" in lines
    assert "contents: read" in lines
    assert "concurrency:" in lines
    assert "cancel-in-progress: true" in lines


def test_workflow_uses_only_accepted_actions_each_at_one_version() -> None:
    """A new action joins `ACCEPTED_ACTIONS`, and every job uses the same version of it."""
    uses = workflow_uses()
    assert {action for action, _, _ in uses} == ACCEPTED_ACTIONS
    for name in ACCEPTED_ACTIONS:
        versions = {(ref, version) for action, ref, version in uses if action == name}
        assert len(versions) == 1, (name, versions)


def test_every_action_is_pinned_to_a_commit_with_version_beside() -> None:
    """A tag can move and a commit cannot. The `# v...` comment says which version it is."""
    for action, ref, version in workflow_uses():
        assert re.fullmatch(r"[0-9a-f]{40}", ref), f"{action}@{ref}"
        assert version, f"{action}@{ref} without `# v...` at the end of its line"


def test_setup_uv_installs_the_uv_its_version_knows() -> None:
    """Without `version`, setup-uv takes the latest uv. With `latest-known`, uv only changes
    when the pinned setup-uv does."""
    assert any(action == "astral-sh/setup-uv" for action, _, _ in workflow_uses())
    assert setup_uv_steps_without_latest_known(WORKFLOW.read_text(encoding="utf-8")) == 0


def test_dependabot_proposes_new_action_versions_every_week() -> None:
    """Pinned actions do not move by themselves. The whole file is pinned, because another
    entry or group would open more than one pull request a week."""
    assert command_lines(DEPENDABOT.read_text(encoding="utf-8")) == [
        "version: 2",
        "updates:",
        "- package-ecosystem: github-actions",
        'directory: "/"',
        "schedule:",
        "interval: weekly",
        "groups:",
        "actions:",
        'patterns: ["*"]',
    ]


def test_python_version_is_3_12_and_matches_mypy_and_ruff() -> None:
    """CI takes Python from `.python-version`, and mypy and ruff must check the same one."""
    version = PYTHON_VERSION_FILE.read_text(encoding="utf-8").strip()
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    assert version == "3.12"
    assert config["mypy"]["python_version"] == version
    assert config["ruff"]["target-version"] == "py" + version.replace(".", "")


def test_the_smoke_layer_excludes_the_addopts_markers_plus_db() -> None:
    """A `-m` on the command line replaces the one in `addopts`, so a marker added there and
    not to the documents would run in the smoke layer they give."""
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    addopts = shlex.split(config["pytest"]["ini_options"]["addopts"])
    expected = "not db and " + addopts[addopts.index("-m") + 1]
    for doc in (AGENTS, TESTING_PAGE):
        expressions = re.findall(r"-m ([\"'])(.+?)\1", doc.read_text(encoding="utf-8"))
        assert expressions, f"{doc.name} no longer writes the smoke layer"
        for _, expression in expressions:
            assert expression == expected, f"{doc.name}: {expression!r} != {expected!r}"


def test_the_network_model_and_image_tests_stay_deselected() -> None:
    """`pytest -q -n auto` prints no deselected count, so losing `addopts` would run the live
    requests without the output showing it."""
    config = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["tool"]
    addopts = config["pytest"]["ini_options"]["addopts"]
    assert "not network" in addopts and "not model" in addopts and "not image" in addopts


def test_the_workflow_also_runs_the_aws_suite_with_its_lockfile() -> None:
    """`deploy/aws` is a separate uv project the root suite does not collect. Its boot tests
    skip without the image, and its cache has its own key or it restores other jobs'."""
    lines = command_lines(WORKFLOW.read_text(encoding="utf-8"))
    assert lines.count("cache-dependency-glob: deploy/aws/uv.lock") == 1
    steps = [
        "- run: docker pull ubuntu:latest",
        "- run: uv --directory deploy/aws sync --locked",
        "- run: uv --directory deploy/aws run pytest",
    ]
    assert all(step in lines for step in steps), steps
    assert [lines.index(step) for step in steps] == sorted(lines.index(step) for step in steps)
    assert "uv --directory deploy/aws run pytest" in AGENTS.read_text(encoding="utf-8")
