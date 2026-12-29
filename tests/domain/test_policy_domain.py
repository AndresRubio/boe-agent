"""Tests of `boe_agent.domain.policy_domain`, the department to purpose mapping published as data. No database,
no network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from boe_agent.domain.policy_domain import (
    UNMAPPED_DOMAIN,
    load_domains,
    domain_of,
)

#: The whole CSV, row by row: changing one is changing this test, on purpose. Hacienda (5140) has no row because no
#: purpose is general administration, and forcing 18 (other economic actions) would attribute money to a catch-all.
PUBLISHED_LOOKUP = {
    "4335": 9,   # health
    "4110": 11,  # culture
    "6110": 2,   # defence
    "7320": 3,   # interior: public safety and prisons
    "9575": 16,  # ecological transition: infrastructure
    "9586": 16,  # transport: infrastructure
    "9590": 10,  # education, vocational training and sport: education
}

PURPOSES_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "purposes.json"


def _purpose_ids() -> set[int]:
    data = json.loads(PURPOSES_PATH.read_text(encoding="utf-8"))
    return {row["id"] for row in data}


class TestTheLookupIsData:
    def test_it_loads_from_the_packaged_csv(self):
        lookup = load_domains()
        assert lookup == PUBLISHED_LOOKUP

    def test_the_key_is_the_code_and_not_the_name(self):
        # Matching by name is forbidden; the name in the CSV is documentation.
        assert domain_of("4335") == 9
        assert domain_of("Ministerio de Sanidad") == UNMAPPED_DOMAIN

    def test_every_csv_purpose_is_a_real_purpose(self):
        valid_ids = _purpose_ids()
        lookup = load_domains()
        assert set(lookup.values()) <= valid_ids
        assert 9 in valid_ids


class TestTheUnknownIsExplicit:
    def test_a_code_without_a_row_gives_the_sentinel_and_not_none(self):
        assert domain_of("0000") == UNMAPPED_DOMAIN
        assert domain_of("0000") is not None

    def test_a_missing_code_gives_the_sentinel_and_does_not_crash(self):
        # An explicit unknown, not a null that disappears.
        assert domain_of(None) == UNMAPPED_DOMAIN

    def test_the_sentinel_is_not_any_purpose(self):
        # The ids of `purposes` run from 1 to 21, so 0 does not collide.
        assert UNMAPPED_DOMAIN == 0
        assert UNMAPPED_DOMAIN not in _purpose_ids()


class TestAMalformedFileComplains:
    def _write(self, tmp_path, rows):
        path = tmp_path / "policy_domain.csv"
        path.write_text("department_code,department_name,purpose,note\n" + rows, encoding="utf-8")
        return path

    @pytest.mark.parametrize(
        ("rows", "message"),
        [
            ("4335,Ministerio de Sanidad,nine,x\n", "is not an integer"),
            ("4335,Ministerio de Sanidad,9,x\n4335,Another name,1,y\n", "department code repeated"),
            (",Ministerio de Sanidad,9,x\n", "blank department_code"),
            ("4335,Ministerio de Sanidad,-3,x\n", "is not positive"),
            # 0 is `UNMAPPED_DOMAIN`, reserved for "no row".
            ("4335,Ministerio de Sanidad,0,x\n", "is not positive"),
            # A short row gives `None` in the missing columns, which once raised `TypeError`.
            ("4335\n", "is not an integer"),
        ],
        ids=["purpose not integer", "repeated code", "blank code", "negative purpose", "zero purpose", "short row"],
    )
    def test_is_a_value_error(self, tmp_path, rows, message):
        with pytest.raises(ValueError, match=message):
            load_domains(path=self._write(tmp_path, rows))

    def test_a_code_with_spaces_does_not_load_silently(self, tmp_path):
        # Without `strip`, ' 4335 ' would be a key that `domain_of("4335")` never reaches.
        path = self._write(tmp_path, " 4335 ,Ministerio de Sanidad,9,x\n")
        assert load_domains(path=path) == {"4335": 9}


class TestTheLookupIsCached:
    def test_two_calls_return_the_same_object(self):
        # Without the cache every `domain_of` would parse the CSV again.
        assert load_domains() is load_domains()
