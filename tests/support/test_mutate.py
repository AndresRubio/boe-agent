"""The mutation tool (`tests.support.mutate`): each verdict, and the file left as it was.

Every test builds a tiny project in `tmp_path` and runs the real pytest on it."""

import os
from pathlib import Path
import py_compile
import subprocess
import sys

import pytest

from tests.support import mutate as mutate_module
from tests.support.mutate import mutate

ADDITION = """\
def add(a, b):
    return a + b


def add3(a, b, c):
    return a + b + c


def double(a):
    return a * 2
"""

SAMPLE_TESTS = """\
from sums import add, add3


def test_two_terms():
    assert add(1, 2) == 3


def test_three_terms():
    assert add3(1, 2, 3) == 6
"""


def toy_project(tmp_path: Path) -> Path:
    """Writes `sums.py` and `test_sums.py` and returns the module."""
    (tmp_path / "test_sums.py").write_text(SAMPLE_TESTS)
    module = tmp_path / "sums.py"
    module.write_text(ADDITION)
    return module


def pytest_of(tmp_path: Path, *extra: str) -> list[str]:
    """The inner pytest's arguments, rooted in `tmp_path` so that it reads neither the
    repository's configuration nor its conftest."""
    return ["-p", "no:cacheprovider", "--rootdir", str(tmp_path), "-q", *extra, "test_sums.py"]


def test_a_mutation_that_breaks_a_test_is_caught(tmp_path):
    module = toy_project(tmp_path)
    result = mutate(
        module, "return a + b\n", "return a - b\n",
        pytest_arguments=pytest_of(tmp_path), root=tmp_path,
    )
    assert result.verdict == "caught"
    assert result.exit_code == 0
    assert any("test_two_terms" in t for t in result.failed)


def test_a_mutation_no_test_touches_survives(tmp_path):
    module = toy_project(tmp_path)
    result = mutate(
        module, "return a * 2", "return a * 3",
        pytest_arguments=pytest_of(tmp_path), root=tmp_path,
    )
    assert result.verdict == "survives"
    assert result.exit_code == 1
    assert result.failed == ()


def test_a_k_filter_that_selects_nothing_proves_nothing(tmp_path):
    module = toy_project(tmp_path)
    result = mutate(
        module, "return a + b\n", "return a - b\n",
        pytest_arguments=pytest_of(tmp_path, "-k", "no_such_test"), root=tmp_path,
    )
    assert result.verdict == "proves_nothing"
    assert result.exit_code == 2
    assert "selected no test" in result.reason


def test_a_target_outside_the_chosen_tests_proves_nothing(tmp_path):
    module = toy_project(tmp_path)
    result = mutate(
        module, "return a + b\n", "return a - b\n", target="three_terms",
        pytest_arguments=pytest_of(tmp_path, "-k", "two_terms"),
        root=tmp_path,
    )
    assert result.verdict == "proves_nothing"
    assert "three_terms" in result.reason
    assert "two_terms" in result.output    # shows which tests did run


@pytest.mark.parametrize("filter_", ((), ("-k", "three_terms")), ids=("with_others", "alone"))
def test_a_skipped_target_proves_nothing(tmp_path, filter_):
    # A skipped test did not run, so it says nothing, alone or beside passing ones.
    module = toy_project(tmp_path)
    skipped = SAMPLE_TESTS.replace("def test_three", "import pytest\n\n\n@pytest.mark.skip\ndef test_three")
    (tmp_path / "test_sums.py").write_text(skipped)
    result = mutate(
        module, "a + b", "a - b", occurrence=2, target="three_terms",
        pytest_arguments=pytest_of(tmp_path, *filter_), root=tmp_path,
    )
    assert result.verdict == "proves_nothing"
    assert "three_terms" in result.reason or "selected no test" in result.reason


def test_a_failing_target_catches_and_a_passing_one_survives(tmp_path):
    module = toy_project(tmp_path)
    # The second `a + b` is in `add3`, so only the three terms test breaks.
    common = dict(occurrence=2, pytest_arguments=pytest_of(tmp_path), root=tmp_path)
    caught = mutate(module, "a + b", "a - b", target="three_terms", **common)
    green = mutate(module, "a + b", "a - b", target="two_terms", **common)
    assert caught.verdict == "caught"
    assert green.verdict == "survives"
    assert "two_terms" in green.reason and "three_terms" in green.reason


def test_a_mutation_that_breaks_the_import_proves_nothing(tmp_path):
    module = toy_project(tmp_path)
    result = mutate(
        module, "return a * 2", "return a * (",
        pytest_arguments=pytest_of(tmp_path), root=tmp_path,
    )
    assert result.verdict == "proves_nothing"
    assert result.exit_code == 2
    assert "collection" in result.reason


