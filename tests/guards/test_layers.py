"""The layer rules of docs/architecture.md over all of `src/boe_agent/`, read from imports.

Each rule is a pure function of (importing module, imported name) with a synthetic source
it must flag, so the guard cannot pass by not looking. It also checks that
`writing.open_for_writing` is the only caller of `migrations.apply`. A module name written as a
string, such as `resources.files("boe_agent.data")`, is not seen.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import NamedTuple

import pytest

from tests.support.network_scanner import NETWORK_SEGMENTS
from tests.support.imports import imports, absolute_module, module_and_package

SRC = Path(__file__).resolve().parents[2] / "src"

BELOW_COMMANDS = frozenset({"domain", "network", "sources", "parsing", "db", "chat"})
NETWORK_DOES_NOT_KNOW = frozenset({"sources", "parsing", "db", "commands", "chat", "web"})
CHAT_ONLY_IMPORTS = frozenset({"chat", "db", "domain"})
WEB_ONLY_IMPORTS = frozenset({"web", "db", "domain", "chat", "commands"})
WEB_ENTRY_POINT = "boe_agent.commands.web"


def _layer(name: str) -> str | None:
    """`domain`, `network`, ... for a `boe_agent` name, `""` for the root package, `None`
    outside the project."""
    parts = name.split(".")
    if parts[0] != "boe_agent":
        return None
    return parts[1] if len(parts) > 1 else ""


def _domain(module: str, name: str) -> str | None:
    if _layer(module) != "domain":
        return None
    layer = _layer(name)
    if layer is None:
        if name.split(".")[0] in sys.stdlib_module_names:
            return None
        return "domain/ imports only the standard library"
    if layer != "domain":
        return f"domain/ imports no other boe_agent package ({layer or 'the root'})"
    return None


def _network(module: str, name: str) -> str | None:
    if _layer(module) == "network" and _layer(name) in NETWORK_DOES_NOT_KNOW:
        return f"network/ knows no source and nothing above it: it imports {_layer(name)}/"
    return None


def _commands(module: str, name: str) -> str | None:
    if _layer(module) in BELOW_COMMANDS and _layer(name) == "commands":
        return f"nothing below commands/ imports it, and {_layer(module)}/ is below"
    return None


def _chat(module: str, name: str) -> str | None:
    layer = _layer(name)
    if _layer(module) == "chat" and layer is not None and layer not in CHAT_ONLY_IMPORTS:
        return f"chat/ imports only db/ and domain/ from boe_agent, and this is {layer or 'the root'}"
    return None


def _web(module: str, name: str) -> str | None:
    if _layer(name) == "web" and _layer(module) != "web" and module != WEB_ENTRY_POINT:
        return "only commands/web.py imports web/"
    return None


def _sources(module: str, name: str) -> str | None:
    if _layer(module) == "sources" and _layer(name) is None and name.split(".")[0] in NETWORK_SEGMENTS:
        return f"sources/ does no HTTP, which reaches it through network/, and this is {name}"
    return None


def _web_imports(module: str, name: str) -> str | None:
    layer = _layer(name)
    if _layer(module) == "web" and layer is not None and layer not in WEB_ONLY_IMPORTS:
        return f"web/ imports only db/, domain/, chat/ and commands/ from boe_agent, and this is {layer or 'the root'}"
    return None


RULES = {
    "domain": _domain,
    "network": _network,
    "commands": _commands,
    "chat": _chat,
    "web": _web,
    "sources": _sources,
    "web_imports": _web_imports,
}


class Violation(NamedTuple):
    rule: str
    module: str
    line: int
    name: str
    reason: str

    def __str__(self) -> str:
        return f"{self.module}:{self.line} imports {self.name}: {self.reason}"


def violations(module: str, package: str, code: str) -> list[Violation]:
    """Each import of `code` that breaks a rule."""
    found = []
    for imp in imports(code, package):
        for rule_name, rule in RULES.items():
            reason = rule(module, imp.name)
            if reason:
                found.append(Violation(rule_name, module, imp.line, imp.name, reason))
    return found


def _src_modules() -> list[tuple[str, str, Path]]:
    return [(*module_and_package(path, SRC), path) for path in sorted((SRC / "boe_agent").rglob("*.py"))]


class TestTheRealTree:
    def test_no_src_module_breaks_a_rule(self):
        broken = [
            str(v)
            for module, package, path in _src_modules()
            for v in violations(module, package, path.read_text(encoding="utf-8"))
        ]
        assert broken == []

    def test_the_scan_walks_every_layer_the_rules_name(self):
        """A broken path to `src/` would leave the test above checking an empty list."""
        layers = {_layer(module) for module, _, _ in _src_modules()}
        named = BELOW_COMMANDS | NETWORK_DOES_NOT_KNOW | CHAT_ONLY_IMPORTS | WEB_ONLY_IMPORTS
        assert named <= layers, named - layers


#: One synthetic source per rule it must flag, in the shapes a loose guard lets through:
#: relative, inside a function or class, and `from boe_agent import <layer>`.
FLAGGED = [
    ("domain", "boe_agent.domain.fake", "import httpx\n"),
    ("domain", "boe_agent.domain.fake", "def f():\n    import psycopg\n"),
    ("domain", "boe_agent.domain.fake", "from ..network import client\n"),
    ("domain", "boe_agent.domain.fake", "class C:\n    from .. import db\n"),
    ("domain", "boe_agent.domain.fake", "import boe_agent\n"),
    *[("network", "boe_agent.network.fake", f"from ..{layer} import something\n")
      for layer in sorted(NETWORK_DOES_NOT_KNOW)],
    ("network", "boe_agent.network.fake", "def f():\n    from boe_agent import sources\n"),
    *[
        ("commands", f"boe_agent.{layer}.fake", "from boe_agent.commands import coverage\n")
        for layer in sorted(BELOW_COMMANDS)
    ],
    ("commands", "boe_agent.db.fake", "def f():\n    from ..commands.coverage import read\n"),
    ("chat", "boe_agent.chat.fake", "from ..sources import bdns\n"),
    ("chat", "boe_agent.chat.fake", "def f():\n    from boe_agent.network.client import Client\n"),
    ("chat", "boe_agent.chat.fake", "from boe_agent import parsing\n"),
    ("web", "boe_agent.commands.other", "from boe_agent.web.app import create_app\n"),
    ("web", "boe_agent.commands.other", "def _main():\n    from ..web import app\n"),
    ("web", "boe_agent.db.fake", "from .. import web\n"),
    ("web", "boe_agent", "from . import web\n"),
    ("sources", "boe_agent.sources.fake", "import httpx\n"),
    ("sources", "boe_agent.sources.fake", "def f():\n    from http import HTTPStatus\n"),
    ("sources", "boe_agent.sources.fake", "class C:\n    import socket\n"),
    ("sources", "boe_agent.sources.fake", "import http.client as http_client\n"),
    *[
        ("web_imports", "boe_agent.web.fake", f"from ..{layer} import something\n")
        for layer in sorted({"network", "sources", "parsing"})
    ],
    ("web_imports", "boe_agent.web.fake", "def f():\n    from boe_agent.sources import bdns\n"),
    ("web_imports", "boe_agent.web.fake", "import boe_agent\n"),
]


class TestEachRuleFlagsWhatItForbids:
    @pytest.mark.parametrize(("rule", "module", "code"), FLAGGED)
    def test_the_synthetic_source_is_flagged_by_its_rule(self, rule, module, code):
        package = module if module == "boe_agent" else module.rsplit(".", 1)[0]
        assert rule in {v.rule for v in violations(module, package, code)}

    def test_every_rule_has_its_control(self):
        assert {rule for rule, _, _ in FLAGGED} == set(RULES)


#: What the rules allow and a guard cast too wide would flag.
ALLOWED = [
    ("boe_agent.commands.sweep_boe", "from boe_agent.commands import fetch_boe\n"),
    ("boe_agent.web.app", "from boe_agent.commands import search, coverage\n"),
    ("boe_agent.commands.web", "def _main():\n    from boe_agent.web.app import create_app\n"),
    ("boe_agent.commands.modelfile", "from boe_agent.commands import web\n"),
    ("boe_agent.web.layout", "from boe_agent.web.shape import Block\n"),
    ("boe_agent.web.app", "from . import links\n"),
    ("boe_agent.chat.schema", "from boe_agent.db.migrations import IncompleteSchema\n"),
    ("boe_agent.chat.flow", "from boe_agent.chat import execution\n"),
    ("boe_agent.chat.translator", "import httpx\n"),
    ("boe_agent.network.client", "import httpx\nfrom boe_agent.domain.errors import IngestError\n"),
    ("boe_agent.domain.dossier_input", "from boe_agent.domain import nif\nfrom . import mask\n"),
    ("boe_agent.domain.calendar", "from __future__ import annotations\nimport datetime\n"),
    ("boe_agent.sources.bdns", "from boe_agent.network.client import Client\nfrom urllib.parse import urlencode\n"),
    ("boe_agent.web.app", "from boe_agent.chat import flow\nfrom fastapi import FastAPI\n"),
]


class TestAndDoesNotFlagWhatItAllows:
    @pytest.mark.parametrize(("module", "code"), ALLOWED)
    def test_what_is_allowed_passes(self, module, code):
        assert violations(module, module.rsplit(".", 1)[0], code) == []

    def test_a_relative_import_leaving_the_root_is_not_silently_filed(self):
        """`from ...x import y` in `boe_agent/domain/` climbs above `boe_agent`, which Python
        rejects, and so does the guard instead of giving it a layer."""
        node = ast.parse("from ...x import y").body[0]
        with pytest.raises(ValueError):
            absolute_module(node, "boe_agent.domain")


def _who_calls_apply() -> set[str]:
    """The modules of `src/boe_agent` that call a function named `apply`, bare or as an
    attribute. Reads the syntax tree, so a call without its import counts too."""
    modules = set()
    for module, _package, path in _src_modules():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            name = (function.id if isinstance(function, ast.Name)
                    else function.attr if isinstance(function, ast.Attribute) else None)
            if name == "apply":
                modules.add(module)
    return modules


def _who_imports_apply() -> set[str]:
    """The modules that import `boe_agent.db.migrations.apply`, under any alias, which the
    calls alone miss: `import apply as x; x(conn)`."""
    return {
        module
        for module, package, path in _src_modules()
        if any(
            i.name == "boe_agent.db.migrations.apply"
            for i in imports(path.read_text(encoding="utf-8"), package)
        )
    }


class TestOnlyWritingAppliesMigrations:
    """No command writes without the run lock, which `writing.open_for_writing` takes."""

    def test_open_up_is_the_only_caller_of_apply(self):
        assert _who_calls_apply() == {"boe_agent.db.writing"}

    def test_writing_is_the_only_importer_of_apply(self):
        assert _who_imports_apply() == {"boe_agent.db.writing"}


class TestThePipelineDoesNotApplyMigrations:
    """`commands/pipeline.py` checks the schema with `migrations.state` and applies nothing,
    so it imports neither `db/writing`, which applies on opening, nor `migrations.apply`."""

    FORBIDDEN = ("boe_agent.db.writing", "boe_agent.db.migrations.apply")

    @staticmethod
    def _forbidden_for(code: str, package: str = "boe_agent.commands") -> list[str]:
        return [
            i.name
            for i in imports(code, package)
            if i.name in TestThePipelineDoesNotApplyMigrations.FORBIDDEN
            or i.name.startswith("boe_agent.db.writing.")
        ]

    def test_the_pipeline_does_not_import_writing(self):
        paths = [path for module, _, path in _src_modules() if module == "boe_agent.commands.pipeline"]
        assert len(paths) == 1, "the pipeline module was not found"
        assert self._forbidden_for(paths[0].read_text(encoding="utf-8")) == []

    @pytest.mark.parametrize("code", [
        "from boe_agent.db.writing import open_for_writing\n",
        "from boe_agent.db import writing\n",
        "import boe_agent.db.writing\n",
        "from ..db import writing\n",
        "def f():\n    from boe_agent.db.migrations import apply\n",
        "from boe_agent.db.migrations import apply as a\n",
    ])
    def test_the_guard_flags_what_it_forbids(self, code):
        assert self._forbidden_for(code) != []

    def test_the_guard_lets_status_through(self):
        assert self._forbidden_for("from boe_agent.db import migrations\n"
                                   "from boe_agent.db.migrations import state\n") == []
