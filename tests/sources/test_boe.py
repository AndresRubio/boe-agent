"""The walk over a BOE daily summary: a dict in, identifiers out."""

from datetime import date

import pytest

from boe_agent.sources.boe import (
    UnexpectedDocument,
    NoSection5A,
    UnreadableSummary,
    is_missing_edition,
    require_document,
    identifier_of_summary,
    identifiers_5a,
    notice_url,
    summary_url,
)


def _summary(sections: list[dict]) -> dict:
    return {"data": {"sumario": {
        "metadatos": {"publicacion": "BOE", "fecha_publicacion": "20250312"},
        "diario": [{"numero": "61",
                    "sumario_diario": {"identificador": "BOE-S-2025-61"},
                    "seccion": sections}],
    }}}


def _summary_5a(departments) -> dict:
    return _summary([{"codigo": "5A", "departamento": departments}])


def _department(name: str, items):
    return {"codigo": "C", "nombre": name, "item": items}


def _item(ident: str) -> dict:
    return {"identificador": ident, "titulo": "t", "url_xml": {"texto": "u"}}


def _department_texto(name: str, text):
    """A department that hangs its notices under `texto` and not `item`, as the only one of 2025-08-15 does."""
    return {"codigo": "C", "nombre": name, "texto": text}


def _ids(*numbers: int) -> list[str]:
    return [f"BOE-B-2025-{n}" for n in numbers]


class TestAnItemMayBeAListOrALoneObject:
    """7 of the 15 departments of 2025-03-12 bring `item` as a lone object."""

    @pytest.mark.parametrize(
        ("departments", "expected"),
        [
            ([_department("A", [_item("BOE-B-2025-1"), _item("BOE-B-2025-2")])], _ids(1, 2)),
            ([_department("A", _item("BOE-B-2025-1"))], _ids(1)),
            (
                [
                    _department("A", [_item("BOE-B-2025-1")]),
                    _department("B", _item("BOE-B-2025-2")),
                    _department("C", [_item("BOE-B-2025-3"), _item("BOE-B-2025-4")]),
                ],
                _ids(1, 2, 3, 4),
            ),
        ],
        ids=["list", "lone object", "mixed, in summary order"],
    )
    def test_collects_every_item(self, departments, expected):
        assert identifiers_5a(_summary_5a(departments)) == expected


class TestNormalizationCoversAllLevels:
    """`departamento` and `seccion` can collapse to a lone object like `item`, though no such day has been seen."""

    def test_a_single_lone_department(self):
        s = _summary_5a(_department("A", [_item("BOE-B-2025-1")]))
        assert identifiers_5a(s) == ["BOE-B-2025-1"]

    def test_a_single_lone_section(self):
        s = {"data": {"sumario": {
            "metadatos": {},
            "diario": [{"numero": "1",
                        "sumario_diario": {"identificador": "BOE-S-2025-1"},
                        "seccion": {"codigo": "5A", "departamento": [
                            _department("A", [_item("BOE-B-2025-1")])]}}],
        }}}
        assert identifiers_5a(s) == ["BOE-B-2025-1"]


class TestADepartmentMayHangItsItemsUnderTexto:
    """Some departments put a `texto` level above `item`; skipping it loses their notices with no error."""

    @pytest.mark.parametrize(
        ("departments", "expected"),
        [
            # The shape of 2025-08-15: `texto` holds only `item`, a lone object.
            ([_department_texto("A", {"item": _item("BOE-B-2025-1")})], _ids(1)),
            ([_department_texto("A", {"item": [_item("BOE-B-2025-1"), _item("BOE-B-2025-2")]})], _ids(1, 2)),
            # A `texto` that is a list has not been seen; it would be the same serializer collapse.
            (
                [_department_texto("A", [{"item": _item("BOE-B-2025-1")}, {"item": [_item("BOE-B-2025-2")]}])],
                _ids(1, 2),
            ),
            # The silent case: with direct items in the same 5A the empty 5A guard does not fire.
            (
                [
                    _department("A", [_item("BOE-B-2025-1")]),
                    _department_texto("B", {"item": _item("BOE-B-2025-2")}),
                    _department("C", _item("BOE-B-2025-3")),
                    _department_texto("D", {"item": [_item("BOE-B-2025-4"), _item("BOE-B-2025-5")]}),
                    _department("E", [_item("BOE-B-2025-6"), _item("BOE-B-2025-7")]),
                ],
                _ids(1, 2, 3, 4, 5, 6, 7),
            ),
        ],
        ids=["lone item", "item list", "texto list", "mixed day"],
    )
    def test_collects_the_items_under_texto(self, departments, expected):
        assert identifiers_5a(_summary_5a(departments)) == expected


