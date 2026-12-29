"""`v_swept_windows` carries literal copies of the sweep's endpoint and source.

Read as text because two copies behave alike until one changes: a behaviour test seeded with the
constant would stay green while the view counted no real window.
"""

import re

from boe_agent.db.redacted_pages import SOURCE_BDNS
from boe_agent.sources.bdns import GRANTS_ENDPOINT
from tests.support.migration_text import last_migration_with_view, view_body


def _literals_of(column_name: str) -> list[str]:
    path = last_migration_with_view("v_swept_windows")
    body = view_body(path.read_text(encoding="utf-8"), "v_swept_windows")
    return re.findall(rf"\b{column_name}\s*=\s*'([^']*)'", body)


def test_the_view_endpoint_is_that_of_the_sweep():
    assert _literals_of("endpoint") == [GRANTS_ENDPOINT], (
        "`v_swept_windows` must filter exactly the endpoint `commands/sweep.py` writes: with no "
        "filter it would count a `grandesbeneficiarios` page, and with another literal no real "
        "window at all"
    )


def test_the_view_source_is_bdns():
    assert _literals_of("source") == [SOURCE_BDNS]
