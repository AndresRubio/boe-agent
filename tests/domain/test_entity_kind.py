"""Tests of `boe_agent.domain.entity_kind`, the prefix to kind mapping published as data. No database, no network."""

from __future__ import annotations

import csv
from importlib import resources
from pathlib import Path

import pytest

from tests.support.network_scanner import imported_network_names
from tests.support.migration_text import constraint_definition, constraint_literals

from boe_agent.domain.entity_kind import (
    UNCLASSIFIED,
    KINDS,
    load_exceptions,
    load_prefixes,
    outside_bodies,
    kind_of,
)

#: The whole prefix CSV, row by row: changing one is changing this test, on purpose.
PUBLISHED_PREFIXES = {
    "A": "company",
    "B": "company",
    "C": "company",
    "D": "company",
    "E": "company",
    "F": "company",
    "J": "company",
    "U": "company",
    "G": "nonprofit",
    "R": "nonprofit",
    "P": "administration",
    "S": "administration",
    "H": "other",
    "V": "unclassified",
}

#: The whole exception CSV, row by row. Its `note` column says why each is there.
PUBLISHED_EXCEPTIONS = {
    "Q0300549C": "administration",
    "Q0300750G": "administration",
    "Q0332001G": "administration",
    "Q0367002C": "other",
    "Q0367005F": "administration",
    "Q0373001G": "other",
    "Q0400106A": "administration",
    "Q0618001B": "administration",
    "Q0673001D": "other",
    "Q0700451H": "other",
    "Q0700535H": "administration",
    "Q0700676J": "administration",
    "Q0718001A": "administration",
    "Q0773001C": "other",
    "Q0773002A": "other",
    "Q0801097G": "nonprofit",
    "Q0801161A": "administration",
    "Q0801185J": "other",
    "Q0801200G": "administration",
    "Q0801209H": "administration",
    "Q0801214H": "administration",
    "Q0801526E": "administration",
    "Q0801576J": "administration",
    "Q0801897J": "administration",
    "Q0801970E": "administration",
    "Q0802216B": "administration",
    "Q0818001J": "administration",
    "Q0818002H": "administration",
    "Q0818003F": "administration",
    "Q0863003J": "other",
    "Q0867012G": "administration",
    "Q0873001B": "other",
    "Q0873004F": "other",
    "Q0876006H": "administration",
    "Q0878003C": "nonprofit",
    "Q0878004A": "nonprofit",
    "Q0878007D": "nonprofit",
    "Q0921001D": "other",
    "Q0968272E": "administration",
    "Q1073001H": "other",
    "Q1100561H": "administration",
    "Q1100598J": "administration",
    "Q1132001G": "administration",
    "Q1167006D": "administration",
    "Q1173001G": "other",
    "Q1173005H": "other",
    "Q1173007D": "other",
    "Q1200280D": "administration",
    "Q1267004H": "other",
    "Q1267007A": "administration",
    "Q1300422A": "administration",
    "Q1368009E": "administration",
    "Q1373001E": "other",
    "Q1418001B": "administration",
    "Q1500256A": "administration",
    "Q1500322A": "administration",
    "Q1500336A": "administration",
    "Q1500378C": "administration",
    "Q1500422I": "administration",
    "Q1518001A": "administration",
    "Q1567003G": "administration",
    "Q1567004E": "administration",
    "Q1568003F": "other",
    "Q1800620E": "administration",
    "Q1800796C": "administration",
    "Q1818002F": "administration",
    "Q2167001C": "administration",
    "Q2200675C": "other",
    "Q2263001F": "other",
    "Q2273001D": "other",
    "Q2432001B": "administration",
    "Q2618002F": "administration",
    "Q2663001B": "other",
    "Q2671003H": "other",
    "Q2673001J": "other",
    "Q2801011D": "administration",
    "Q2801528G": "administration",
    "Q2801660H": "administration",
    "Q2801671E": "administration",
    "Q2802152E": "administration",
    "Q2803011B": "administration",
    "Q2813006J": "administration",
    "Q2818002D": "administration",
    "Q2818013A": "administration",
    "Q2818014I": "administration",
    "Q2818015F": "administration",
    "Q2818016D": "administration",
    "Q2818018J": "administration",
    "Q2818029G": "administration",
    "Q2818058F": "administration",
    "Q2820002J": "administration",
    "Q2822001J": "administration",
    "Q2822003F": "administration",
    "Q2826000H": "administration",
    "Q2827002C": "administration",
    "Q2827015E": "administration",
    "Q2828002B": "administration",
    "Q2840001H": "administration",
    "Q2861004F": "other",
    "Q2863002H": "other",
    "Q2863007G": "other",
    "Q2866001G": "nonprofit",
    "Q2867009I": "other",
    "Q2868013J": "other",
    "Q2871007G": "other",
    "Q2873001H": "other",
    "Q2875019H": "other",
    "Q2878003I": "nonprofit",
    "Q2878004G": "nonprofit",
    "Q2878005D": "nonprofit",
    "Q2878006B": "nonprofit",
    "Q2878007J": "nonprofit",
    "Q2878009F": "nonprofit",
    "Q2878010D": "nonprofit",
    "Q2878012J": "nonprofit",
    "Q2878014F": "nonprofit",
    "Q2878015C": "nonprofit",
    "Q2878017I": "nonprofit",
    "Q2878018G": "nonprofit",
    "Q2878019E": "nonprofit",
    "Q2878020C": "nonprofit",
    "Q2878021A": "nonprofit",
    "Q2878022I": "nonprofit",
    "Q2878023G": "nonprofit",
    "Q2878024E": "nonprofit",
    "Q2878025B": "nonprofit",
    "Q2878026J": "nonprofit",
    "Q2878027H": "nonprofit",
    "Q2878029D": "nonprofit",
    "Q2878030B": "nonprofit",
    "Q2878031J": "nonprofit",
    "Q2878033F": "nonprofit",
    "Q2878035A": "nonprofit",
    "Q2878036I": "nonprofit",
    "Q2878037G": "nonprofit",
    "Q2878038E": "nonprofit",
    "Q2878039C": "nonprofit",
    "Q2878040A": "nonprofit",
    "Q2878043E": "nonprofit",
    "Q2878044C": "nonprofit",
    "Q2900562F": "administration",
    "Q2900677B": "administration",
    "Q2918001E": "administration",
    "Q2973001G": "other",
    "Q3000227C": "administration",
    "Q3018001B": "administration",
    "Q3150012G": "administration",
    "Q3150029A": "other",
    "Q3171001E": "other",
    "Q3173001C": "other",
    "Q3300287D": "other",
    "Q3318001I": "administration",
    "Q3363001C": "other",
    "Q3363004G": "other",
    "Q3367005J": "administration",
    "Q3367006H": "administration",
    "Q3373001A": "other",
    "Q3373007H": "other",
    "Q3500373J": "other",
    "Q3500374H": "other",
    "Q3500385D": "administration",
    "Q3518001G": "administration",
    "Q3563001A": "other",
    "Q3563002I": "other",
    "Q3567002E": "administration",
    "Q3573002G": "other",
    "Q3600461B": "administration",
    "Q3667002D": "administration",
    "Q3700306H": "administration",
    "Q3718001E": "administration",
    "Q3800402D": "administration",
    "Q3800444F": "administration",
    "Q3800448G": "administration",
    "Q3800480J": "administration",
    "Q3811001A": "administration",
    "Q3818001D": "administration",
    "Q3863001H": "other",
    "Q3863002F": "other",
    "Q3863003D": "other",
    "Q3873003B": "other",
    "Q3900849E": "administration",
    "Q3918001C": "administration",
    "Q3963001G": "other",
    "Q3973001E": "other",
    "Q4100677F": "other",
    "Q4100689A": "administration",
    "Q4118001I": "administration",
    "Q4167008D": "administration",
    "Q4173001A": "other",
    "Q4367035E": "other",
    "Q4367131B": "administration",
    "Q4421002I": "other",
    "Q4473002F": "other",
    "Q4601122G": "administration",
    "Q4601440C": "administration",
    "Q4601479A": "administration",
    "Q4601572C": "administration",
    "Q4618001D": "administration",
    "Q4618002B": "administration",
    "Q4667007A": "other",
    "Q4673002D": "other",
    "Q4700613E": "administration",
    "Q4700649I": "administration",
    "Q4700672A": "administration",
    "Q4718001C": "administration",
    "Q4773002C": "other",
    "Q4818001B": "administration",
    "Q4873001D": "other",
    "Q5000654C": "administration",
    "Q5000823D": "administration",
    "Q5000838B": "other",
    "Q5018001G": "administration",
    "Q5063001A": "other",
    "Q5068031C": "administration",
    "Q5073001I": "other",
    "Q5095002A": "other",
    "Q5095008H": "administration",
    "Q5350007J": "administration",
    "Q5350015C": "administration",
    "Q5450008G": "administration",
    "Q5850006G": "administration",
    "Q5850011G": "administration",
    "Q5850017D": "administration",
    "Q5850030G": "administration",
    "Q5855012J": "other",
    "Q5855022I": "nonprofit",
    "Q5855029D": "administration",
    "Q5855049B": "administration",
    "Q5855973C": "administration",
    "Q5856176B": "other",
    "Q5856178H": "administration",
    "Q5856181B": "administration",
    "Q5856227C": "nonprofit",
    "Q5856257J": "administration",
    "Q5856358F": "administration",
    "Q5856375J": "administration",
    "Q5856383D": "administration",
    "Q6250003H": "administration",
    "Q6550005J": "administration",
    "Q6550006H": "administration",
    "Q6750002E": "administration",
    "Q7150008F": "administration",
    "Q7350006H": "administration",
    "Q7550001G": "administration",
    "Q7550005H": "administration",
    "Q7555308A": "administration",
    "Q7850003J": "administration",
    "Q7850058D": "administration",
    "Q7855055E": "other",
    "Q8050008E": "administration",
    "Q8050013E": "administration",
    "Q8055014H": "administration",
    "Q8255003I": "nonprofit",
    "Q8550002C": "administration",
    "Q8555008E": "other",
    "Q8555009C": "administration",
    "Q8650002B": "administration",
    "Q8655030H": "other",
    "Q8850004F": "administration",
    "Q9150013B": "administration",
    "Q9150016E": "administration",
    "Q9350003A": "administration",
    "Q9350012B": "administration",
    "Q9650009E": "administration",
    "Q9650012I": "administration",
    "Q9650026I": "other",
    "Q9650037F": "administration",
    "Q9655132J": "administration",
    "Q9655140C": "administration",
    "Q9655801J": "other",
    "Q9750007H": "other",
}


