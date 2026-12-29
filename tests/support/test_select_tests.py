"""Which tests `select_tests` chooses for a change, and where it reads the change from."""

import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

from tests.support.dependencies import reach, graph
from tests.support.select_tests import WHOLE_SUITE, Selection, changes, decide, choose, main, pytest_command

ROOT = Path(__file__).resolve().parents[2]

TREE = {
    "src/boe_agent/__init__.py": "",
    "src/boe_agent/network/__init__.py": "",
    "src/boe_agent/network/client.py": "",
    "src/boe_agent/web/__init__.py": "",
    "src/boe_agent/web/app.py": "from ..network import client\n",
    "src/boe_agent/web/templates/base.html": "",
    "tests/__init__.py": "",
    "tests/guards/test_layers.py": "",
    "tests/support/test_entry_points.py": "",
    "tests/network/test_client.py": "from boe_agent.network import client\n",
    "tests/web/test_app.py": "from boe_agent.web import app\n",
    "tests/web/test_another.py": "import boe_agent.web\n",
    "tests/web/test_imports_another.py": "from tests.network.test_client import something\n",
    "tests/domain/test_nif.py": "",
    "tests/domain/test_routes.py": 'R = ROOT / "src" / "boe_agent"\n',
    "tests/domain/test_docs.py": 'R = ROOT / "docs" / "testing.md"\n',
    "tests/bdd/test_flow.py": "",
    "tests/domain/test_migrations.py": 'R = ROOT / "migrations"\n',
    "tests/domain/test_mac.py": 'R = ROOT / "deploy" / "mac"\n',
    "tests/network/test_data.py": 'PACKAGE = "boe_agent.data"\n',
    "src/boe_agent/data/__init__.py": "",
    "tests/bdd/features/flow.feature": "",
    "docs/testing.md": "",
    "migrations/0001_x.sql": "",
    "deploy/mac/x.sh": "",
}

GUARDS = ("tests/support/test_entry_points.py", "tests/guards/test_layers.py")


@pytest.fixture
def g(tmp_path):
    for path, text in TREE.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    return graph(tmp_path)


def chosen(g, *changed: str) -> set[str]:
    selection = decide(list(changed), g)
    assert selection.files is not None, selection.reason
    return set(selection.files)


class TestWholeSuite:
    @pytest.mark.parametrize("changed", ["pyproject.toml", "uv.lock", "tests/fixtures/boe/a.xml"])
    def test_what_the_graph_does_not_see_runs_everything(self, g, changed):
        selection = decide(["docs/a.md", changed], g)
        assert selection.files is None
        assert changed in selection.reason

    @pytest.mark.parametrize("changed", ["docker-compose.yml", "scripts/other.sh", "tests/odd.txt"])
    def test_a_file_in_an_unknown_area_runs_everything(self, g, changed):
        assert decide([changed], g).files is None


class TestSomeFiles:
    @pytest.mark.parametrize("changed", ["AGENTS.md", "docs/superpowers/plans/x.md", ".github/workflows/c.yml",
                                         ".githooks/pre-commit", ".python-version", "LICENSE"])
    def test_prose_and_what_pins_checks_run_the_guards(self, g, changed):
        assert chosen(g, changed) == set(GUARDS)

    def test_with_no_changes_the_guards_run(self, g):
        assert chosen(g) == set(GUARDS)

    def test_a_module_chooses_whoever_reaches_it(self, g):
        assert chosen(g, "src/boe_agent/network/client.py") == {
            *GUARDS, "tests/network/test_client.py", "tests/web/test_app.py", "tests/domain/test_routes.py",
            "tests/web/test_imports_another.py"}

    def test_a_changed_test_file_is_chosen(self, g):
        assert chosen(g, "tests/domain/test_nif.py") == {*GUARDS, "tests/domain/test_nif.py"}

    def test_a_changed_test_file_chooses_whoever_imports_it(self, g):
        assert "tests/web/test_imports_another.py" in chosen(g, "tests/network/test_client.py")

    def test_a_file_that_cannot_be_read_runs_everything(self, g, tmp_path):
        (tmp_path / "src" / "boe_agent" / "broken.py").write_text("def (:\n")
        selection = choose(tmp_path, ["src/boe_agent/broken.py"])
        assert selection.files is None
        assert "src/boe_agent/broken.py" in selection.reason

    def test_a_deleted_test_file_is_not_chosen(self, g):
        assert chosen(g, "tests/domain/test_deleted.py") == set(GUARDS)

    def test_a_deleted_module_chooses_whoever_imported_it(self, g):
        assert "tests/network/test_client.py" in chosen(g, "src/boe_agent/network/client.py")
        graph_without = {path: e for path, e in g.items() if path != "src/boe_agent/network/client.py"}
        assert "tests/network/test_client.py" in chosen(graph_without, "src/boe_agent/network/client.py")

    def test_a_template_chooses_whoever_imports_its_package(self, g):
        assert chosen(g, "src/boe_agent/web/templates/base.html") == {
            *GUARDS, "tests/web/test_app.py", "tests/web/test_another.py", "tests/domain/test_routes.py"}

    def test_a_feature_chooses_its_test_folder(self, g):
        assert chosen(g, "tests/bdd/features/flow.feature") == {*GUARDS, "tests/bdd/test_flow.py"}

    def test_a_written_path_chooses_whoever_reads_it(self, g):
        assert chosen(g, "docs/testing.md") == {*GUARDS, "tests/domain/test_docs.py"}

    def test_the_rest_of_the_testing_page_list_goes_through_the_graph(self, g):
        assert chosen(g, "tests/conftest.py") == set(g) - {r for r in g if "test_" not in r}
        assert chosen(g, "migrations/0047_x.sql") == {*GUARDS, "tests/domain/test_migrations.py"}
        assert chosen(g, "src/boe_agent/data/a.csv") == {
            *GUARDS, "tests/network/test_data.py", "tests/domain/test_routes.py"}
        assert chosen(g, "deploy/mac/x.sh") == {*GUARDS, "tests/domain/test_mac.py"}

    def test_the_aws_deploy_reminds_of_its_own_suite(self, g):
        assert "deploy/aws run pytest" in decide(["deploy/aws/infra.py"], g).reason
        assert "deploy/aws" not in decide(["deploy/mac/x.sh"], g).reason

    def test_the_reason_counts_the_chosen_files(self, g):
        assert decide(["tests/domain/test_nif.py"], g).reason == "3 of 13 test files"


