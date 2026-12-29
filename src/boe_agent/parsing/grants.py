"""Pure parser of BDNS grants: one raw L0 record in, one L1 row out.

`parse` returns a `Grant` or a `QuarantinedRecord` and opens no connection.

- A record carries no `finalidad` field, so `call_id` is stored instead.
- `instrumento` is free text, normalised before it is matched to the taxonomy. It decides whether `aid_equivalent`
  differs from `importe`, so a miss goes to quarantine and never to `NULL`.
- The NIF is the prefix of `beneficiario` when it has a Spanish NIF shape.
- `content_hash` covers the raw record and `row_hash` the normalised values. A record is unchanged only when both
  match, so a parser fix that leaves the raw record alone still writes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import NamedTuple

from boe_agent.domain import canonical
from boe_agent.domain.grantor import ABSENT, SEPARATOR
from boe_agent.domain.errors import IngestError, HardStop
from boe_agent.domain.mask import MASK_PATTERN, contains_mask, is_initial_mask
from boe_agent.domain.nif import extract_nif as _extract_nif

#: The logic that first produced a row's values. A new parser that produces the same values keeps it.
PARSER_VERSION = "concesiones_l1/1"

INVARIANT_INSTRUMENT = "unknown_instrument"
INVARIANT_MISSING_FIELD = "missing_required_field"
INVARIANT_KIND = "invalid_type"
INVARIANT_DATE = "invalid_date"
#: The field is there with the right type, and a CHECK of `grants` or `grantor_spellings` rejects its value.
INVARIANT_VALUE_OUT_OF_RANGE = "value_out_of_range"
INVARIANTS = frozenset(
    {
        INVARIANT_INSTRUMENT,
        INVARIANT_MISSING_FIELD,
        INVARIANT_KIND,
        INVARIANT_DATE,
        INVARIANT_VALUE_OUT_OF_RANGE,
    }
)

#: Source fields behind the NOT NULL columns; an empty string is not absent. `beneficiario` is checked first, apart.
#: `nivel2` and `urlBR` came filled in the whole fixture, but one day does not prove it, so they stay nullable.
_REQUIRED_FIELDS = (
    "id",
    "codConcesion",
    "fechaConcesion",
    "fechaAlta",
    "importe",
    "ayudaEquivalente",
    "instrumento",
    "idConvocatoria",
    "numeroConvocatoria",
    "convocatoria",
    "nivel1",
    "tieneProyecto",
    "idPersona",
)

#: Required strings with a `<> ''` CHECK. `instrumento` has one too and is checked where it is matched.
_REQUIRED_TEXT_FIELDS = (
    "codConcesion",
    "numeroConvocatoria",
    "convocatoria",
    "nivel1",
)

#: Nullable text columns. A non-string is rejected, never turned into text with `str()`.
_NULLABLE_TEXT_FIELDS = (
    "descripcionCooficial",
    "nivel2",
    "nivel3",
    "codigoInvente",
    "urlBR",
)

#: The grantor's three levels, which `spelling_key` joins with `SEPARATOR` and `ABSENT`.
_LEVEL_FIELDS = ("nivel1", "nivel2", "nivel3")

#: Required `bigint` fields. No range CHECK, but they must be real `int`s.
_REQUIRED_INTEGER_FIELDS = ("id", "idConvocatoria", "idPersona")


class NaturalPersonInL1(HardStop):
    """A record with a masked `beneficiario` reached L1.

    No layer stores a natural person from BDNS, and the filter runs before `l0_pages`, so this is our bug. It is never
    quarantined: a quarantine row would persist the person."""


class EmptyInstrumentTaxonomy(IngestError):
    """The instrument index was asked for with no rows: run `python -m boe_agent.commands.taxonomies`.

    Without this guard every record would miss the taxonomy and the whole window would go to quarantine."""


class QuarantinedRecord(NamedTuple):
    """A record that could not be normalised. `invariant` is one of `INVARIANTS` and `detail` names the field.

    It is a value and not an exception, so one bad record does not stop a window. `partial` is always `None` today."""

    invariant: str
    detail: str
    partial: dict | None


class Grant(NamedTuple):
    """One normalised row of the `grants` table. `TestDomainColumnsMatchTheMigration` ties its fields to the columns."""

    id: int
    grant_code: str
    grant_date: date
    registration_date: date
    beneficiary_nif: str | None
    beneficiary_raw: str
    person_id: int
    face_amount: Decimal
    aid_equivalent: Decimal
    aid_exceeds_face_amount: bool
    instrument: int
    instrument_raw: str
    call_id: int
    call_number: str
    call_title: str
    co_official_description: str | None
    level1: str
    level2: str | None
    level3: str | None
    invente_code: str | None
    url_br: str | None
    has_project: bool
    content_hash: str
    row_hash: str


def _normalize_instrument(description: str) -> str:
    """Collapses spaces and casefolds: BDNS writes the same instrument with `y` and `Y`."""
    return " ".join(description.split()).casefold()


def _sanitized_for_detail(text: str) -> str:
    """`text` with the mask character replaced, so it can go into `quarantine.detail`.

    A CHECK rejects `*` there, and raw source text may carry it."""
    return text.replace(MASK_PATTERN, "#")


def instrument_index(rows: list[tuple[int, str]]) -> dict[str, int]:
    """`normalised description -> id` from the `(id, description)` rows of the `instruments` taxonomy.

    Raises `EmptyInstrumentTaxonomy` with no rows, and `ValueError` when two different descriptions normalise alike."""
    if not rows:
        raise EmptyInstrumentTaxonomy(
            "the `instruments` taxonomy has no current row, so the instrument index would be empty and no record "
            "would match: the whole window would go to quarantine and `grants` would get no row. Nothing is parsed. "
            "This is an operating error and not a fault in the source data: load the taxonomy before projecting "
            "(`python -m boe_agent.commands.taxonomies`) and try again"
        )
    index: dict[str, int] = {}
    original_by_key: dict[str, str] = {}
    for id_, description in rows:
        key = _normalize_instrument(description)
        seen_before = original_by_key.get(key)
        if seen_before is not None and seen_before != description:
            raise ValueError(
                f"two different instrument descriptions normalise to the same key: {seen_before!r} and {description!r} "
                f"-> {key!r}; this is a bug in the taxonomy, not in a record"
            )
        original_by_key[key] = description
        index[key] = id_
    return index


def _absent(record: dict, field_name: str) -> bool:
    """The key is missing or `None`. An empty string does not count as absent."""
    return record.get(field_name) is None


def _or_none(value: object) -> object | None:
    """`value`, with `None` for an empty string. For the nullable columns.

    It checks no type: the value must have passed `_review_nullable_texts` first."""
    if value is None or value == "":
        return None
    return value


def _safe_repr(value: object) -> str:
    """`repr(value)`, or a description for an `int` past Python's digit limit for text conversion.

    The `NaturalPersonInL1` message must always be buildable, or a person would surface as the wrong error."""
    try:
        return repr(value)
    except ValueError:
        return f"<{type(value).__name__} not representable: past the digit limit>"


def _integer_exceeds_text_conversion(value: int) -> bool:
    """`True` if `str(value)` would fail on the int-to-str digit limit."""
    try:
        str(value)
    except ValueError:
        return True
    return False


def _amount_or_quarantine(value: object, field_name: str) -> Decimal | QuarantinedRecord:
    """The amount as a `Decimal`, or the `QuarantinedRecord` that says why not. Never raises.

    `bool` and non-numbers are an invalid type. Too many digits, negative and non-finite are out of range.
    A `float` goes through `str`: `Decimal(0.1)` is not `Decimal("0.1")`."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return QuarantinedRecord(INVARIANT_KIND, field_name, None)
    try:
        decimal = Decimal(str(value))
    except ValueError:
        return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, field_name, None)
    if _out_of_range(decimal):
        return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, field_name, None)
    return decimal