def test_a_pytest_that_never_runs_proves_nothing(tmp_path, monkeypatch):
    # Without pytest installed, `python -m pytest` exits 1 like a failing test does,
    # and leaves no report.
    module = toy_project(tmp_path)
    without_pytest = [sys.executable, "-c", "import sys; sys.exit('No module named pytest')"]
    monkeypatch.setattr(mutate_module, "pytest_command", lambda folder, root: without_pytest)
    result = mutate(
        module, "return a + b\n", "return a - b\n",
        pytest_arguments=pytest_of(tmp_path), root=tmp_path,
    )
    assert result.verdict == "proves_nothing"
    assert "no test case" in result.reason
    assert "No module named pytest" in result.output


def snapshot_of_file(module: Path) -> tuple[bytes, int]:
    return module.read_bytes(), module.stat().st_mtime_ns


def test_repeated_text_without_occurrence_is_refused_and_the_file_untouched(tmp_path):
    module = toy_project(tmp_path)
    before = snapshot_of_file(module)
    result = mutate(
        module, "a + b", "a - b", pytest_arguments=pytest_of(tmp_path), root=tmp_path
    )
    assert result.verdict == "proves_nothing"
    assert "2 times" in result.reason
    assert snapshot_of_file(module) == before


def test_an_occurrence_that_does_not_exist_is_refused(tmp_path):
    module = toy_project(tmp_path)
    before = snapshot_of_file(module)
    result = mutate(
        module, "a + b", "a - b", occurrence=3,
        pytest_arguments=pytest_of(tmp_path), root=tmp_path,
    )
    assert result.verdict == "proves_nothing"
    assert "2 times" in result.reason
    assert snapshot_of_file(module) == before


def test_occurrence_2_changes_only_the_second(tmp_path):
    module = toy_project(tmp_path)
    result = mutate(
        module, "a + b", "a - b", occurrence=2,
        pytest_arguments=pytest_of(tmp_path), root=tmp_path,
    )
    assert result.verdict == "caught"
    assert [i.split("::")[-1] for i in result.failed] == ["test_three_terms"]


def test_after_each_run_the_file_keeps_its_bytes_and_mtime(tmp_path):
    module = toy_project(tmp_path)
    os.utime(module, ns=(1_000_000_000_000_000_000, 1_000_000_000_123_456_789))
    before = snapshot_of_file(module)
    for old_value, new_value in [
        ("return a * 2", "return a * 3"),  # survives
        ("return a + b\n", "return a - b\n"),  # caught
        ("return a * 2", "return a * ("),  # pytest cannot even collect
    ]:
        mutate(module, old_value, new_value, pytest_arguments=pytest_of(tmp_path), root=tmp_path)
        assert snapshot_of_file(module) == before


def test_an_interruption_also_restores(tmp_path, monkeypatch):
    module = toy_project(tmp_path)
    before = snapshot_of_file(module)

    def interrupts(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(mutate_module.subprocess, "run", interrupts)
    with pytest.raises(KeyboardInterrupt):
        mutate(
            module, "return a * 2", "return a * 3",
            pytest_arguments=pytest_of(tmp_path), root=tmp_path,
        )
    assert snapshot_of_file(module) == before


def test_original_bytecode_does_not_hide_a_mutation_of_the_same_size(tmp_path):
    module = toy_project(tmp_path)
    os.utime(module)  # mtime is now, so the mutation lands in the same second
    py_compile.compile(str(module), doraise=True)  # leaves the original's .pyc in __pycache__
    result = mutate(
        module, "return a + b\n", "return a - b\n",
        pytest_arguments=pytest_of(tmp_path), root=tmp_path,
    )
    assert result.verdict == "caught"


def test_the_console_command_returns_the_verdict_exit_code(tmp_path):
    toy_project(tmp_path)

    def runs(old_value: str, new_value: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable, "-m", "tests.support.mutate", "sums.py", old_value, new_value,
                "--root", str(tmp_path), "--", *pytest_of(tmp_path),
            ],
            cwd=mutate_module.ROOT, capture_output=True, text=True,
        )

    caught = runs("return a + b\n", "return a - b\n")
    survives = runs("return a * 2", "return a * 3")
    nothing = runs("absent", "x")
    assert (caught.returncode, survives.returncode, nothing.returncode) == (0, 1, 2)
    assert "caught" in caught.stdout and "test_two_terms" in caught.stdout
    assert "survives" in survives.stdout and "proves_nothing" in nothing.stdout


