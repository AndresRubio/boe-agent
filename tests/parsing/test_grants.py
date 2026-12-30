"""Tests of the pure grants parser: a raw L0 record in, an L1 row out. No network and no Postgres.

The fixture `grants_2026-09-03.json` holds 600 records: 291 organisations and 309 synthetic natural persons.
`instruments.json` is the real taxonomy of six instruments."""

import copy
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import get_args, get_type_hints

import pytest

from tests.support.migration_text import constraint_definition, without_comments

from boe_agent.domain.grantor import ABSENT as ABSENT_LEVEL, SEPARATOR
from boe_agent.domain.errors import IngestError
from boe_agent.sources.bdns import is_natural_person, grant_id_of
from boe_agent.parsing.grants import (
    INVARIANT_MISSING_FIELD,
    INVARIANT_DATE,
    INVARIANT_INSTRUMENT,
    INVARIANT_KIND,
    INVARIANT_VALUE_OUT_OF_RANGE,
    INVARIANTS,
    HASHED_AS,
    PARSER_VERSION,
    Grant,
    NaturalPersonInL1,
    QuarantinedRecord,
    EmptyInstrumentTaxonomy,
    instrument_index,
    parse,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _load(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_bytes().decode("utf-8"))


def _instruments() -> dict[str, int]:
    rows = [(t["id"], t["descripcion"]) for t in _load("instruments")]
    return instrument_index(rows)


def _day_records() -> list[dict]:
    return _load("grants_2026-09-03")["registros"]


def _organisations() -> list[dict]:
    # The production predicate and not a copy, so the counts asserted here cannot drift from it.
    return [r for r in _day_records() if not is_natural_person(r)]


def _natural_persons() -> list[dict]:
    return [r for r in _day_records() if is_natural_person(r)]


def _template() -> dict:
    """A real organisation record, copied, to build one-field variants."""
    return copy.deepcopy(_organisations()[0])


def _migration(name: str) -> str:
    return (Path(__file__).resolve().parents[2] / "migrations" / name).read_text(encoding="utf-8")


def _grant_columns() -> dict[str, bool]:
    """`{column: is_not_null}` of `grants`: the table `0007` created, with the names `0049` gave it."""
    columns = _columns_with_nullability(_migration("0007_l1_concesiones.sql"), "concesion")
    renamed = dict(re.findall(r"ALTER TABLE grants RENAME COLUMN (\w+) TO (\w+);", _migration("0049_english_names.sql")))
    return {renamed.get(name, name): not_null for name, not_null in columns.items()}


def _invariant_values_in_migration(sql: str) -> frozenset[str]:
    """The literals of `CHECK quarantine_invariant_valid`, taken from the last migration that declares it."""
    sql = without_comments(sql)
    marker = "CONSTRAINT quarantine_invariant_valid"
    start = sql.index(marker)
    paren_start = sql.index("(", start)
    depth = 0
    end_at = paren_start
    for end_at in range(paren_start, len(sql)):
        character = sql[end_at]
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                break
    body = sql[paren_start : end_at + 1]
    return frozenset(re.findall(r"'([^']*)'", body))


def _columns_with_nullability(sql: str, table_name: str) -> dict[str, bool]:
    """`{column: is_not_null}` of `CREATE TABLE table_name` in `sql`, read as text.

    `NOT NULL` counts only before a `--`, and comments are stripped first so they cannot move the parentheses."""
    sql = without_comments(sql)
    start = sql.index(f"CREATE TABLE {table_name} (")
    paren_start = sql.index("(", start)
    depth = 0
    end_at = paren_start
    for end_at in range(paren_start, len(sql)):
        character = sql[end_at]
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                break
    body = sql[paren_start + 1 : end_at]

    columns: dict[str, bool] = {}
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("--"):
            continue
        match = re.match(r"^([a-z_][a-z0-9_]*)\s+\S", line)
        if not match:
            continue
        code = line.split("--", 1)[0]
        columns[match.group(1)] = "NOT NULL" in code
    return columns


#: Stands for a key that is not in the record.
ABSENT = object()

#: Lineage columns of every versioned table; `Grant` has no counterpart for them.
_LINEAGE_COLUMNS = frozenset(
    {
        "version_id",
        "valid_from",
        "valid_to",
        "ingested_at",
        "source_url",
        "parser_version",
    }
)


def _parse_with(**changes) -> Grant | QuarantinedRecord:
    """The template record with `changes` applied; a value of `ABSENT` removes the key."""
    record = {**_template(), **changes}
    return parse({k: v for k, v in record.items() if v is not ABSENT}, instruments=_instruments())


def _assert_quarantined(result, invariant: str, field_name: str) -> None:
    assert isinstance(result, QuarantinedRecord)
    assert result.invariant == invariant
    assert field_name in result.detail


class TestConstants:
    def test_parser_version(self):
        assert PARSER_VERSION == "concesiones_l1/1"


class TestInstrumentIndex:
    def test_normalizes_casefold_and_collapses_spaces(self):
        index = instrument_index(
            [(1, "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "), (4, "GARANTÍA")]
        )
        assert index["subvención y entrega dineraria sin contraprestación"] == 1
        assert index["garantía"] == 4

    def test_the_same_repeated_description_is_not_a_collision(self):
        index = instrument_index([(1, "GARANTÍA"), (1, "GARANTÍA")])
        assert index == {"garantía": 1}

    def test_two_descriptions_normalizing_alike_raise_value_error(self):
        with pytest.raises(ValueError):
            instrument_index([(1, "Subvención  Y Entrega"), (2, "SUBVENCIÓN Y ENTREGA")])

    def test_zero_rows_produce_an_error_not_an_empty_index(self):
        """An empty index would quarantine every record of the day, so the constructor refuses it."""
        with pytest.raises(EmptyInstrumentTaxonomy) as excinfo:
            instrument_index([])

        message = str(excinfo.value)
        assert "instruments" in message
        # An operating error: the message says what to run.
        assert "taxonomies" in message

    def test_positive_control_a_single_row_still_builds_an_index(self):
        """The guard looks for zero rows, not for few."""
        assert instrument_index([(4, "GARANTÍA")]) == {"garantía": 4}


class TestTheMatchingTrap:
    """BDNS writes `y` in lower case with a trailing space and the taxonomy writes `Y` without it.

    A raw `==` would match only `GARANTÍA`. In the fixture 289 organisations carry the first and 2 the second."""

    def test_the_291_organisations_match_and_none_is_quarantined(self):
        instruments = _instruments()
        orgs = _organisations()
        assert len(orgs) == 291

        results = [parse(r, instruments=instruments) for r in orgs]

        quarantines = [r for r in results if isinstance(r, QuarantinedRecord)]
        assert quarantines == []
        assert all(isinstance(r, Grant) for r in results)

        with_instrument_1 = sum(1 for r in results if r.instrument == 1)
        with_instrument_4 = sum(1 for r in results if r.instrument == 4)
        assert with_instrument_1 == 289
        assert with_instrument_4 == 2
        assert with_instrument_1 + with_instrument_4 == 291

    def test_instrument_raw_keeps_the_unnormalized_text(self):
        # `instrument_raw` keeps what BDNS published, so a disputed match can be audited.
        instruments = _instruments()
        record = _template()
        record["instrumento"] = "SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "

        result = parse(record, instruments=instruments)

        assert isinstance(result, Grant)
        assert result.instrument_raw == "SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "
        assert "y" in result.instrument_raw  # lower-case 'y', not normalised
        assert result.instrument_raw.endswith(" ")  # the trailing space is kept


class TestNaturalPerson:
    def test_the_309_natural_persons_raise_and_none_is_quarantined(self):
        instruments = _instruments()
        persons = _natural_persons()
        assert len(persons) == 309
        for record in persons:
            with pytest.raises(NaturalPersonInL1):
                parse(record, instruments=instruments)

    def test_a_natural_person_in_l1_is_an_ingest_error_with_context(self):
        assert issubclass(NaturalPersonInL1, IngestError)
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "***1234** PERSONA SINTETICA 001"
        record["id"] = 900000001
        record["fechaConcesion"] = "2026-09-03"
        with pytest.raises(NaturalPersonInL1) as exc_info:
            parse(record, instruments=instruments)
        message = str(exc_info.value)
        assert "900000001" in message
        assert "2026-09-03" in message

    def test_natural_person_also_missing_a_required_field_still_raises(self):
        # A masked record that also lacks a required field must raise, not be quarantined.
        instruments = _instruments()
        record = copy.deepcopy(_natural_persons()[0])
        del record["codConcesion"]

        with pytest.raises(NaturalPersonInL1):
            parse(record, instruments=instruments)


class TestBeneficiaryWithNonLeadingAsterisk:
    """`is_natural_person` looks at the prefix only, but the CHECK rejects an asterisk anywhere.

    A leading asterisk still wins over every other classification: it raises and is never quarantined."""

    def test_a_non_leading_asterisk_is_out_of_range(self):
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "J44511038 ASOCIACION ESTRELLA * DEL MAR"

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "beneficiario" in result.detail

    def test_a_trailing_asterisk_is_out_of_range_too(self):
        # Any position: a trailing asterisk is as non-leading as one in the middle.
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "B12345678 SOCIEDAD RARA*"

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "beneficiario" in result.detail

    def test_if_it_has_both_the_natural_person_wins(self):
        # Starts with `*` and has another one: the natural person wins.
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "***1234** NOMBRE * CON OTRO ASTERISCO"

        with pytest.raises(NaturalPersonInL1):
            parse(record, instruments=instruments)


class TestNif:
    def test_extracts_the_nif_from_the_beneficiary_prefix(self):
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "J44511038 AGROGANADERIA BELLES Y BELLES SCP"

        result = parse(record, instruments=instruments)

        assert isinstance(result, Grant)
        assert result.beneficiary_nif == "J44511038"
        assert result.beneficiary_raw == "J44511038 AGROGANADERIA BELLES Y BELLES SCP"

    def test_a_beneficiary_without_leading_nif_is_accepted_with_none(self):
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "ASOCIACION SIN NIF RECONOCIBLE EN CABEZA"

        result = parse(record, instruments=instruments)

        assert isinstance(result, Grant)
        assert result.beneficiary_nif is None
        assert result.beneficiary_raw == "ASOCIACION SIN NIF RECONOCIBLE EN CABEZA"


class TestAidExceedsFaceAmount:
    @pytest.mark.parametrize(
        ("face_amount", "aid", "flagged"),
        [(100.0, 150.0, True), (200.0, 150.0, False), (200.0, 200.0, False)],
        ids=["aid over face amount", "aid lower", "aid equal"],
    )
    def test_the_flag_says_whether_aid_exceeds_face_amount(self, face_amount, aid, flagged):
        # Equal is the real edge: all 600 fixture records have `importe == ayudaEquivalente`, and with `>=` the
        # `grants_flag_coherent` CHECK would reject the whole day.
        result = _parse_with(importe=face_amount, ayudaEquivalente=aid)

        assert isinstance(result, Grant)
        assert result.aid_exceeds_face_amount is flagged


class TestAmountsAsDecimal:
    @pytest.mark.parametrize(("published", "expected"), [(0.1, "0.1"), (67731, "67731")])
    def test_amounts_go_through_str_and_keep_the_published_figure(self, published, expected):
        result = _parse_with(importe=published, ayudaEquivalente=published)

        assert isinstance(result, Grant)
        assert result.face_amount == Decimal(expected)


class TestDomainColumnsMatchTheMigration:
    """The fields of `Grant` are the domain columns of the `grants` table: `0007` renamed by `0049`."""

    def test_grant_fields_are_exactly_the_domain_columns(self):
        assert set(Grant._fields) == set(_grant_columns()) - _LINEAGE_COLUMNS


class TestGrantNullabilityMatchesTheMigration:
    """Optionality in `Grant` follows NOT NULL in the table."""

    def test_each_fields_optionality_matches_its_not_null(self):
        domain_columns = {
            field_name: not_null
            for field_name, not_null in _grant_columns().items()
            if field_name not in _LINEAGE_COLUMNS
        }

        type_hints = get_type_hints(Grant)
        for field_name, not_null in domain_columns.items():
            hint = type_hints[field_name]
            is_optional = type(None) in get_args(hint)
            assert not_null == (not is_optional), (
                f"{field_name}: the migration says NOT NULL={not_null} but "
                f"Grant.{field_name} is typed {hint!r} (optional: {is_optional})"
            )

    def test_the_nullability_parser_detects_not_null_on_test_sql(self):
        # A `NOT NULL` inside a trailing comment must not mark the column; no comment of `0007` would show it.
        sample_sql = """
            CREATE TABLE example (
              a text NOT NULL,
              b text,
              c integer NOT NULL, -- a comment that does not count as code
              d integer -- NOT NULL only in the comment, not in the code
            );
            """
        columns = _columns_with_nullability(sample_sql, "example")
        assert columns == {"a": True, "b": False, "c": True, "d": False}


class TestInvariantsMatchTheMigration:
    """Equality and not subset: a label added on either side alone turns this red."""

    def test_the_invariants_are_exactly_the_check_values(self):
        sql, _ = constraint_definition("quarantine_invariant_valid")
        allowed_values = _invariant_values_in_migration(sql)
        assert INVARIANTS == allowed_values, (
            f"INVARIANTS and CHECK quarantine_invariant_valid differ: only in INVARIANTS "
            f"{INVARIANTS - allowed_values}, only in the migration {allowed_values - INVARIANTS}"
        )


class TestNullableFields:
    """`level2` and `url_br` came filled in all 600 fixture records, so their absence is built by hand.
    `level3`, `co_official_description` and `invente_code` arrive empty in the fixture itself."""

    @pytest.mark.parametrize(
        ("raw_field", "value", "column"),
        [("nivel2", ABSENT, "level2"), ("nivel2", "", "level2"), ("urlBR", ABSENT, "url_br")],
        ids=["level2 missing", "level2 empty", "url_br missing"],
    )
    def test_a_missing_or_empty_value_is_accepted_as_none(self, raw_field, value, column):
        result = _parse_with(**{raw_field: value})

        assert isinstance(result, Grant)
        assert getattr(result, column) is None

    @pytest.mark.parametrize(
        ("raw_field", "column"),
        [("nivel3", "level3"), ("descripcionCooficial", "co_official_description"), ("codigoInvente", "invente_code")],
    )
    def test_a_value_the_source_leaves_empty_is_none(self, raw_field, column):
        empty = [r for r in _organisations() if r.get(raw_field) in (None, "")]
        assert empty, f"the fixture should hold an empty {raw_field} among the organisations"

        result = parse(empty[0], instruments=_instruments())

        assert isinstance(result, Grant)
        assert getattr(result, column) is None


class TestRequiredFields:
    """`idPersona`, `numeroConvocatoria` and `convocatoria` are filled in every organisation record of the fixture."""

    @pytest.mark.parametrize("field_name", ["codConcesion", "idPersona", "numeroConvocatoria", "convocatoria"])
    def test_a_missing_required_field_is_quarantined(self, field_name):
        _assert_quarantined(_parse_with(**{field_name: ABSENT}), INVARIANT_MISSING_FIELD, field_name)

    def test_present_values_are_stored_as_they_are(self):
        record = _template()

        result = _parse_with()

        assert isinstance(result, Grant)
        assert result.person_id == record["idPersona"]
        assert result.call_number == record["numeroConvocatoria"]
        assert result.call_title == record["convocatoria"]


class TestQuarantineByInvariant:
    """One record per invariant, checking `invariant` and that `detail` names the field.

    Absence is only `None` or a missing key; a present value the table rejects is out of range."""

    @pytest.mark.parametrize(
        ("field_name", "value", "invariant"),
        [
            # A string that is there but empty is out of range and not missing.
            ("nivel1", "", INVARIANT_VALUE_OUT_OF_RANGE),
            ("importe", "not a number", INVARIANT_KIND),
            # -5.0 converts to `Decimal`; the table rejects it (`grants_amounts_not_negative`).
            ("importe", -5.0, INVARIANT_VALUE_OUT_OF_RANGE),
            # `bool("false")` is True, so the parser cannot use `bool(value)`.
            ("tieneProyecto", "false", INVARIANT_KIND),
            ("fechaConcesion", "03-09-2026", INVARIANT_DATE),
        ],
        ids=["empty level1", "text amount", "negative amount", "text flag", "date not ISO"],
    )
    def test_the_invariant_names_what_is_wrong(self, field_name, value, invariant):
        _assert_quarantined(_parse_with(**{field_name: value}), invariant, field_name)


class TestTheFirstDefectWins:
    """`parse` returns the first problem found.

    One record with two defects per pair of consecutive checks: swapping two checks turns its case red."""

    @pytest.mark.parametrize(
        ("defects", "invariant", "detail"),
        [
            pytest.param(
                {"beneficiario": "   ", "codConcesion": ABSENT},
                INVARIANT_VALUE_OUT_OF_RANGE, "beneficiario",
                id="beneficiary before the required fields",
            ),
            pytest.param(
                {"codConcesion": ABSENT, "id": "x"},
                INVARIANT_MISSING_FIELD, "codConcesion",
                id="required fields before the integers",
            ),
            pytest.param(
                {"id": "x", "nivel1": 5},
                INVARIANT_KIND, "id",
                id="integers before the required texts",
            ),
            pytest.param(
                {"nivel1": 5, "nivel2": 5},
                INVARIANT_KIND, "nivel1",
                id="required texts before the nullable ones",
            ),
            pytest.param(
                {"codigoInvente": 5, "nivel1": f"A{SEPARATOR}B"},
                INVARIANT_KIND, "codigoInvente",
                id="nullable texts before the key markers",
            ),
            pytest.param(
                {"nivel2": f"A{SEPARATOR}B", "importe": "hola"},
                INVARIANT_VALUE_OUT_OF_RANGE, "nivel2",
                id="key markers before importe",
            ),
            pytest.param(
                {"importe": "hola", "ayudaEquivalente": "hola"},
                INVARIANT_KIND, "importe",
                id="importe before ayudaEquivalente",
            ),
            pytest.param(
                {"ayudaEquivalente": "hola", "tieneProyecto": "false"},
                INVARIANT_KIND, "ayudaEquivalente",
                id="ayudaEquivalente before tieneProyecto",
            ),
            pytest.param(
                {"tieneProyecto": "false", "fechaConcesion": "x"},
                INVARIANT_KIND, "tieneProyecto",
                id="tieneProyecto before fechaConcesion",
            ),
            pytest.param(
                {"fechaConcesion": "x", "fechaAlta": "x"},
                INVARIANT_DATE, "fechaConcesion",
                id="fechaConcesion before fechaAlta",
            ),
            pytest.param(
                {"fechaAlta": "x", "instrumento": "NO EXISTE"},
                INVARIANT_DATE, "fechaAlta",
                id="fechaAlta before instrumento",
            ),
            pytest.param(
                {"instrumento": "NO EXISTE", "finalidad": 10**5000},
                INVARIANT_INSTRUMENT, "instrumento=",
                id="instrumento before the serialisation check",
            ),
            pytest.param(
                {"finalidad": 10**5000, "anidado": [10**5000]},
                INVARIANT_VALUE_OUT_OF_RANGE, "finalidad",
                id="the check names the field before the safety net says 'record'",
            ),
        ],
    )
    def test_the_first_failing_check_is_the_one_returned(
        self, defects, invariant, detail
    ):
        record = _template()
        for field_name, value in defects.items():
            if value is ABSENT:
                del record[field_name]
            else:
                record[field_name] = value

        result = parse(record, instruments=_instruments())

        assert isinstance(result, QuarantinedRecord)
        # `startswith` on the whole expected text, so that the instrument case also compares what follows `=`.
        assert result.invariant == invariant
        assert result.detail.startswith(detail)


class TestInvariantClassification:
    """The invariant says what is wrong: a value of the wrong type or out of range is not a missing field."""

    def test_a_missing_beneficiary_is_a_missing_required_field(self):
        instruments = _instruments()
        record = _template()
        del record["beneficiario"]

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_MISSING_FIELD
        assert "beneficiario" in result.detail

    def test_a_beneficiary_of_the_wrong_type_is_an_invalid_type(self):
        # A present non-string beneficiary is a wrong type, not a missing field.
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = 12345

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_KIND
        assert "beneficiario" in result.detail

    @pytest.mark.parametrize("value", ["", "   "])
    def test_an_empty_or_blank_beneficiary_is_out_of_range(self, value):
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = value

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "beneficiario" in result.detail

    @pytest.mark.parametrize("value", ["", "   "])
    def test_a_blank_instrument_is_out_of_range_not_an_unknown_instrument(
        self, value
    ):
        # Blank is out of range: an unknown instrument label would send the reader to the taxonomy.
        instruments = _instruments()
        record = _template()
        record["instrumento"] = value

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "instrumento" in result.detail

    @pytest.mark.parametrize("field_name", ["codConcesion", "numeroConvocatoria", "convocatoria", "nivel1"])
    @pytest.mark.parametrize("value", ["", "   "])
    def test_empty_or_blank_required_text_is_out_of_range(self, field_name, value):
        # Blank after `strip()` counts as empty in every required text field.
        instruments = _instruments()
        record = _template()
        record[field_name] = value

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert field_name in result.detail

    @pytest.mark.parametrize("field_name", ["codConcesion", "numeroConvocatoria", "convocatoria", "nivel1"])
    def test_required_text_with_spaces_around_real_content_is_kept_as_is(
        self, field_name
    ):
        # `strip()` only decides emptiness: the value is stored as published.
        instruments = _instruments()
        record = _template()
        value_with_spaces = "  CONTENIDO REAL CON ESPACIOS  "
        record[field_name] = value_with_spaces

        result = parse(record, instruments=instruments)

        assert isinstance(result, Grant), (
            f"{field_name}={value_with_spaces!r} has real content and was rejected: {result!r}"
        )
        column_name = _REQUIRED_TEXT_RAW_TO_COLUMN[field_name]
        assert getattr(result, column_name) == value_with_spaces, (
            f"{column_name} did not keep the surrounding spaces"
        )

    @pytest.mark.parametrize("field_name", ["id", "idConvocatoria", "idPersona"])
    def test_an_empty_id_is_an_invalid_type(self, field_name):
        # Only `None` or a missing key is absent, so `""` in a bigint field is a wrong type.
        instruments = _instruments()
        record = _template()
        record[field_name] = ""

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_KIND
        assert field_name in result.detail

    @pytest.mark.parametrize("field_name", ["id", "idConvocatoria", "idPersona"])
    def test_a_non_integer_id_is_an_invalid_type(self, field_name):
        # A non-integer must not slip unconverted into an `int` field.
        instruments = _instruments()
        record = _template()
        record[field_name] = "not an integer"

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_KIND
        assert field_name in result.detail


#: The nine source text fields of `Grant`, raw name and column name. `beneficiario` and `instrumento` have their
#: own checks, placed where `parse` needs them.
_REQUIRED_TEXT_RAW_TO_COLUMN = {
    "codConcesion": "grant_code",
    "numeroConvocatoria": "call_number",
    "convocatoria": "call_title",
    "nivel1": "level1",
}
_NULLABLE_TEXT_RAW_TO_COLUMN = {
    "descripcionCooficial": "co_official_description",
    "nivel2": "level2",
    "nivel3": "level3",
    "codigoInvente": "invente_code",
    "urlBR": "url_br",
}

#: Non-text values a malformed JSON or a contract change could send.
_NOT_TEXT = [12345, 3.14, ["a", "list"], {"a": 1}]


class TestTextFieldsWithInvalidType:
    """An `int`, `float`, `list` or `dict` in a text field is an invalid type, never turned into text with `str()`."""

    @pytest.mark.parametrize("field_name", sorted(_REQUIRED_TEXT_RAW_TO_COLUMN))
    @pytest.mark.parametrize("value", _NOT_TEXT)
    def test_a_non_str_required_text_field_is_an_invalid_type(self, field_name, value):
        instruments = _instruments()
        record = _template()
        record[field_name] = value

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord), (
            f"{field_name}={value!r} (a {type(value).__name__}) came out as a Grant: "
            f"a non-text entered a text column"
        )
        assert result.invariant == INVARIANT_KIND
        assert field_name in result.detail

    @pytest.mark.parametrize("field_name", sorted(_NULLABLE_TEXT_RAW_TO_COLUMN))
    @pytest.mark.parametrize("value", _NOT_TEXT)
    def test_a_non_str_nullable_text_field_is_an_invalid_type(self, field_name, value):
        # Nullable allows `None` or a missing key, not any type.
        instruments = _instruments()
        record = _template()
        record[field_name] = value

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord), (
            f"{field_name}={value!r} (a {type(value).__name__}) came out as a Grant: "
            f"a non-text entered a nullable text column"
        )
        assert result.invariant == INVARIANT_KIND
        assert field_name in result.detail

    def test_no_text_column_escapes_the_type_check(self):
        # A list of fields once fell short. Every `str` field of `Grant` must be in one of the two checked lists or in
        # the exceptions below, so a new text column turns this red.
        from boe_agent.parsing.grants import (
            _NULLABLE_TEXT_FIELDS,
            _REQUIRED_TEXT_FIELDS,
        )

        #: Source text columns with their own `isinstance` check, each tested in the class named next to it.
        with_own_check = {
            # TestInvariantClassification
            "beneficiary_raw": "beneficiario",
            # TestNonTextInstrument
            "instrument_raw": "instrumento",
        }
        #: Text columns this module produces itself.
        exceptions = {
            # `_extract_nif` returns an upper-cased `str` or `None`.
            "beneficiary_nif": "derivada",
            # `canonical_hash` returns a hexadecimal `str`.
            "content_hash": "derivada",
            "row_hash": "derivada",
        }
        covered = (
            {_REQUIRED_TEXT_RAW_TO_COLUMN[c] for c in _REQUIRED_TEXT_FIELDS}
            | {_NULLABLE_TEXT_RAW_TO_COLUMN[c] for c in _NULLABLE_TEXT_FIELDS}
            | set(with_own_check)
        )

        annotations = get_type_hints(Grant)
        text_columns = {
            field_name
            for field_name, annotation in annotations.items()
            if annotation is str or (str in get_args(annotation) and type(None) in get_args(annotation))
        }

        uncovered = text_columns - covered - set(exceptions)
        assert uncovered == set(), (
            f"text columns of Grant with no type check and no declared exception: {sorted(uncovered)}"
        )
        # The other way round: a stale exception is noise.
        assert set(exceptions) <= text_columns, (
            f"declared exceptions that are no longer text columns of Grant: {sorted(set(exceptions) - text_columns)}"
        )