def _out_of_range(decimal: Decimal) -> bool:
    """`True` for a negative or non-finite amount, which `grants_amounts_not_negative` rejects.

    `json.loads` accepts bare `NaN` and `Infinity`. `is_finite()` goes first because `Decimal('NaN') < 0` raises."""
    return not decimal.is_finite() or decimal < 0


def _hashable_value(value: object) -> object:
    """`Decimal` and `date` as strings; every other type is JSON native."""
    if isinstance(value, (Decimal, date)):
        return str(value)
    return value


def _has_lone_surrogate(value: str) -> bool:
    r"""`True` if `value` holds an unpaired UTF-16 surrogate (`U+D800` to `U+DFFF`).

    `json.loads` accepts an orphan `\\uXXXX` escape and L0 stores it escaped, but a `text` column does not."""
    return any(0xD800 <= ord(character) <= 0xDFFF for character in value)


def _first_unserializable_field(data: dict) -> str | None:
    """The first field of `data` that cannot be written as UTF-8 text, or `None`.

    That is a string with a lone surrogate, or an `int` past the text conversion limit, which `json.dumps` rejects.
    Only the first level is inspected."""
    for field_name, value in data.items():
        if isinstance(value, str) and _has_lone_surrogate(value):
            return field_name
        if (
            isinstance(value, int)
            and not isinstance(value, bool)
            and _integer_exceeds_text_conversion(value)
        ):
            return field_name
    return None