class TestTheLookupIsData:
    def test_prefixes_load_from_the_packaged_csv(self):
        assert load_prefixes() == PUBLISHED_PREFIXES

    def test_exceptions_load_from_the_packaged_csv(self):
        assert load_exceptions() == PUBLISHED_EXCEPTIONS


#: The `Q` bodies left out of the curated list on purpose, because their name does not say what kind they are.
PUBLISHED_LEFT_OUT = {
    "Q0801883J",
    "Q1500340C",
    "Q2812008G",
    "Q3500398G",
    "Q3800517I",
    "Q4500488D",
    "Q8855008B",
}


def _left_out_rows() -> list[dict[str, str]]:
    text = (
        resources.files("boe_agent.data")
        .joinpath("entity_kind_left_out.csv")
        .read_text(encoding="utf-8")
    )
    return list(csv.DictReader(text.splitlines()))


class TestTheOnesLeftOut:
    def test_the_file_holds_exactly_the_published_ones(self):
        assert outside_bodies() == frozenset(PUBLISHED_LEFT_OUT)

    def test_outside_bodies_reads_the_path_it_is_given(self, tmp_path):
        path = tmp_path / "outside.csv"
        path.write_text(
            "nif,observed_name,note\nQ1111111A,ONE,why\nQ2222222B,TWO,why\n",
            encoding="utf-8",
        )
        assert outside_bodies(path=path) == frozenset({"Q1111111A", "Q2222222B"})

    def test_every_row_is_a_q_with_its_reason(self):
        for row in _left_out_rows():
            assert row["nif"].startswith("Q"), row
            assert row["observed_name"].strip(), row
            assert row["note"].strip(), row

    def test_none_is_also_in_the_curated_list(self):
        # A NIF in both files would contradict a decision already taken.
        assert PUBLISHED_LEFT_OUT.isdisjoint(load_exceptions())
        assert {row["nif"] for row in _left_out_rows()}.isdisjoint(load_exceptions())