def test_the_verdict_is_the_last_line(tmp_path):
    # Reading with `tail` keeps the verdict, whether ids or pytest output come before it.
    toy_project(tmp_path)

    def last(old_value: str, new_value: str, *extra: str) -> str:
        output = subprocess.run(
            [
                sys.executable, "-m", "tests.support.mutate", "sums.py", old_value, new_value,
                "--root", str(tmp_path), "--", *pytest_of(tmp_path, *extra),
            ],
            cwd=mutate_module.ROOT, capture_output=True, text=True,
        ).stdout
        return output.splitlines()[-1]

    assert last("return a + b\n", "return a - b\n") == "caught: 1 failing test(s)"
    assert last("return a + b\n", "return a - b\n", "-k", "no_such_test").startswith(
        "proves_nothing: ")


def test_a_subproject_file_runs_pytest_in_its_folder(tmp_path, monkeypatch):
    # Like `deploy/aws`: its own pyproject.toml, and pytest paths relative to it.
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "pyproject.toml").write_text('[project]\nname = "sub"\nversion = "0"\n')
    toy_project(sub)
    seen = []

    def recording_command(folder: Path, root: Path) -> list[str]:
        seen.append(folder)
        return [sys.executable, "-m", "pytest"]

    monkeypatch.setattr(mutate_module, "pytest_command", recording_command)
    result = mutate(
        "sub/sums.py", "return a + b\n", "return a - b\n",
        pytest_arguments=pytest_of(sub), root=tmp_path,
    )
    assert result.verdict == "caught", result.output
    assert seen == [sub.resolve()]


def test_the_aws_subproject_runs_with_its_own_environment():
    root = mutate_module.ROOT
    aws = root / "deploy" / "aws"
    assert mutate_module.project_of(aws / "demo.sh", root) == aws
    assert mutate_module.project_of(root / "src" / "boe_agent" / "chat" / "guard.py", root) == root
    assert mutate_module.pytest_command(aws, root) == [
        "uv", "--directory", str(aws), "run", "--frozen", "python", "-m", "pytest"]
    assert mutate_module.pytest_command(root, root) == [sys.executable, "-m", "pytest"]


def batch_of(tmp_path: Path, content: str, *extra: str) -> subprocess.CompletedProcess[str]:
    """Runs `--batch` on a file holding `content`, against the project in `tmp_path`."""
    file = tmp_path / "batch.txt"
    file.write_text(content)
    return subprocess.run(
        [
            sys.executable, "-m", "tests.support.mutate", "--batch", str(file),
            "--root", str(tmp_path), *extra, "--", *pytest_of(tmp_path),
        ],
        cwd=mutate_module.ROOT, capture_output=True, text=True,
    )


def test_a_batch_that_catches_all_prints_only_the_summary_and_exits_0(tmp_path):
    toy_project(tmp_path)
    batch = '''[
    {"file": "sums.py", "old_value": "return a + b\\n", "new_value": "return a - b\\n"},
    {"file": "sums.py", "old_value": "a + b", "new_value": "a - b", "occurrence": 2,
     "target": "three_terms"},
]'''
    run = batch_of(tmp_path, batch)
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.splitlines() == ["batch: 2 caught, 0 survive, 0 prove nothing"]


def test_a_batch_names_only_the_entries_not_caught(tmp_path):
    module = toy_project(tmp_path)
    before = snapshot_of_file(module)
    batch = '''[
    {"file": "sums.py", "old_value": "return a + b\\n", "new_value": "return a - b\\n"},
    {"file": "sums.py", "old_value": "return a * 2", "new_value": "return a * 3", "target": "two_terms"},
]'''
    run = batch_of(tmp_path, batch)
    lines = run.stdout.splitlines()
    assert run.returncode == 1
    assert len(lines) == 2
    assert lines[0].startswith("2 sums.py two_terms: survives")
    assert lines[1] == "batch: 1 caught, 1 survive, 0 prove nothing"
    assert snapshot_of_file(module) == before


def test_a_batch_with_an_entry_proving_nothing_exits_2_even_if_another_survives(tmp_path):
    toy_project(tmp_path)
    batch = '''[
    {"file": "sums.py", "old_value": "return a * 2", "new_value": "return a * 3"},
    {"file": "sums.py", "old_value": "absent", "new_value": "x"},
]'''
    run = batch_of(tmp_path, batch)
    lines = run.stdout.splitlines()
    assert run.returncode == 2
    assert lines[0].startswith("1 sums.py -: survives")
    assert lines[1].startswith("2 sums.py") and "proves_nothing" in lines[1]
    assert lines[-1] == "batch: 0 caught, 1 survive, 1 prove nothing"


def test_a_batch_accepts_raw_strings_and_triple_quotes(tmp_path):
    module = toy_project(tmp_path)
    batch = 'x = None\n[{"file": "sums.py", "old_value": r"""return a + b\n""", "new_value": r"""return a - b\n"""}]'
    # Two statements are not a literal: refused before anything is mutated.
    assert batch_of(tmp_path, batch).returncode == 2
    good = '[{"file": "sums.py", "old_value": r"""return a + b\n""", "new_value": """return a - b\n"""}]'
    run = batch_of(tmp_path, good)
    assert run.returncode == 0, run.stdout
    assert module.read_text() == ADDITION