def _review_beneficiary(record: dict) -> QuarantinedRecord | None:
    """Runs first because the natural person check depends on `beneficiario`.

    Raises `NaturalPersonInL1` when it starts with the mask; this is the module's only exception."""
    beneficiary = record.get("beneficiario")
    if beneficiary is None:
        return QuarantinedRecord(INVARIANT_MISSING_FIELD, "beneficiario", None)
    if not isinstance(beneficiary, str):
        return QuarantinedRecord(INVARIANT_KIND, "beneficiario", None)
    if not beneficiary.strip():
        # The table rejects the value (`grants_beneficiary_not_empty`), not the type.
        return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, "beneficiario", None)

    if is_initial_mask(beneficiary):
        # `_safe_repr`: a huge integer `id` must not stop this exception from being raised.
        raise NaturalPersonInL1(
            f"record {_safe_repr(record.get('id'))} (fechaConcesion={_safe_repr(record.get('fechaConcesion'))}) "
            f"is a masked natural person; it is not quarantined because the scope filter should have dropped "
            f"it before L0: this is our bug and not a source anomaly"
        )

    if contains_mask(beneficiary):
        # Not the BDNS pattern, which starts the value, but `grants_beneficiary_not_masked` rejects `*` anywhere.
        return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, "beneficiario", None)
    return None


def _review_presence(record: dict) -> QuarantinedRecord | None:
    """Absence only: see `_REQUIRED_FIELDS`."""
    for field_name in _REQUIRED_FIELDS:
        if _absent(record, field_name):
            return QuarantinedRecord(INVARIANT_MISSING_FIELD, field_name, None)
    return None


def _review_integers(record: dict) -> QuarantinedRecord | None:
    """The required `bigint` fields must be real `int`s; `bool` does not count."""
    for field_name in _REQUIRED_INTEGER_FIELDS:
        value = record[field_name]
        if isinstance(value, bool) or not isinstance(value, int):
            return QuarantinedRecord(INVARIANT_KIND, field_name, None)
    return None


