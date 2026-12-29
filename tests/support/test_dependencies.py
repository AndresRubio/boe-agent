"""The edges `dependencies` takes from a file and the reach it follows through them.

Each test writes a small tree or passes code as text, so none depends on the repository.
"""

from pathlib import Path

from tests.support.dependencies import Edges, reach, edges, graph

ROOTS = frozenset({"src", "docs", "tests", "AGENTS.md"})


def edges_of(code: str, path: str = "tests/x/test_a.py") -> Edges:
    return edges(path, code, ROOTS)


class TestImports:
    def test_an_import_reaches_the_module_and_its_packages(self):
        files = edges_of("from boe_agent.network.client import Client\n").files
        assert {"src/boe_agent/network/client.py", "src/boe_agent/network/__init__.py",
                "src/boe_agent/__init__.py"} <= files

    def test_an_import_inside_a_function_counts(self):
        assert "src/boe_agent/web/app.py" in edges_of("def f():\n    import boe_agent.web.app\n").files

    def test_a_relative_import_resolves_against_the_package(self):
        files = edges_of("from ..db import dossier\n", "src/boe_agent/web/app.py").files
        assert "src/boe_agent/db/dossier.py" in files

    def test_an_import_from_tests_reaches_the_test_file(self):
        assert "tests/support/chunks.py" in edges_of("from tests.support.chunks import SHARD_VARIABLE\n").files

    def test_stdlib_and_third_party_modules_give_no_edges(self):
        assert edges_of("import os\nimport pytest\nfrom psycopg import sql\n").files == edges_of("").files

    def test_a_file_reaches_the_init_files_of_its_folders(self):
        assert {"tests/x/__init__.py", "tests/__init__.py"} <= edges_of("").files


class TestNamesInStrings:
    def test_a_python_m_command_reaches_the_command(self):
        code = 'COMMAND = ["python", "-m", "boe_agent.commands.web"]\n'
        assert "src/boe_agent/commands/web.py" in edges_of(code).files

    def test_a_monkeypatch_target_reaches_its_module(self):
        code = 'def test(m):\n    m.setattr("boe_agent.network.client.time.sleep", None)\n'
        assert "src/boe_agent/network/client.py" in edges_of(code).files

    def test_a_name_inside_a_sentence_counts(self):
        assert "src/boe_agent/commands/web.py" in edges_of('X = "uv run python -m boe_agent.commands.web"\n').files

    def test_a_docstring_gives_no_edges(self):
        code = '"""Reads boe_agent.db.dossier."""\n\ndef f():\n    """And boe_agent.db.reading."""\n'
        assert edges_of(code).files == edges_of("").files


class TestPathsInStrings:
    def test_a_chain_of_slashes_is_joined(self):
        code = 'R = ROOT / "src" / "boe_agent" / "domain" / "nif.py"\n'
        assert edges_of(code).prefixes == {"src/boe_agent/domain/nif.py"}

    def test_a_string_with_slashes_inside_counts(self):
        assert edges_of('R = ROOT / "docs/sources/boe.md"\n').prefixes == {"docs/sources/boe.md"}

    def test_a_loose_string_with_slashes_counts(self):
        assert edges_of('R = Path("docs/a.md")\n').prefixes == {"docs/a.md"}

    def test_a_variable_breaks_the_chain(self):
        assert edges_of('R = ROOT / "src" / name / "x.py"\n').prefixes == {"src"}

    def test_a_file_at_the_root_counts(self):
        assert edges_of('R = ROOT / "AGENTS.md"\n').prefixes == {"AGENTS.md"}

    def test_what_does_not_start_at_the_root_does_not_count(self):
        assert edges_of('R = HERE / "templates" / "a.html"\nS = "a/b"\n').prefixes == set()

    def test_a_pattern_is_cut_at_its_first_wildcard(self):
        assert edges_of('R = ROOT / "docs" / "boe" / "*.xml"\nS = "docs/a?/b"\n').prefixes == {"docs/boe", "docs"}

    def test_a_docstring_with_paths_does_not_count(self):
        assert edges_of('"""Reads docs/a.md."""\n').prefixes == set()


def write(root: Path, files: dict[str, str]) -> None:
    for path, code in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(code, encoding="utf-8")


class TestReach:
    def test_the_reach_follows_the_imports_of_the_helpers(self, tmp_path):
        write(tmp_path, {
            "tests/web/test_a.py": "from tests.web.help_text import x\n",
            "tests/web/help_text.py": "from boe_agent.web import app\n",
            "src/boe_agent/web/app.py": "from ..db import dossier\n",
            "src/boe_agent/db/dossier.py": "",
        })
        assert "src/boe_agent/db/dossier.py" in reach(graph(tmp_path), "tests/web/test_a.py").files

    def test_a_conftest_counts_for_the_tests_in_its_folder_and_below(self, tmp_path):
        write(tmp_path, {
            "tests/web/conftest.py": "import boe_agent.db.connection\n",
            "tests/web/sub/test_a.py": "",
            "tests/network/test_b.py": "",
        })
        g = graph(tmp_path)
        assert "src/boe_agent/db/connection.py" in reach(g, "tests/web/sub/test_a.py").files
        assert "src/boe_agent/db/connection.py" not in reach(g, "tests/network/test_b.py").files

    def test_the_prefixes_of_a_helper_reach_the_test(self, tmp_path):
        write(tmp_path, {
            "tests/x/test_a.py": "import tests.x.help_text\n",
            "tests/x/help_text.py": 'R = ROOT / "docs" / "a.md"\n',
            "docs/a.md": "",
        })
        assert reach(graph(tmp_path), "tests/x/test_a.py").prefixes == {"docs/a.md"}

    def test_an_import_cycle_terminates(self, tmp_path):
        write(tmp_path, {
            "tests/x/test_a.py": "import boe_agent.a\n",
            "src/boe_agent/a.py": "import boe_agent.b\n",
            "src/boe_agent/b.py": "import boe_agent.a\n",
        })
        assert "src/boe_agent/b.py" in reach(graph(tmp_path), "tests/x/test_a.py").files

    def test_the_graph_takes_the_repository_roots(self, tmp_path):
        write(tmp_path, {"tests/x/test_a.py": 'R = ROOT / "NOTES.txt"\n', "NOTES.txt": ""})
        assert reach(graph(tmp_path), "tests/x/test_a.py").prefixes == {"NOTES.txt"}
