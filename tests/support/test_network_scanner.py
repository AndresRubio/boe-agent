"""`tests.support.network_scanner` on loose fragments, and the rule that `domain/` imports only
the standard library, and nothing of it that reaches the network.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tests.support.network_scanner import (
    NETWORK_PACKAGE,
    NETWORK_SEGMENTS,
    imported_network_names,
)
from tests.support.imports import imports

ROOT = Path(__file__).resolve().parents[2]

#: The forms of import a weaker rule let through, among them aliased, relative and `socket`.
FORBIDDEN_SHAPES = [
    "import httpx",
    "import boe_agent.network.client",
    "from boe_agent.network import client",
    "from boe_agent.network.client import Client",
    "from .http import Client",
    "from boe_agent.network.client import Client as _c",
    "from ..network import client",
    "import socket",
    "from socket import socket as _sock",
    "import http.client",
]


class TestDetectedShapes:
    @pytest.mark.parametrize("fragment", FORBIDDEN_SHAPES)
    def test_every_forbidden_shape_is_detected(self, fragment):
        assert imported_network_names(fragment) != []

    def test_the_three_socket_and_http_shapes_are_detected_together(self):
        """A name imported twice, here `socket`, comes out once."""
        code = "import socket\nfrom socket import socket as _sock\nimport http.client\n"
        assert imported_network_names(code) == ["http.client", "socket"]


class TestAllowedShapes:
    """Legitimate code that only looks like a forbidden shape, so that matching a substring
    instead of a segment goes red."""

    @pytest.mark.parametrize(
        "fragment",
        [
            "import re",
            "import psycopg",
            "from pathlib import Path",
            "from boe_agent.db import redacted_pages, versioned_grants",
            "from decimal import Decimal",
            "import my_httpx_wrapper",
            "from package import httpxutil",
            "import socketio",
            "from acme.sockets import Factory",
        ],
    )
    def test_an_import_that_does_not_use_the_network_is_not_flagged(self, fragment):
        assert imported_network_names(fragment) == []

    def test_production_modules_that_must_not_use_the_network_pass_clean(self):
        """A store never goes to the network, the download loops live in `commands/`, and the two
        projections read L0 and write L1 without asking anyone."""
        import pkgutil

        from boe_agent import db
        from boe_agent.commands import project, project_boe

        paths = [Path(project.__file__), Path(project_boe.__file__)]
        paths += [Path(db.__path__[0]) / f"{m.name}.py" for m in pkgutil.iter_modules(db.__path__)]
        assert len(paths) > 5
        for path in paths:
            code = path.read_text(encoding="utf-8")
            assert imported_network_names(code) == [], (
                f"{path.name} imports a network name: neither `db/` nor a projection uses it"
            )


class TestSharedConstant:
    def test_the_constant_is_the_expected_set(self):
        assert NETWORK_SEGMENTS == {"http", "httpx", "socket"}


class TestGuardDoesNotDependOnModuleName:
    """The rule follows the package: `network/` is the only layer that may open a socket,
    whatever its modules are called."""

    @pytest.mark.parametrize(
        "module", ["client", "http", "transport_double", "whatever_comes_next"]
    )
    def test_any_module_of_the_network_package_is_caught(self, module):
        assert imported_network_names(f"import {NETWORK_PACKAGE}.{module}")
        assert imported_network_names(
            f"from {NETWORK_PACKAGE}.{module} import Client"
        )
        assert imported_network_names(f"from {NETWORK_PACKAGE} import {module}")

    def test_a_package_that_only_starts_the_same_is_not_caught(self):
        """`boe_agent.networking` starts like the package and is another one. The second line is
        the positive control: a scanner that catches nothing would pass the first."""
        assert imported_network_names("import boe_agent.networking") == []
        assert imported_network_names("import boe_agent.network.action") != []

    def test_any_last_network_segment_is_caught_even_outside_the_package(self):
        """A false positive on the safe side: `from ..network import client` reaches the scanner
        looking the same, and a false negative would let a socket through."""
        assert imported_network_names("from foo import network") != []


#: `domain/`, and the package its relative imports resolve against.
DOMAIN_ROOT = ROOT / "src" / "boe_agent" / "domain"
DOMAIN_PACKAGE = "boe_agent.domain"


def _excess_in_domain(code: str, package: str = DOMAIN_PACKAGE) -> list[str]:
    """What a `domain/` module may not import: anything outside the standard library and
    `boe_agent.domain`, and nothing of the library that uses the network."""
    outside = [
        f"{i.line}: {i.name}"
        for i in imports(code, package)
        if not (
            i.name == "boe_agent.domain"
            or i.name.startswith("boe_agent.domain.")
            or i.name.split(".")[0] in sys.stdlib_module_names
        )
    ]
    return outside + [f"network: {n}" for n in imported_network_names(code)]


class TestDomainImportsOnlyStdlib:
    """`domain/` is the leaf of the import graph. Imports inside functions and relative ones
    count, and `socket` is in the standard library, so the scanner runs too."""

    def test_each_domain_module_imports_only_the_stdlib_and_no_network(self):
        paths = sorted(DOMAIN_ROOT.rglob("*.py"))
        assert len(paths) > 5, paths
        offenders = {
            str(path.relative_to(ROOT)): excess
            for path in paths
            if (excess := _excess_in_domain(path.read_text(encoding="utf-8")))
        }
        assert offenders == {}

    @pytest.mark.parametrize(
        "code",
        [
            "import psycopg\n",
            "def f():\n    import psycopg\n",
            "class C:\n    from boe_agent.db import connection\n",
            "from ..network import client\n",
            "def f():\n    from ..network import client\n",
            "from .. import sources\n",
            "import socket\n",
            "def f():\n    import http.client\n",
        ],
    )
    def test_the_guard_sees_every_shape(self, code):
        assert _excess_in_domain(code) != []

    @pytest.mark.parametrize(
        "code",
        [
            "from __future__ import annotations\n",
            "import re\nfrom datetime import date\n",
            "from . import nif\n",
            "from .errors import IngestError\n",
            "from boe_agent.domain.mask import MASK_PATTERN\n",
        ],
    )
    def test_and_it_lets_through_what_is_domain_or_stdlib(self, code):
        assert _excess_in_domain(code) == []