def _review_required_texts(record: dict) -> QuarantinedRecord | None:
    """Type first, then value: `_REQUIRED_TEXT_FIELDS` must be non-blank strings."""
    for field_name in _REQUIRED_TEXT_FIELDS:
        value = record[field_name]
        if not isinstance(value, str):
            return QuarantinedRecord(INVARIANT_KIND, field_name, None)
        if not value.strip():
            # Blank counts as empty. `_build` still stores the value verbatim.
            return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, field_name, None)
    return None


def _review_nullable_texts(record: dict) -> QuarantinedRecord | None:
    """Nullable does not mean any type: a present value must be a string."""
    for field_name in _NULLABLE_TEXT_FIELDS:
        value = record.get(field_name)
        if value is not None and not isinstance(value, str):
            return QuarantinedRecord(INVARIANT_KIND, field_name, None)
    return None


def _review_key_markers(record: dict) -> QuarantinedRecord | None:
    """No level may hold a `spelling_key` marker.

    `grants` would take it, but `grantor_spellings` would not, and its recomputation over the whole table would stop
    on that record every run."""
    for field_name in _LEVEL_FIELDS:
        value = record.get(field_name) or ""
        if SEPARATOR in value or ABSENT in value:
            return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, field_name, None)
    return None


#: Checks that produce no value, each returning `None` or a quarantine. The order picks the reason of a record with
#: two defects, and `_review_beneficiary` goes first because a natural person beats every other classification.
_LADDER = (
    _review_beneficiary,
    _review_presence,
    _review_integers,
    _review_required_texts,
    _review_nullable_texts,
    _review_key_markers,
)


def _date_or_quarantine(value: object, field_name: str) -> date | QuarantinedRecord:
    """The ISO date, or `INVARIANT_DATE`. Never raises."""
    if not isinstance(value, str):
        return QuarantinedRecord(INVARIANT_DATE, field_name, None)
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return QuarantinedRecord(INVARIANT_DATE, field_name, None)


def _instrument_or_quarantine(
    value: object, instruments: dict[str, int]
) -> int | QuarantinedRecord:
    """The taxonomy id for the free text of `instrumento`, or why there is none.

    A non-string and a blank are not an unknown instrument: that label sends the reader to the taxonomy."""
    if not isinstance(value, str):
        return QuarantinedRecord(INVARIANT_KIND, "instrumento", None)
    if not value.strip():
        return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, "instrumento", None)
    instrument_id = instruments.get(_normalize_instrument(value))
    if instrument_id is None:
        return QuarantinedRecord(
            INVARIANT_INSTRUMENT,
            f"instrumento={_sanitized_for_detail(value)!r}",
            None,
        )
    return instrument_id


#: The name each field had when the first `row_hash` was stored. The hash covers these names, so changing one
#: makes every stored grant look modified. New fields take their own name.
HASHED_AS = {
    "id": "id",
    "grant_code": "cod_concesion",
    "grant_date": "fecha_concesion",
    "registration_date": "fecha_alta",
    "beneficiary_nif": "nif_beneficiario",
    "beneficiary_raw": "beneficiario_raw",
    "person_id": "id_persona",
    "face_amount": "importe",
    "aid_equivalent": "ayuda_equivalente",
    "aid_exceeds_face_amount": "ayuda_supera_importe",
    "instrument": "instrumento",
    "instrument_raw": "instrumento_raw",
    "call_id": "id_convocatoria",
    "call_number": "numero_convocatoria",
    "call_title": "convocatoria",
    "co_official_description": "descripcion_cooficial",
    "level1": "nivel1",
    "level2": "nivel2",
    "level3": "nivel3",
    "invente_code": "codigo_invente",
    "url_br": "url_br",
    "has_project": "tiene_proyecto",
}


