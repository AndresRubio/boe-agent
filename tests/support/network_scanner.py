"""The one definition of which imported name counts as using the network.

One definition because two copies drift: a weaker one, which looked at the last segment
only and had no `socket`, let `import socket`, an aliased `socket` and `import
http.client` through. Standard library only, so any test file can import it.
"""

from __future__ import annotations

import ast

#: Library names that mean "this can talk to the network": the third party client, the
#: standard `http` and the transport under both.
NETWORK_SEGMENTS = frozenset({"http", "httpx", "socket"})

#: The project's only layer that may open a socket (docs/architecture.md). The rule looks at
#: the package and not at a module name, which a rename would slip past.
NETWORK_PACKAGE = "boe_agent.network"

#: For relative imports: `from ..network import client` leaves `node.module` as `"network"`.
NETWORK_PACKAGE_SEGMENT = NETWORK_PACKAGE.rsplit(".", 1)[-1]


def imported_network_names(source_code: str) -> list[str]:
    """The names `source_code` imports that use the network, in any import form.

    It reads `alias.name`, never `alias.asname`: an aliased `socket` is still the real class,
    which patching the module attribute does not reach.
    """
    tree = ast.parse(source_code)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module)
            names.update(alias.name for alias in node.names)

    def _is_network(name: str) -> bool:
        segments = name.split(".")
        # A library, by its first or last segment.
        if NETWORK_SEGMENTS & {segments[0], segments[-1]}:
            return True
        # The project's client, by its package.
        if name == NETWORK_PACKAGE or name.startswith(f"{NETWORK_PACKAGE}."):
            return True
        return segments[-1] == NETWORK_PACKAGE_SEGMENT

    return sorted(name for name in names if _is_network(name))
