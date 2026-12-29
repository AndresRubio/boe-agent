"""Mutation check: change a piece of code, run pytest and say whether a test noticed.

    uv run python -m tests.support.mutate FILE OLD NEW [--occurrence N] \\
        [--target TEXT] -- <pytest arguments>
    uv run python -m tests.support.mutate --batch BATCH -- <pytest arguments>

The last line is the verdict and the exit code follows it: `caught` 0, `survives` 1,
`proves_nothing` 2. BATCH is one Python literal, read without executing it: a list of
dicts with `file`, `old_value`, `new_value` and optionally `target` and `occurrence`.
A batch prints the entries not caught and a summary, and exits with the worst code.
A FILE in another project of the repository (`deploy/aws`) runs that project's pytest
in its folder, so the pytest paths are relative to it. Standard library only.
"""

from dataclasses import dataclass
from pathlib import Path
import argparse
import ast
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]

CAUGHT = "caught"
SURVIVES = "survives"
PROVES_NOTHING = "proves_nothing"

EXIT_CODES = {CAUGHT: 0, SURVIVES: 1, PROVES_NOTHING: 2}


@dataclass(frozen=True)
class Result:
    verdict: str
    reason: str
    failed: tuple[str, ...] = ()
    output: str = ""  # pytest's own output, to see why nothing was proved

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.verdict]


def _cases(xml_path: str) -> list[ET.Element]:
    """The tests that ran: a skipped one says nothing about the mutation."""
    cases = ET.parse(xml_path).getroot().iter("testcase")
    return [c for c in cases if c.find("skipped") is None]


def _id(case: ET.Element) -> str:
    return f"{case.get('classname', '')}::{case.get('name', '')}"


def _fails(case: ET.Element) -> bool:
    return case.find("failure") is not None or case.find("error") is not None


def _mutated(original: bytes, old_value: bytes, new_value: bytes, occurrence: int | None) -> bytes | str:
    """The mutated bytes, or why `old_value` does not appear as many times as it must."""
    found = original.count(old_value) if old_value else 0
    if occurrence is None:
        if found != 1:
            return f"the text to change appears {found} times and must appear exactly once (use --occurrence N)"
        return original.replace(old_value, new_value)
    if occurrence < 1 or found < occurrence:
        return f"occurrence {occurrence} was asked for and the text appears {found} times"
    position = -1
    for _ in range(occurrence):
        position = original.index(old_value, position + 1)
    return original[:position] + new_value + original[position + len(old_value) :]


def project_of(path: Path, root: Path) -> Path:
    """The folder of the pyproject.toml closest to `path` below `root`, or `root`."""
    for folder in path.parents:
        if folder == root or root not in folder.parents:
            return root
        if (folder / "pyproject.toml").is_file():
            return folder
    return root


def pytest_command(project_dir: Path, root: Path) -> list[str]:
    """How to run pytest in `project_dir`. uv outside the root, because the root's Python lacks
    another project's dependencies (pulumi, in `deploy/aws`)."""
    if project_dir == root:
        return [sys.executable, "-m", "pytest"]
    return ["uv", "--directory", str(project_dir), "run", "--frozen", "python", "-m", "pytest"]


def mutate(
    file: Path | str,
    old_value: str,
    new_value: str,
    *,
    occurrence: int | None = None,
    target: str | None = None,
    pytest_arguments: list[str],
    root: Path = ROOT,
) -> Result:
    """Replaces `old_value` with `new_value` in `file`, runs pytest and restores the file."""
    root = root.resolve()
    path = (root / file).resolve()
    project_dir = project_of(path, root)
    environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if project_dir != root:
        # Under `uv run` the root's environment is active, and it is not this project's.
        environment.pop("VIRTUAL_ENV", None)
    state = path.stat()  # before reading, which moves the atime
    original = path.read_bytes()
    mutated = _mutated(original, old_value.encode(), new_value.encode(), occurrence)
    if isinstance(mutated, str):
        return Result(PROVES_NOTHING, mutated)
    with tempfile.TemporaryDirectory() as folder:
        xml = os.path.join(folder, "junit.xml")
        path.write_bytes(mutated)
        # pytest validates a .pyc by size and mtime in seconds, so a change of the same
        # size within the same second would run the original's bytecode.
        os.utime(path, ns=(state.st_atime_ns, state.st_mtime_ns + 2_000_000_000))
        try:
            process = subprocess.run(
                [*pytest_command(project_dir, root), *pytest_arguments, f"--junitxml={xml}"],
                cwd=project_dir,
                env=environment,
                capture_output=True,
                text=True,
            )
        finally:
            path.write_bytes(original)
            os.utime(path, ns=(state.st_atime_ns, state.st_mtime_ns))
        cases = _cases(xml) if os.path.exists(xml) else []
    code = process.returncode
    output = process.stdout + process.stderr
    if code == 5 or (code == 0 and not cases):
        return Result(PROVES_NOTHING, "pytest selected no test", output=output)
    if code not in (0, 1):
        return Result(
            PROVES_NOTHING,
            f"pytest exited with code {code}: a collection, import or usage error",
            output=output,
        )
    if not cases:
        # Exit 1 without a report is not a failing test: pytest never started, for
        # instance because the environment does not have it.
        return Result(
            PROVES_NOTHING,
            f"the command exited with code {code} and left no test case: pytest never ran",
            output=output,
        )
    failed = tuple(_id(c) for c in cases if _fails(c))
    if target is not None:
        if not any(target in _id(c) for c in cases):
            return Result(
                PROVES_NOTHING, f"none of the selected tests contains {target!r}", output=output
            )
        on_target = tuple(i for i in failed if target in i)
        if failed and not on_target:
            return Result(
                SURVIVES,
                f"the target test {target!r} passes; others fail: {', '.join(failed)}",
            )
        failed = on_target
    if failed:
        return Result(CAUGHT, f"{len(failed)} failing test(s)", failed)
    return Result(SURVIVES, "every test passes")


