"""The route SQL of `0027` cannot import Python, so it carries literals; these tie them
to the code. Each reads the LAST definition of its object, so a migration that
redefines it goes through here. No database.
"""

from __future__ import annotations

import re

from boe_agent.domain.route_classifier import _RULES, VERSION
from boe_agent.domain.award_route import CLASSES
from tests.support.migration_text import (
    view_body,
    constraint_literals,
    constraint_definition,
    last_migration_with_view,
)

CLASS_CHECK = "call_routes_class_is_one_of_four"


def _raw(path) -> str:
    return path.read_text(encoding="utf-8")


class TestTheTable:
    def test_the_class_check_is_the_four_of_classes(self):
        assert sorted(constraint_literals(*constraint_definition(CLASS_CHECK))) == sorted(CLASSES)


class TestTheServedVersion:
    def test_the_literal_is_the_code_version(self):
        path = last_migration_with_view("v_call_route")
        body = view_body(_raw(path), "v_call_route")
        assert re.findall(r"\bversion\s*=\s*'([^']*)'", body) == [VERSION], (
            "`v_call_route` does not serve `route_classifier.VERSION`: a new version"
            " needs the migration that recreates the view"
        )


class TestTheRangeInText:
    def _body(self) -> str:
        path = last_migration_with_view("v_metric_route")
        return view_body(_raw(path), "v_metric_route")

    def test_the_classes_are_those_of_classes(self):
        assert set(re.findall(r"\broute_class\s*=\s*'([^']*)'", self._body())) == CLASSES

    def test_the_named_rules_exist_in_the_classifier(self):
        rules = set(re.findall(r"\brule\s*=\s*'([^']*)'", self._body()))
        assert rules == {"R5", "R6"}
        assert rules <= {name for name, _, _ in _RULES}