class TestNonTextInstrument:
    """A non-text `instrumento` is an invalid type, not an unknown instrument: that label sends the reader to the taxonomy."""

    @pytest.mark.parametrize("value", _NOT_TEXT)
    def test_a_non_str_instrument_is_invalid_type_not_unknown(self, value):
        instruments = _instruments()
        record = _template()
        record["instrumento"] = value

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_KIND, (
            f"instrumento={value!r} (a {type(value).__name__}) was filed as {result.invariant!r}"
        )
        assert "instrumento" in result.detail

    def test_unmatched_text_is_still_an_unknown_instrument(self):
        # The counterpart: a non-empty string the taxonomy does not know is still an unknown instrument.
        instruments = _instruments()
        record = _template()
        record["instrumento"] = "AN INSTRUMENT THAT IS NOT IN THE TAXONOMY"

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_INSTRUMENT
        # The whole unmatched text, not a prefix: it tells the reviewer what the taxonomy lacks.
        assert record["instrumento"] in result.detail


class TestUnknownInstrumentSanitizedDetail:
    """`quarantine.detail` rejects an asterisk, so it is replaced with `#` and the diagnosis stays readable."""

    def test_an_instrument_with_asterisk_leaves_none_in_the_detail(self):
        instruments = _instruments()
        record = _template()
        record["instrumento"] = "INSTRUMENTO * RARO QUE NO EXISTE"

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_INSTRUMENT
        assert "*" not in result.detail
        # Replaced, not removed.
        assert "INSTRUMENTO" in result.detail
        assert "RARO QUE NO EXISTE" in result.detail