class TestADepartmentOfUnknownShapeIsNotAZero:
    """`item` and `texto` are read; any other shape is refused, never counted as zero."""

    @pytest.mark.parametrize(
        ("departments", "named"),
        [
            # `epigrafe` exists in other sections and has not been seen in a 5A.
            (
                [{"codigo": "C", "nombre": "A",
                  "epigrafe": [{"nombre": "e", "item": [_item("BOE-B-2025-1")]}]}],
                "epigrafe",
            ),
            # The departments that are understood must not hide the unknown one.
            (
                [_department("A", [_item("BOE-B-2025-1")]), {"codigo": "C", "nombre": "B", "epigrafe": []}],
                None,
            ),
            ([_department_texto("A", {"epigrafe": [{"nombre": "e"}]})], "epigrafe"),
            # A present and empty `item`: a department exists because it published something.
            ([_department("A", [_item("BOE-B-2025-1")]), _department("B", [])], None),
        ],
        ids=["neither item nor texto", "among known ones", "texto without item", "empty item"],
    )
    def test_is_unreadable_and_names_the_keys(self, departments, named):
        with pytest.raises(UnreadableSummary, match=named):
            identifiers_5a(_summary_5a(departments))


class TestOnlySection5A:
    def test_ignores_the_other_sections(self):
        s = _summary([
            {"codigo": "1", "departamento": [_department("X", [_item("BOE-A-2025-9")])]},
            {"codigo": "5A", "departamento": [_department("A", [_item("BOE-B-2025-1")])]},
            {"codigo": "5B", "departamento": [_department("Z", [_item("BOE-B-2025-8")])]},
        ])
        assert identifiers_5a(s) == ["BOE-B-2025-1"]

    def test_no_section_5a_is_an_error_not_an_empty_list(self):
        s = _summary([{"codigo": "1", "departamento": [_department("X", [_item("BOE-A-2025-9")])]}])
        with pytest.raises(NoSection5A):
            identifiers_5a(s)

    def test_1_january_2025_has_no_5a_and_is_not_an_unreadable_summary(self):
        """An ordinary edition with sections 1, 2A, 2B and 3 and no 5A: a complete day with no notices.

        Synthetic, because the real 2A names natural persons."""
        s = _summary([
            {"codigo": "1", "departamento": [_department("X", [_item("BOE-A-2025-1")])]},
            {"codigo": "2A", "departamento": [_department("Y", _item("BOE-A-2025-2"))]},
            {"codigo": "2B", "departamento": [_department("Y", [_item("BOE-A-2025-3")])]},
            {"codigo": "3", "departamento": [_department("Z", [_item("BOE-A-2025-4")])]},
        ])
        with pytest.raises(NoSection5A) as exc:
            identifiers_5a(s)
        # The caller tells them apart by class, so neither may become a subclass of the other.
        assert not isinstance(exc.value, UnreadableSummary)


class TestAShapeWeDoNotKnow:
    """`UnreadableSummary` says the walk does not understand the body, so the day cannot be called complete."""

    @pytest.mark.parametrize(
        "summary",
        [
            _summary_5a([]),
            {"data": {"sumario": {"metadatos": {}}}},
            {"data": {"sumario": {"diario": []}}},
        ],
        ids=["5A without identifiers", "no diario", "empty diario"],
    )
    def test_is_unreadable(self, summary):
        with pytest.raises(UnreadableSummary):
            identifiers_5a(summary)


class TestDoesNotInventIdentifiers:
    def test_an_item_without_identifier_is_an_error(self):
        s = _summary_5a([_department("A", [{"titulo": "no identifier"}])])
        with pytest.raises(UnreadableSummary):
            identifiers_5a(s)


class TestSummaryIdentifier:
    def test_the_happy_path_returns_the_days_identifier(self):
        s = _summary_5a([_department("A", [_item("BOE-B-2025-1")])])
        assert identifier_of_summary(s) == "BOE-S-2025-61"

    def test_a_summary_not_declaring_its_identifier_is_unreadable(self):
        # A named error, not a raw `KeyError`, and not `NoSection5A`.
        with pytest.raises(UnreadableSummary):
            identifier_of_summary({"data": {"sumario": {"diario": []}}})


class TestTheUrls:
    def test_the_summary_carries_the_compact_date(self):
        assert summary_url(date(2025, 3, 12)).endswith("/sumario/20250312")

    def test_the_summary_takes_a_date_not_a_string(self):
        with pytest.raises((AttributeError, TypeError)):
            summary_url("20250312")

    def test_the_notice_goes_by_id(self):
        assert notice_url("BOE-B-2025-8957").endswith("xml.php?id=BOE-B-2025-8957")


class TestSundayIsObserved:
    """The request is always made; only on a Sunday is a 404 an expected absence."""

    @pytest.mark.parametrize(
        ("day", "expected"),
        # 1 January publishes as usual, so there is no holiday calendar.
        [(date(2025, 3, 9), True), (date(2025, 3, 12), False), (date(2025, 1, 1), False)],
        ids=["sunday", "wednesday", "weekday holiday"],
    )
    def test_only_sunday_accepts_absence(self, day, expected):
        assert is_missing_edition(day) is expected


class TestTheErrorEnvelopeIsNotANotice:
    """The BOE error envelope is well formed XML, so with a 200 it gets past the client."""

    def test_a_real_document_passes(self):
        require_document('<?xml version="1.0"?><documento><metadatos/></documento>',
                         "BOE-B-2025-8957")

    @pytest.mark.parametrize(
        "body",
        [
            '<?xml version="1.0"?><response><status><code>404</code></status><data/></response>',
            "<documento",
        ],
        ids=["error envelope", "broken xml"],
    )
    def test_anything_else_does_not(self, body):
        with pytest.raises(UnexpectedDocument):
            require_document(body, "BOE-B-2025-8957")
