"""What the dossier reads from `0039`: what each notice it won bought, by CPV code, the
SME mark of each award and the two companion figures of `v_coverage_pages`.

Seeded as `test_sme_cpv_pages.py`; the figures are worked out in its docstring.
"""

from decimal import Decimal

import pytest

from boe_agent.commands import dossier as command
from boe_agent.db.dossier import read_dossier
# Importing the `conn` and `seeded` fixtures registers them here.
from tests.db.test_sme_cpv_pages import (  # noqa: F401 -- `conn` and `seeded` are fixtures
    A,
    B,
    C,
    L507,
    ONE,
    conn,
    seeded,
)
from tests.db.test_views import _seed_contracts

pytestmark = pytest.mark.db

LABEL_45 = "Trabajos de construcción"
LABEL_507 = "Servicios de reparación y mantenimiento de equipos de edificios"


def _contracts(conn, nif: str):
    return read_dossier(conn, f"nif:{nif}", tables=command.REQUIRED_TABLES).contracts


def test_what_it_bought_and_the_flag_of_a(seeded):
    # A: 9301 and 9307 in 45000000, 9303/2 in 50700000, 9304/1 in 71000000 under the label
    # of its first line. All marked but 9303/2.
    k = _contracts(seeded, A)
    assert k.by_cpv == (
        ("45000000", LABEL_45, 2, 2),
        ("50700000", LABEL_507, 1, 1),
        ("71000000", "Servicios de ingeniería", 1, 1),
    )
    assert (k.with_sme_flag, k.n) == (3, 4)
    assert k.flag_per_award == (
        ("BOE-B-2025-9303", "2", None),
        ("BOE-B-2025-9301", None, True),
        ("BOE-B-2025-9307", None, True),
        ("BOE-B-2025-9304", "1", True),
    )


def test_b_by_cpv_and_without_flag(seeded):
    # B: 9302 in 45000000 and 71000000 (long label), 9304/1 in 71000000 (short one): both
    # labels of the code, joined. None marked.
    k = _contracts(seeded, B)
    assert k.by_cpv == (
        ("71000000",
         "Servicios de arquitectura, construcción, ingeniería e inspección"
         " | Servicios de ingeniería", 2, 2),
        ("45000000", LABEL_45, 1, 1),
    )
    assert (k.with_sme_flag, k.n) == (0, 2)


def test_two_lots_of_one_notice_are_one_notice(seeded):
    # No seeded awardee wins two lots of one notice, so add one: C's 50700000 becomes two
    # lots of one notice.
    _seed_contracts(seeded, [{
        "document_id": "BOE-B-2025-9303", "lot": "3", "awardee_nif": C,
        "awardee_raw": "CE, S.L.", "award_amount": Decimal("700.00"),
        "buyer_nif": ONE, "cpv_codes": ["50700000"], "cpv_raw": L507, "is_sme": True,
        "row_hash": f"{93_100:064x}",
    }])
    seeded.commit()
    assert _contracts(seeded, C).by_cpv == (
        ("50700000", LABEL_507, 1, 2),
        ("45000000", LABEL_45, 1, 1),
    )


def test_the_companions_of_the_pages(seeded):
    f = read_dossier(seeded, f"nif:{A}", tables=command.REQUIRED_TABLES)
    # Over everything loaded, not only A: 4 unmarked of 11 rows, 1 lot of 8.
    assert f.page_companions == (
        ("contracts", "awardee without an SME mark", None, Decimal("4"), Decimal("11"),
         "current contracts"),
        ("contracts", "lot without a readable CPV", None, Decimal("1"), Decimal("8"),
         "current lots"),
    )