class TestHashes:
    """A source correction that changes only `level1` must move `content_hash`, or it would read as `reparsed`."""

    def test_records_differing_in_one_field_give_different_row_hash(self):
        instruments = _instruments()
        record = _template()
        other = copy.deepcopy(record)
        other["nivel1"] = record["nivel1"] + " (test variant)"

        r1 = parse(record, instruments=instruments)
        r2 = parse(other, instruments=instruments)

        assert isinstance(r1, Grant) and isinstance(r2, Grant)
        assert r1.row_hash != r2.row_hash
        assert r1.content_hash != r2.content_hash


def _deterministic_base_record() -> dict:
    """A real organisation record with every field that the table below mutates set to a known value."""
    record = _template()
    record.update(
        {
            "importe": 1000.0,
            "ayudaEquivalente": 500.0,
            "tieneProyecto": False,
            "instrumento": "SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN ",
            "beneficiario": "J44511038 RAZON SOCIAL BASE SL",
            "fechaConcesion": "2026-01-01",
            "fechaAlta": "2026-01-02",
            "codConcesion": "SB-BASE-0001",
            "idConvocatoria": 111111,
            "numeroConvocatoria": "BASE-0001",
            "convocatoria": "BASE CALL",
            "descripcionCooficial": "BASE DESCRIPTION",
            "nivel1": "BASE LEVEL1",
            "nivel2": "BASE LEVEL2",
            "nivel3": "BASE LEVEL3",
            "codigoInvente": "COD-BASE",
            "urlBR": "https://example.base/x",
            "idPersona": 42,
            "id": 1,
        }
    )
    return record


