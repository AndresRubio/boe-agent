"""The closed list of hard stops.

`HardStop` names the failures that are a bug of ours, and an unattended run stops its source
on one, so the list does not grow or shrink unless someone decides it here.
"""

import importlib
import pkgutil

import boe_agent
from boe_agent.domain.errors import HardStop

#: `EmptyDimension` and `ShrunkDimension` serve all three dimensions, told by the message.
THE_SEVEN = frozenset({
    "boe_agent.db.redacted_pages.NaturalPersonInL0",
    "boe_agent.db.redacted_pages.AlteredContent",
    "boe_agent.parsing.grants.NaturalPersonInL1",
    "boe_agent.db.dimension.EmptyDimension",
    "boe_agent.db.dimension.ShrunkDimension",
    "boe_agent.db.entities.InconsistentDimension",
    "boe_agent.db.versioned_grants.InconsistentRow",
})


def _all_modules() -> list[str]:
    return [m.name for m in pkgutil.walk_packages(boe_agent.__path__, prefix="boe_agent.")]


def _subclasses(route_class: type) -> set[type]:
    direct = set(route_class.__subclasses__())
    return direct.union(*(_subclasses(child) for child in direct))


def test_the_walk_reaches_the_packages_that_define_stops():
    """With a wrong path nothing would be imported and the comparison below would fail
    without saying why."""
    assert {
        "boe_agent.db.buyers",
        "boe_agent.parsing.grants",
        "boe_agent.commands.queue",
    } <= set(_all_modules())


def test_the_hard_stops_are_exactly_the_seven():
    for name in _all_modules():
        importlib.import_module(name)
    # Only `boe_agent`'s: under xdist another test's own subclass shares the process.
    found = {
        f"{route_class.__module__}.{route_class.__qualname__}"
        for route_class in _subclasses(HardStop)
        if route_class.__module__.startswith("boe_agent.")
    }
    assert found == THE_SEVEN