class TestRedCross:
    def test_red_cross_is_typed_as_non_profit(self):
        assert kind_of("Q2866001G") == "nonprofit"

    def test_an_uncurated_q_is_unclassified(self):
        assert kind_of("Q9999999Z") == UNCLASSIFIED


class TestTheUnknownIsExplicit:
    @pytest.mark.parametrize(
        "nif",
        [None, "", "N0085425G", "W0000000A", "Y1920043V", "12345678Z"],
    )
    def test_gives_the_sentinel_and_not_none_or_keyerror(self, nif):
        result = kind_of(nif)
        assert result == UNCLASSIFIED
        assert result is not None


class TestAMalformedFileComplains:
    """`match` shows that each row trips its own guard and not another one first."""

    @pytest.mark.parametrize(
        ("rows", "message"),
        [
            ("A,natural_person,x\n", "is not one of KINDS"),
            ("K,company,x\n", "is not in LEGAL_PERSON_LETTERS"),
            ("Q,nonprofit,x\n", "a Q row is forbidden"),
            ("A,company,x\nA,company,y\n", "prefix repeated"),
            (",company,x\n", "blank prefix"),
        ],
        ids=["unknown kind", "not a legal person letter", "Q row", "repeated", "blank"],
    )
    def test_in_prefixes(self, tmp_path, rows, message):
        path = tmp_path / "entity_kind_prefixes.csv"
        path.write_text("prefix,kind,note\n" + rows, encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            load_prefixes(path=path)

    @pytest.mark.parametrize(
        ("rows", "message"),
        [
            ("Q1234567A,X,natural_person,x\n", "is not one of KINDS"),
            ("B1234567A,X,company,x\n", "does not start with Q"),
            ("Q1234567A,X,unclassified,x\n", "has kind unclassified"),
            ("Q1234567A,X,company,x\nQ1234567A,Y,other,y\n", "nif repeated"),
            (",X,company,x\n", "blank nif"),
        ],
        ids=["unknown kind", "not a Q", "unclassified", "repeated", "blank"],
    )
    def test_in_exceptions(self, tmp_path, rows, message):
        path = tmp_path / "entity_kind_exceptions.csv"
        path.write_text("nif,observed_name,kind,note\n" + rows, encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            load_exceptions(path=path)


class TestOffline:
    def test_the_module_imports_nothing_outside_the_standard_library(self):
        path = Path(__file__).resolve().parents[2] / "src" / "boe_agent" / "domain" / "entity_kind.py"
        code = path.read_text(encoding="utf-8")
        assert imported_network_names(code) == []


class TestTheCodomainIsWrittenOnce:
    def test_the_entity_kind_check_holds_exactly_the_module_kinds(self):
        """A CHECK cannot call Python, so its copy of `KINDS` is compared as text."""
        name = "entities_kind_in_closed_set"
        sql = constraint_definition(name)[0]
        # Only its statement: `constraint_body` would run into whatever follows it in the file.
        (statement,) = [s for s in sql.split(";") if f"CONSTRAINT {name}" in s]
        literals = constraint_literals(statement, name)
        assert set(literals) == KINDS, (
            f"the CHECK holds {sorted(set(literals))} but KINDS is {sorted(KINDS)}"
        )
        # A repeated literal would pass the comparison of sets.
        assert len(literals) == 5