class TestRowHashIsIndependentOfContentHash:
    """`row_hash` exists to see a parser change over the same raw record, so the two hashes must move independently."""

    def test_same_raw_with_different_instruments_moves_only_row_hash(self):
        # A parser fix without touching the raw record: the same taxonomy with shifted ids.
        record = _deterministic_base_record()
        table_name = _load("instruments")
        real_index = instrument_index([(t["id"], t["descripcion"]) for t in table_name])
        shifted_index = instrument_index(
            [(t["id"] + 1000, t["descripcion"]) for t in table_name]
        )

        r1 = parse(copy.deepcopy(record), instruments=real_index)
        r2 = parse(copy.deepcopy(record), instruments=shifted_index)

        assert isinstance(r1, Grant) and isinstance(r2, Grant)
        assert r1.instrument != r2.instrument
        assert r1.content_hash == r2.content_hash, "the raw record is identical: content_hash cannot move"
        assert r1.row_hash != r2.row_hash, "the normalised value changed: row_hash has to move"

    def test_a_different_nif_extraction_on_the_same_raw_moves_row_hash(self, monkeypatch):
        # The same for `beneficiary_nif`, our own extraction.
        import boe_agent.parsing.grants as modulo_concesiones

        record = _deterministic_base_record()
        instruments = _instruments()

        r1 = parse(copy.deepcopy(record), instruments=instruments)
        monkeypatch.setattr(modulo_concesiones, "_extract_nif", lambda beneficiary: "X0000000X")
        r2 = parse(copy.deepcopy(record), instruments=instruments)

        assert isinstance(r1, Grant) and isinstance(r2, Grant)
        assert r1.beneficiary_nif != r2.beneficiary_nif
        assert r1.content_hash == r2.content_hash, "the raw record is identical: content_hash cannot move"
        assert r1.row_hash != r2.row_hash, "the extracted nif changed: row_hash has to move"

    def test_normalization_erases_the_difference_moving_content_hash(self):
        # Two different raw records (`nivel2` empty or absent) that normalise to the same values.
        instruments = _instruments()
        with_empty_key = _deterministic_base_record()
        with_empty_key["nivel2"] = ""
        without_key = copy.deepcopy(with_empty_key)
        del without_key["nivel2"]

        r1 = parse(with_empty_key, instruments=instruments)
        r2 = parse(without_key, instruments=instruments)

        assert isinstance(r1, Grant) and isinstance(r2, Grant)
        assert r1.level2 is None and r2.level2 is None
        assert r1.content_hash != r2.content_hash, "the raw records differ: content_hash has to differ"
        assert r1.row_hash == r2.row_hash, "the normalised values are identical: row_hash cannot differ"