def _build(
    record: dict,
    *,
    face_amount: Decimal,
    aid_equivalent: Decimal,
    has_project: bool,
    grant_date: date,
    registration_date: date,
    instrument: int,
) -> Grant | QuarantinedRecord:
    """The `Grant` from the validated record and the converted values; everything else is copied verbatim.

    It also hashes, so it can still return a `QuarantinedRecord`."""
    beneficiary = record["beneficiario"]
    field_values = {
        "id": record["id"],
        "grant_code": record["codConcesion"],
        "grant_date": grant_date,
        "registration_date": registration_date,
        "beneficiary_nif": _extract_nif(beneficiary),
        "beneficiary_raw": beneficiary,
        "person_id": record["idPersona"],
        "face_amount": face_amount,
        "aid_equivalent": aid_equivalent,
        "aid_exceeds_face_amount": aid_equivalent > face_amount,
        "instrument": instrument,
        "instrument_raw": record["instrumento"],
        "call_id": record["idConvocatoria"],
        "call_number": record["numeroConvocatoria"],
        "call_title": record["convocatoria"],
        "co_official_description": _or_none(record.get("descripcionCooficial")),
        "level1": record["nivel1"],
        "level2": _or_none(record.get("nivel2")),
        "level3": _or_none(record.get("nivel3")),
        "invente_code": _or_none(record.get("codigoInvente")),
        "url_br": _or_none(record.get("urlBR")),
        "has_project": has_project,
    }

    # Names the field before `content_hash`, which hashes the whole record, breaks on it.
    broken_field = _first_unserializable_field(record)
    if broken_field is not None:
        return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, broken_field, None)

    # Safety net for a huge integer nested in a list or dict, which the check above does not see. `ValueError` and
    # not `Exception`, so a programming bug never turns into quarantine. A nested surrogate is hashed escaped.
    try:
        content_hash = canonical.canonical_hash(canonical.serialize_canonical([record]))
        hashable_values = {HASHED_AS[name]: _hashable_value(value) for name, value in field_values.items()}
        row_hash = canonical.canonical_hash(canonical.serialize_canonical([hashable_values]))
    except ValueError:
        return QuarantinedRecord(INVARIANT_VALUE_OUT_OF_RANGE, "record", None)

    return Grant(**field_values, content_hash=content_hash, row_hash=row_hash)


def parse(record: dict, *, instruments: dict[str, int]) -> Grant | QuarantinedRecord:
    """One raw `concesiones/busqueda` record as a `Grant`, or the `QuarantinedRecord` that says why not.

    Raises only `NaturalPersonInL1`. `instruments` comes from `instrument_index`. The first problem found wins,
    in the order of `_LADDER` and then of the conversions below. A missing or `None` field, a value the table or
    the hash rejects and a value of the wrong type are three different invariants."""
    for rung in _LADDER:
        quarantine = rung(record)
        if quarantine is not None:
            return quarantine

    face_amount = _amount_or_quarantine(record["importe"], "importe")
    if isinstance(face_amount, QuarantinedRecord):
        return face_amount

    aid_equivalent = _amount_or_quarantine(record["ayudaEquivalente"], "ayudaEquivalente")
    if isinstance(aid_equivalent, QuarantinedRecord):
        return aid_equivalent

    has_project = record["tieneProyecto"]
    if not isinstance(has_project, bool):
        # Not `bool(value)`: `bool("false")` is `True`.
        return QuarantinedRecord(INVARIANT_KIND, "tieneProyecto", None)

    grant_date = _date_or_quarantine(record["fechaConcesion"], "fechaConcesion")
    if isinstance(grant_date, QuarantinedRecord):
        return grant_date

    registration_date = _date_or_quarantine(record["fechaAlta"], "fechaAlta")
    if isinstance(registration_date, QuarantinedRecord):
        return registration_date

    instrument = _instrument_or_quarantine(record["instrumento"], instruments)
    if isinstance(instrument, QuarantinedRecord):
        return instrument

    return _build(
        record,
        face_amount=face_amount,
        aid_equivalent=aid_equivalent,
        has_project=has_project,
        grant_date=grant_date,
        registration_date=registration_date,
        instrument=instrument,
    )