@pytest.mark.parametrize(
    "content",
    (
        "this is not python (",
        "{'file': 'sums.py'}",
        "['sums.py']",
        "[{'file': 'sums.py', 'old_value': 'a'}]",
        "[{'file': 'sums.py', 'old_value': 'a', 'new_value': 'b', 'surplus': 1}]",
        "[{'file': 'sums.py', 'old_value': 'return a * 2', 'new_value': 'return a * 3'}, 7]",
        "[{'file': 'sums.py', 'old_value': 1, 'new_value': 'b'}]",
        "[{'file': 'sums.py', 'old_value': 'a', 'new_value': 'b', 'occurrence': 'x'}]",
        "[]",
        "__import__('os').system('true')",
        "5",
        "[{'file': 'sums.py', 'old_value': 'a', 'new_value': 'b', 'target': 1}]",
        "[{'file': 'sums.py', 'old_value': 'a', 'new_value': 'b', 'occurrence': True}]",
    ),
)
def test_a_bad_batch_file_exits_2_before_mutating(tmp_path, content):
    module = toy_project(tmp_path)
    before = snapshot_of_file(module)
    run = batch_of(tmp_path, content)
    assert run.returncode == 2
    assert "batch:" in run.stderr  # exit 2 alone also means an entry that proved nothing
    assert "caught" not in run.stdout
    assert snapshot_of_file(module) == before


def test_a_batch_with_a_loose_mutation_is_an_error(tmp_path):
    toy_project(tmp_path)
    file = tmp_path / "batch.txt"
    file.write_text("[]")
    run = subprocess.run(
        [
            sys.executable, "-m", "tests.support.mutate", "sums.py", "a", "b",
            "--batch", str(file), "--root", str(tmp_path), "--", *pytest_of(tmp_path),
        ],
        cwd=mutate_module.ROOT, capture_output=True, text=True,
    )
    assert run.returncode == 2
    assert "--batch" in run.stderr


def test_no_batch_and_no_mutation_is_a_usage_error(tmp_path):
    run = subprocess.run(
        [sys.executable, "-m", "tests.support.mutate", "sums.py"],
        cwd=mutate_module.ROOT, capture_output=True, text=True,
    )
    assert run.returncode == 2


def test_a_missing_batch_file_exits_2_with_the_message(tmp_path):
    toy_project(tmp_path)
    run = subprocess.run(
        [
            sys.executable, "-m", "tests.support.mutate", "--batch", str(tmp_path / "missing.txt"),
            "--root", str(tmp_path), "--", *pytest_of(tmp_path),
        ],
        cwd=mutate_module.ROOT, capture_output=True, text=True,
    )
    assert run.returncode == 2
    assert "batch:" in run.stderr and "Traceback" not in run.stderr


def test_the_target_of_an_entry_reaches_mutate(tmp_path):
    toy_project(tmp_path)
    # The mutation breaks a test, but the entry names one that does not exist.
    batch = '[{"file": "sums.py", "old_value": "return a + b\\n", "new_value": "return a - b\\n", "target": "no_such_test"}]'
    run = batch_of(tmp_path, batch)
    assert run.returncode == 2
    assert "proves_nothing" in run.stdout and "no_such_test" in run.stdout


@pytest.mark.parametrize("option", (("--occurrence", "1"), ("--target", "x")))
def test_a_batch_with_a_loose_option_is_a_usage_error(tmp_path, option):
    toy_project(tmp_path)
    run = batch_of(tmp_path, "[]", *option)
    assert run.returncode == 2
    assert "--batch cannot be combined" in run.stderr


def test_a_batch_with_non_ascii_text_is_read_as_utf8(tmp_path):
    (tmp_path / "test_sums.py").write_text(
        'from label import label\n\n\ndef test_label():\n    assert label() == "café"\n',
        encoding="utf-8",
    )
    (tmp_path / "label.py").write_text('def label():\n    return "café"\n', encoding="utf-8")
    file = tmp_path / "batch.txt"
    file.write_text(
        '[{"file": "label.py", "old_value": "café", "new_value": "café2"}]', encoding="utf-8"
    )
    run = subprocess.run(
        [
            sys.executable, "-m", "tests.support.mutate", "--batch", str(file),
            "--root", str(tmp_path), "--", *pytest_of(tmp_path),
        ],
        cwd=mutate_module.ROOT, capture_output=True, text=True,
        env={**os.environ, "PYTHONUTF8": "0", "LC_ALL": "C", "LANG": "C"},
    )
    assert run.returncode == 0, run.stdout + run.stderr