class TestRowHashDependsOnEachNormalizedField:
    """Changing one raw field must move `row_hash`, field by field on a fixed base.

    `aid_exceeds_face_amount` cannot be isolated from the raw record; the next class covers it."""

    @pytest.mark.parametrize(
        "field_name,mutated_value",
        [
            ("importe", 2000.0),
            # 800.0 moves `aid_equivalent` without flipping `aid_exceeds_face_amount`.
            ("ayudaEquivalente", 800.0),
            ("beneficiario", "B12345674 OTRA SOCIEDAD DISTINTA SL"),  # nif and raw differ
            ("instrumento", "GARANTÍA"),  # instrument and instrument_raw differ
            # The same id, since it normalises alike; only `instrument_raw` differs.
            ("instrumento", "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN"),
            ("fechaConcesion", "2026-06-15"),
            ("fechaAlta", "2026-06-16"),
            ("tieneProyecto", True),
            ("codConcesion", "SB-MUTATED-9999"),
            ("idConvocatoria", 999999),
            ("numeroConvocatoria", "MUTATED-9999"),
            ("convocatoria", "MUTATED CALL"),
            ("descripcionCooficial", "MUTATED DESCRIPTION"),
            ("nivel1", "MUTATED LEVEL1"),
            ("nivel2", "MUTATED LEVEL2"),
            ("nivel3", "MUTATED LEVEL3"),
            ("codigoInvente", "COD-MUTADO"),
            ("urlBR", "https://example.mutated/y"),
            ("idPersona", 999),
            ("id", 2),
        ],
    )
    def test_changing_a_raw_field_moves_row_hash(self, field_name, mutated_value):
        instruments = _instruments()
        base = _deterministic_base_record()
        mutated = copy.deepcopy(base)
        mutated[field_name] = mutated_value
        assert mutated[field_name] != base[field_name]  # the mutation has to be real

        r_base = parse(base, instruments=instruments)
        r_mutated = parse(mutated, instruments=instruments)

        assert isinstance(r_base, Grant) and isinstance(r_mutated, Grant)
        assert r_base.row_hash != r_mutated.row_hash, (
            f"changing {field_name!r} from {base[field_name]!r} to {mutated_value!r} did not move row_hash"
        )