def test_in_the_real_tree_a_change_chooses_every_test_that_reaches_it():
    """Changing a file a test reaches, or a path under a prefix it reaches, chooses that
    test, unless the change runs the whole suite."""
    real_graph = graph(ROOT)
    who_reaches_it: dict[str, set[str]] = defaultdict(set)
    for test_file in (r for r in real_graph if Path(r).name.startswith("test_")):
        reaches = reach(real_graph, test_file)
        for file in reaches.files.intersection(real_graph):
            who_reaches_it[file].add(test_file)
        for prefix in reaches.prefixes:
            who_reaches_it[prefix].add(test_file)
            if (ROOT / prefix).is_dir():
                who_reaches_it[f"{prefix}/new"].add(test_file)
    missed = {}
    for changed, suite_files in who_reaches_it.items():
        picked = decide([changed], real_graph).files
        if picked is not None and suite_files - set(picked):
            missed[changed] = sorted(suite_files - set(picked))
    assert missed == {}


#: What docs/testing.md sends to the whole suite and the tool follows through the graph.
SEEN_BY_GRAPH = {"tests/conftest.py", "tests/support/", "migrations/", "src/boe_agent/data/", "deploy/"}


def test_the_whole_suite_list_comes_from_the_testing_page():
    """A new entry in the page forces a decision on which side it goes."""
    text = (ROOT / "docs" / "testing.md").read_text(encoding="utf-8")
    [sentence] = [s for s in re.split(r"(?<=\.)\s", " ".join(text.split()))
                  if "skips the ladder and runs the full suite" in s]
    assert set(re.findall(r"`([^`]+)`", sentence)) == set(WHOLE_SUITE) | SEEN_BY_GRAPH


class TestCommand:
    def test_the_whole_suite_names_no_files(self):
        assert pytest_command(Selection(None, "x"), ["-n", "auto"])[3:] == ["-n", "auto"]

    def test_some_files_go_before_the_arguments(self):
        command = pytest_command(Selection(("tests/a.py",), "x"), ["-q"])
        assert command == [sys.executable, "-m", "pytest", "tests/a.py", "-q"]


def git(repo: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
                   check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    for name in ("a", "b", "c", "e"):
        (tmp_path / name).write_text("1")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "branch")
    (tmp_path / "a").write_text("2")
    git(tmp_path, "commit", "-q", "-am", "a")
    git(tmp_path, "checkout", "-q", "main")
    (tmp_path / "only_on_main").write_text("1")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "main moves on")
    git(tmp_path, "checkout", "-q", "branch")
    (tmp_path / "b").write_text("2")
    git(tmp_path, "add", "b")
    (tmp_path / "c").write_text("2")
    (tmp_path / "d").write_text("1")
    (tmp_path / "e").unlink()
    return tmp_path


class TestChanges:
    def test_it_combines_branch_index_tree_new_and_deleted_files(self, repo):
        assert changes(repo, "main") == ["a", "b", "c", "d", "e"]

    def test_a_base_that_does_not_exist_raises(self, repo):
        with pytest.raises(ValueError, match="no_such_base"):
            changes(repo, "no_such_base")


class TestList:
    def test_it_writes_the_chosen_files_and_runs_nothing(self, tmp_path, capsys):
        for path in ("tests/guards/test_x.py", "tests/network/test_y.py", "tests/network/test_z.py"):
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / path).write_text("")
        git(tmp_path, "init", "-q", "-b", "main")
        git(tmp_path, "add", ".")
        git(tmp_path, "commit", "-q", "-m", "base")
        (tmp_path / "tests" / "network" / "test_y.py").write_text("x = 1\n")
        assert main(["main", "--list", "--root", str(tmp_path)]) == 0
        output = capsys.readouterr()
        assert output.out.split() == ["tests/guards/test_x.py", "tests/network/test_y.py"]
        assert "2 of 3" in output.err

    def test_the_whole_suite_is_written_as_tests(self, repo, capsys):
        assert main(["main", "--list", "--root", str(repo)]) == 0
        output = capsys.readouterr()
        assert output.out.split() == ["tests"]
        assert "whole suite" in output.err