BATCH_KEYS = {"file", "old_value", "new_value", "target", "occurrence"}
REQUIRED_BATCH_KEYS = {"file", "old_value", "new_value"}


def read_batch(path: Path | str) -> list[dict[str, object]]:
    """The entries of a batch file, read with `literal_eval` so that nothing in it runs.

    Raises ValueError with the reason when the file is malformed."""
    try:
        value = ast.literal_eval(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, SyntaxError, MemoryError, RecursionError) as error:
        raise ValueError(f"cannot read the batch {path}: {error}") from error
    if not isinstance(value, list) or not value:
        raise ValueError("the batch must be a list of at least one dict")
    for position, entry in enumerate(value, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"entry {position}: not a dict")
        missing = REQUIRED_BATCH_KEYS - entry.keys()
        unknown = entry.keys() - BATCH_KEYS
        if missing or unknown:
            raise ValueError(f"entry {position}: missing {sorted(missing)}, unknown {sorted(unknown)}")
        for key in REQUIRED_BATCH_KEYS | {"target"}:
            if key in entry and not isinstance(entry[key], str):
                raise ValueError(f"entry {position}: `{key}` must be text")
        occurrence = entry.get("occurrence")
        if occurrence is not None and (isinstance(occurrence, bool) or not isinstance(occurrence, int)):
            raise ValueError(f"entry {position}: `occurrence` must be an integer")
    return value


def run_batch(
    entries: list[dict[str, object]], pytest_arguments: list[str], root: Path = ROOT
) -> int:
    """Runs each entry through `mutate`, printing the ones not caught and then a summary."""
    tallies = {CAUGHT: 0, SURVIVES: 0, PROVES_NOTHING: 0}
    for position, entry in enumerate(entries, 1):
        target = entry.get("target")
        occurrence = entry.get("occurrence")
        result = mutate(
            str(entry["file"]), str(entry["old_value"]), str(entry["new_value"]),
            occurrence=occurrence if isinstance(occurrence, int) else None,
            target=target if isinstance(target, str) else None,
            pytest_arguments=pytest_arguments, root=root,
        )
        tallies[result.verdict] += 1
        if result.verdict != CAUGHT:
            print(
                f"{position} {entry['file']} {target or '-'}: "
                f"{result.verdict}: {result.reason}"
            )
    print(
        f"batch: {tallies[CAUGHT]} caught, {tallies[SURVIVES]} survive, "
        f"{tallies[PROVES_NOTHING]} prove nothing"
    )
    if tallies[PROVES_NOTHING]:
        return EXIT_CODES[PROVES_NOTHING]
    return EXIT_CODES[SURVIVES] if tallies[SURVIVES] else EXIT_CODES[CAUGHT]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    own, from_pytest = split_arguments(argv)
    arg_parser = argparse.ArgumentParser(
        prog="python -m tests.support.mutate",
        description="Replace OLD with NEW in FILE, run pytest (arguments after --) and say whether a test noticed.",
    )
    arg_parser.add_argument("file", nargs="?", metavar="FILE")
    arg_parser.add_argument("old_value", nargs="?", metavar="OLD")
    arg_parser.add_argument("new_value", nargs="?", metavar="NEW")
    arg_parser.add_argument("--batch", type=Path, help="file holding a list of mutations")
    arg_parser.add_argument("--occurrence", type=int, help="which appearance of OLD (1 is the first)")
    arg_parser.add_argument("--target", help="text the id of the failing test must contain")
    arg_parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = arg_parser.parse_args(own)
    loose = [args.file, args.old_value, args.new_value]
    if args.batch is not None:
        if any(x is not None for x in loose) or args.occurrence is not None or args.target is not None:
            arg_parser.error("--batch cannot be combined with FILE OLD NEW, --occurrence or --target")
        try:
            entries = read_batch(args.batch)
        except ValueError as error:
            print(f"batch: {error}", file=sys.stderr)
            return EXIT_CODES[PROVES_NOTHING]
        return run_batch(entries, from_pytest, args.root.resolve())
    if any(x is None for x in loose):
        arg_parser.error("FILE OLD NEW are missing (or use --batch BATCH)")
    result = mutate(
        args.file, args.old_value, args.new_value,
        occurrence=args.occurrence, target=args.target,
        pytest_arguments=from_pytest, root=args.root,
    )
    # The verdict goes last, so that reading the output with `tail` keeps it.
    for id_ in result.failed:
        print(f"  {id_}")
    if result.verdict == PROVES_NOTHING and result.output:
        print("\n".join(result.output.splitlines()[-15:]))
    print(f"{result.verdict}: {result.reason}")
    return result.exit_code


def split_arguments(argv: list[str]) -> tuple[list[str], list[str]]:
    """Splits this tool's arguments from pytest's at the first `--`."""
    if "--" not in argv:
        return argv, []
    i = argv.index("--")
    return argv[:i], argv[i + 1 :]


if __name__ == "__main__":
    sys.exit(main())