class TestRowHashCoversAllNormalizedValues:
    """What enters `row_hash` is exactly the fields of `Grant` minus the two hashes, under their `HASHED_AS` names.

    It is the only test that sees `beneficiary_raw` or `aid_exceeds_face_amount` dropped from the hash."""

    def test_the_row_hash_payload_holds_exactly_the_normalized_values(self, monkeypatch):
        # The spy sits on `canonical`, where `parse` looks the function up.
        from boe_agent.domain import canonical

        real_serialize = canonical.serialize_canonical
        payloads: list[object] = []

        def spy(subject_matter):
            payloads.append(subject_matter)
            return real_serialize(subject_matter)

        monkeypatch.setattr(canonical, "serialize_canonical", spy)

        record = _deterministic_base_record()
        result = parse(copy.deepcopy(record), instruments=_instruments())

        assert isinstance(result, Grant)
        # `parse` serialises twice, the raw record and the normalised values; no order is assumed.
        assert len(payloads) == 2, (
            f"two serialisations expected (content_hash and row_hash), got {len(payloads)}"
        )
        keys_per_payload = [set(p[0]) for p in payloads]

        expected = {HASHED_AS[name] for name in set(Grant._fields) - {"content_hash", "row_hash"}}
        assert len(expected) == 22  # the 24 of Grant minus the two hashes
        assert expected in keys_per_payload, (
            f"neither serialised payload holds exactly the 22 normalised values.\n"
            f"  missing from a payload: {[sorted(expected - c) for c in keys_per_payload]}\n"
            f"  extra in a payload: {[sorted(c - expected) for c in keys_per_payload]}"
        )
        # The other payload is the raw one, which shows the spy saw both calls.
        assert set(record) in keys_per_payload, (
            "the raw payload (content_hash) is missing: the spy does not see both calls"
        )


class TestNonFiniteAmounts:
    """`json.loads` accepts `NaN` and `Infinity`, and they are valid `Decimal`s: they are out of range, not mistyped."""

    @pytest.mark.parametrize("field_name", ["importe", "ayudaEquivalente"])
    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
    def test_a_non_finite_amount_is_quarantined_not_raised(self, field_name, value):
        _assert_quarantined(_parse_with(**{field_name: value}), INVARIANT_VALUE_OUT_OF_RANGE, field_name)


#: More digits than Python converts to text (4300 by default), so `str()` raises `ValueError`.
_HUGE_INTEGER = 10**5000


class TestHugeIntegerAmount:
    """An amount too long to convert goes to quarantine instead of aborting the window."""

    @pytest.mark.parametrize("field_name", ["importe", "ayudaEquivalente", "idPersona"])
    def test_a_huge_integer_is_quarantined_not_raised(self, field_name):
        # `idPersona` is no amount and only breaks when hashed.
        _assert_quarantined(_parse_with(**{field_name: _HUGE_INTEGER}), INVARIANT_VALUE_OUT_OF_RANGE, field_name)

    def test_a_huge_id_of_a_natural_person_still_raises_natural_person(
        self,
    ):
        # The `NaturalPersonInL1` message interpolates the id: its `repr` must not replace the exception.
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "***1234** NOMBRE ENMASCARADO"
        record["id"] = _HUGE_INTEGER

        with pytest.raises(NaturalPersonInL1):
            parse(record, instruments=instruments)


class TestLoneUtf16Surrogate:
    """A lone UTF-16 surrogate is a legal Python string that no `text` column takes."""

    def test_a_lone_surrogate_in_beneficiary_is_quarantined_not_raised(self):
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "J44511038 NOMBRE CON \udcff SUSTITUTO"

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "beneficiario" in result.detail

    def test_a_lone_surrogate_in_any_text_field_is_detected_too(self):
        # It can arrive in any field, also one the parser never validates.
        instruments = _instruments()
        record = _template()
        record["descripcionCooficial"] = "DESCRIPTION WITH \udcff SURROGATE"

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE
        assert "descripcionCooficial" in result.detail

    def test_a_lone_surrogate_does_not_stop_person_detection_first(self):
        # The natural person still wins.
        instruments = _instruments()
        record = _template()
        record["beneficiario"] = "***1234** NOMBRE ENMASCARADO"
        record["descripcionCooficial"] = "DESCRIPTION WITH \udcff SURROGATE"

        with pytest.raises(NaturalPersonInL1):
            parse(record, instruments=instruments)


class TestALevelWithAKeyMarker:
    """`grantor_spellings` rejects a level with these markers, which would stop the whole dimension on every run."""

    @pytest.mark.parametrize("field_name", ["nivel1", "nivel2", "nivel3"])
    @pytest.mark.parametrize("marker", [SEPARATOR, ABSENT_LEVEL])
    def test_goes_to_quarantine_naming_the_field(self, field_name, marker):
        record = {**_template(), field_name: f"MINISTERIO{marker}X"}

        result = parse(record, instruments=_instruments())

        assert result == QuarantinedRecord(
            INVARIANT_VALUE_OUT_OF_RANGE, field_name, None
        )

    @pytest.mark.parametrize("field_name", ["nivel1", "nivel2", "nivel3"])
    @pytest.mark.parametrize("character", ["\t", "\n", "\r", "\x01"])
    def test_another_control_character_is_stored_as_it_is(self, field_name, character):
        record = {**_template(), field_name: f"MINISTERIO{character}X"}

        result = parse(record, instruments=_instruments())

        assert isinstance(result, Grant)
        assert getattr(result, field_name.replace("nivel", "level")) == f"MINISTERIO{character}X"

    def test_a_marker_in_another_field_does_not_set_the_record_aside(self):
        record = {**_template(), "convocatoria": f"AYUDAS{SEPARATOR}2025"}

        assert isinstance(parse(record, instruments=_instruments()), Grant)


class TestNestedValuesTheScanCannotEnumerate:
    """The field scan looks at first-level values only; a narrow `except ValueError` around the hashes catches the rest."""

    def test_a_list_with_a_huge_integer_is_quarantined_not_raised(self):
        instruments = _instruments()
        record = _template()
        record["campoNoEscalar"] = [_HUGE_INTEGER]

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)
        assert result.invariant == INVARIANT_VALUE_OUT_OF_RANGE

    def test_a_dict_with_a_lone_surrogate_inside_keeps_the_record(self):
        """The nested value goes to no column and is hashed escaped, so two records differing only there stay different."""
        instruments = _instruments()
        record = _template()
        healthy = parse(record, instruments=instruments)
        record["campoNoEscalar"] = {"x": "foo\udcffbar"}

        result = parse(record, instruments=instruments)

        assert isinstance(healthy, Grant) and isinstance(result, Grant)
        assert result.row_hash == healthy.row_hash
        assert result.content_hash != healthy.content_hash


class TestRaisesOnlyForNaturalPerson:
    """One pathological record per field with its own logic; none may raise."""

    @pytest.mark.parametrize(
        "field_name,value",
        [
            ("importe", None),
            ("importe", "not a number"),
            ("importe", float("nan")),
            ("importe", float("inf")),
            ("importe", float("-inf")),
            ("importe", [1, 2, 3]),
            ("importe", {"no": "is a number"}),
            ("ayudaEquivalente", float("nan")),
            ("ayudaEquivalente", float("inf")),
            ("ayudaEquivalente", "texto"),
            ("tieneProyecto", "false"),
            ("tieneProyecto", 1),
            ("tieneProyecto", None),
            ("fechaConcesion", "not a date"),
            ("fechaConcesion", "2026-13-40"),
            ("fechaConcesion", 20260903),
            ("fechaConcesion", None),
            ("fechaAlta", "not a date"),
            ("instrumento", "an instrument that does not exist"),
            ("instrumento", None),
            ("beneficiario", "   "),
            ("beneficiario", 12345),
            ("beneficiario", None),
            ("idPersona", None),
            ("codConcesion", None),
        ],
    )
    def test_no_pathological_record_raises_except_natural_person(self, field_name, value):
        instruments = _instruments()
        record = _template()
        record[field_name] = value

        result = parse(record, instruments=instruments)

        assert isinstance(result, (Grant, QuarantinedRecord))

    def test_a_malformed_record_returns_as_quarantine_not_exception(self):
        instruments = _instruments()
        record = _template()
        record["importe"] = None

        result = parse(record, instruments=instruments)

        assert isinstance(result, QuarantinedRecord)


class TestStructuralPurity:
    """The parser loads no HTTP client and no database driver, checked in a clean subprocess."""

    def test_importing_the_module_loads_no_httpx_http_or_psycopg(self):
        code = (
            "import sys\n"
            "import boe_agent.parsing.grants\n"
            "prohibidos = sorted(\n"
            "    m for m in ('httpx', 'boe_agent.network.client', 'psycopg') if m in sys.modules\n"
            ")\n"
            "print(','.join(prohibidos))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, (
            f"the checking subprocess failed: stderr={result.stderr!r}"
        )
        loaded = result.stdout.strip()
        assert loaded == "", f"forbidden modules loaded transitively: {loaded}"


class TestColumnSlicingIsNotFooledByAComment:
    """A comment quoting the table header, or a stray parenthesis in one, must not move where the block is cut."""

    _TABLE = (
        "CREATE TABLE example (\n"
        "  first     text    NOT NULL,\n"
        "  second    integer,\n"
        "  third     boolean NOT NULL,\n"
        "  CONSTRAINT example_first_not_empty CHECK (first <> '')\n"
        ");\n"
    )

    def test_a_comment_quoting_the_header_does_not_hijack_the_slice(self):
        sql = "-- Note: this is where CREATE TABLE example ( ... ) is defined\n" + self._TABLE
        assert set(_columns_with_nullability(sql, "example")) == {"first", "second", "third"}

    def test_a_stray_parenthesis_in_prose_does_not_close_block_early(self):
        """The silent direction: `third` would vanish from the check without anything turning red."""
        sql = self._TABLE.replace(
            "  third     boolean NOT NULL,",
            "  -- Note: see part c) of 05-scope-rules.md.\n"
            "  third     boolean NOT NULL,",
        )
        assert set(_columns_with_nullability(sql, "example")) == {"first", "second", "third"}


@pytest.mark.parametrize("value", [True, False, 2.0, "2", [2]])
def test_an_id_the_parser_rejects_by_type_is_none_for_l0_readers(value):
    """An `id` the parser quarantines must not pass for a grant to whoever reads L0."""
    record = _template()
    record["id"] = value

    result = parse(record, instruments=_instruments())

    assert isinstance(result, QuarantinedRecord)
    assert (result.invariant, result.detail) == (INVARIANT_KIND, "id")
    assert grant_id_of(record) is None


def test_the_id_the_parser_accepts_is_the_one_l0_readers_see():
    record = _template()

    result = parse(record, instruments=_instruments())

    assert isinstance(result, Grant)
    assert grant_id_of(record) == result.id


def test_the_hashes_of_a_stored_record_do_not_move():
    """Rows already stored carry these two hashes: if either moves, every grant reads as modified."""
    records = _load("grants_nif_Q2866001G")["registros"]
    record = next(r for r in records if r["id"] == 156982419)

    result = parse(record, instruments=_instruments())

    assert result.content_hash == "3fdc18413fd410f9adf27dc172c0b6cadb506e21f382049ace0dd5193073b904"
    assert result.row_hash == "f7a4fcad540fec0e142c60c88addcb1149d8b531c9b396a62eee5019cb3b5480"
