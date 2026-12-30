"""Tests of the BOE notice parser: XML in, contracts out, offline.

The fixtures in `tests/fixtures/boe/` are real except for the fabricated names of persons."""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from boe_agent.parsing import notices
from boe_agent.parsing.notices import (
    Contract,
    QuarantinedContract,
    NotAFormalization,
    parse,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "boe" / "notices"


def _notice(identifier: str) -> str:
    return (FIXTURE / f"{identifier}.xml").read_text(encoding="utf-8")


def _all_notices() -> list[tuple[str, str]]:
    return [(p.stem, p.read_text(encoding="utf-8")) for p in sorted(FIXTURE.glob("*.xml"))]


class TestTheRuleIsTheLabel:
    """`Adjudicatarios` is in every formalization, but its number is 12 in most and 5 in template B, where elsewhere 5
    means another block."""

    def test_the_32_formalizations_yield_at_least_one_awardee(self):
        # 29 formalizations of the captured day, plus 2696, 1075 and 385.
        formalizations = [
            (i, t) for i, t in _all_notices() if "Formalización contrato" in t
        ]
        assert len(formalizations) == 32, "the fixture changed population"
        # Among them three template B notices (root 5), which a parser anchored on the number would lose.
        by_root = Counter(
            re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios", t).group(1)
            for _, t in formalizations
        )
        assert by_root == {"12": 29, "5": 3}, "the fixture changed population"
        for identifier, text in formalizations:
            output = parse(text, identifier)
            assert isinstance(output, list), f"{identifier}: {output}"
            # An empty result is an error, not data.
            assert output, f"{identifier}: empty list"


class TestDepthDecidesWhetherThereAreLots:
    def test_without_lots_the_lot_is_none(self):
        # `12.1) Nombre` has two segments, a field index and not a lot.
        output = parse(_notice("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert [c.lot for c in output] == [None]

    def test_with_lots_the_middle_segment_is_the_lot(self):
        # `12.1.1` and `12.2.1` have three: lots 1 and 2.
        output = parse(_notice("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert sorted(c.lot for c in output) == ["1", "2"]


class TestTheAmountIsThatOfTheSelectedBid:
    def test_reads_the_spanish_format(self):
        # 9001 has a selected value of 627.792,00, a highest of 32,45 and a lowest of 20,00.
        text = _notice("BOE-B-2025-9001")
        # Positive control: the selected value exceeds the highest one (unit prices).
        assert "627.792,00 euros" in text and "32,45 euros" in text
        output = parse(text, "BOE-B-2025-9001")
        assert output[0].award_amount == Decimal("627792.00")

    def test_every_lot_carries_its_own(self):
        output = parse(_notice("BOE-B-2025-8986"), "BOE-B-2025-8986")
        by_lot = {c.lot: c.award_amount for c in output}
        assert by_lot == {"1": Decimal("222401.01"), "2": Decimal("201343.23")}


#: The only fields L1 takes from a notice, a closed allow list: winners and final amounts, never the bidding.
#: A deny list would let in a name nobody foresaw.
L1_FIELDS = (
    "document_id",
    "lot",
    "awardee_raw",
    "awardee_nif",
    "award_amount",
    "buyer_nif",
    "buyer_raw",
    "buyer_nuts",
    "department_code",
    "department_raw",
    "procedure_code",
    "procedure_raw",
    "contract_type_code",
    "contract_type_raw",
    "cpv_codes",
    "cpv_raw",
    "is_sme",
    "row_hash",
)


class TestL1CarriesNothingFromTheBidding:
    """Offer values and counts stay in L0.

    Unit price contracts make the selected value exceed the highest offer, so those figures cannot be added up."""

    def test_the_set_of_fields_is_closed(self):
        assert Contract._fields == L1_FIELDS

    def test_the_parser_version_is_pinned(self):
        # The version moves whenever the same bytes give another `row_hash`; pinned so that a change is not forgotten.
        assert notices.PARSER_VERSION == "anuncios_l1/8"


class TestATenderIsNotADefect:
    """A document that legitimately lacks what we look for must not arrive like one we do not understand."""

    def test_a_tender_raises_its_own_signal(self):
        tender = next(i for i, t in _all_notices() if "Licitación" in t and "Formalización" not in t)
        with pytest.raises(NotAFormalization):
            parse(_notice(tender), tender)

    @pytest.mark.parametrize(
        ("label", "notice_mode", "does_not_award"),
        [
            pytest.param('<modalidad codigo="L">Licitación</modalidad>', "Licitación", True,
                         id="tender"),
            pytest.param('<modalidad codigo="O">Otros</modalidad>', "Otros", False, id="other"),
            pytest.param('<modalidad codigo="A">Adjudicación</modalidad>', "Adjudicación", False,
                         id="award"),
            pytest.param('<modalidad codigo="F"></modalidad>', "", False, id="empty"),
            pytest.param("", None, False, id="no-label"),
        ],
    )
    def test_the_signal_says_which_mode_it_read_and_if_it_awards_nothing(
        self, label, notice_mode, does_not_award
    ):
        # Contracts and quarantines close only on a notice that states it awards nothing. A missing, empty or unknown
        # mode, `Otros` included, says only that it does not read as a formalization.
        formalization = "BOE-B-2025-8960"
        original = _notice(formalization)
        text = original.replace(
            '<modalidad codigo="F">Formalización contrato</modalidad>', label
        )
        assert text != original
        with pytest.raises(NotAFormalization) as signal_name:
            parse(text, formalization)
        assert (signal_name.value.notice_mode, signal_name.value.says_no_award) == (notice_mode, does_not_award)


class TestWhatIsNotUnderstoodIsQuarantined:
    def test_a_formalization_without_awardee_block_is_quarantined(self):
        text = _notice("BOE-B-2025-8960").replace("Adjudicatarios", "Agraciados")
        output = parse(text, "BOE-B-2025-8960")
        assert isinstance(output, QuarantinedContract)
        assert output.invariant == "no_awardees"
        assert "Adjudicatarios" in output.detail

    def test_a_formalization_without_amount_is_quarantined(self):
        text = _notice("BOE-B-2025-8960").replace("Valor de las ofertas", "Precio")
        output = parse(text, "BOE-B-2025-8960")
        assert isinstance(output, QuarantinedContract)

    def test_a_broken_xml_is_quarantined_and_does_not_crash(self):
        output = parse("<documento", "BOE-B-2025-0000")
        assert isinstance(output, QuarantinedContract)
        assert output.invariant == "unreadable_xml"

    BUYER = "<dd>Dirección Adjunta de Medios Personales"

    def _with_buyer(self, prefix: str, *, in_cdata: bool) -> str:
        text = _notice("BOE-B-2025-8960")
        assert text.count(self.BUYER) == text.count("<texto>") == 1
        text = text.replace(self.BUYER, self.BUYER.replace("<dd>", f"<dd>{prefix}"))
        if in_cdata:
            text = text.replace("<texto>", "<texto><![CDATA[").replace("</texto>", "]]></texto>")
        return text

    @pytest.mark.parametrize("in_cdata", [False, True], ids=["text", "cdata"])
    @pytest.mark.parametrize(
        "illegal", ["\x1e", "\x1f", "&#30;", "&#x1F;", "&#0;", "&#xD800;", "&#x110000;"]
    )
    def test_a_character_xml_forbids_reaches_no_contract(self, illegal, in_cdata):
        # `buyer_spellings` rejects U+001E and U+001F and `text` the others. In CDATA a reference is text for expat,
        # but `_unescape` would resolve it.
        text = self._with_buyer(illegal, in_cdata=in_cdata)
        output = parse(text, "BOE-B-2025-8960")
        assert isinstance(output, QuarantinedContract)
        assert output.invariant == "unreadable_xml"

    def test_a_legal_reference_in_cdata_does_not_set_the_notice_aside(self):
        output = parse(self._with_buyer("&#65; ", in_cdata=True), "BOE-B-2025-8960")
        assert isinstance(output, list), output
        assert output[0].buyer_raw is not None
        assert output[0].buyer_raw.startswith("A Dirección Adjunta")


class TestInventsNothing:
    def test_the_number_of_contracts_is_that_of_declared_awardees(self):
        # The awardee count is checked against a count made outside the parser, by regex on the text.
        for identifier, text in _all_notices():
            if "Formalización contrato" not in text:
                continue
            m = re.search(r"<dt>\s*(\d+)\.\s*Adjudicatarios[^<]*</dt>\s*<dd>", text)
            root = m.group(1)
            declared = len(
                re.findall(rf"<dt>\s*{root}(?:\.\d+)+\)?\s*Nombre:?\s*</dt>", text)
            )
            output = parse(text, identifier)
            assert len(output) == declared, identifier

    def test_every_contract_carries_its_document(self):
        output = parse(_notice("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert {c.document_id for c in output} == {"BOE-B-2025-8986"}


class TestTheBuyerComesFromTheNotice:
    """The buyer comes from the `Poder adjudicador` block and the `<departamento codigo>` of the metadata."""

    def test_the_buyer_nif_comes_from_block_1_2(self):
        # BOE-B-2025-8960: the closing period is not part of the NIF.
        output = parse(_notice("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert [c.buyer_nif for c in output] == ["S2826007C"]
        # The buyer's NIF is not the awardee's.
        assert output[0].buyer_nif != output[0].awardee_nif

    def test_the_name_and_the_nuts_come_from_the_same_block(self):
        # BOE-B-2025-8960: name and NUTS code, without the closing period.
        output = parse(_notice("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert output[0].buyer_raw == (
            "Dirección Adjunta de Medios Personales y Materiales de la "
            "Abogacía General del Estado"
        )
        assert output[0].buyer_nuts == "ES300"
        # Neither the address nor the phone of the block leaks in.
        assert output[0].buyer_raw != "Marqués de la Ensenada 8"

    def test_the_department_comes_from_the_metadata_not_the_text(self):
        # The department is only in the metadata.
        output = parse(_notice("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert output[0].department_code == "9585"
        assert output[0].department_raw == (
            "Ministerio de la Presidencia, Justicia y Relaciones con las Cortes"
        )
        # And it is neither the NIF nor the name of the buyer.
        assert output[0].department_raw != output[0].buyer_raw

    def test_the_label_rules_even_if_the_root_changes(self):
        # The block is number 1 in every fixture that has it, so it is renumbered to check that the label decides.
        text = _notice("BOE-B-2025-8960").replace(
            "<dt>1. Poder adjudicador: </dt>", "<dt>7. Poder adjudicador: </dt>"
        )
        output = parse(text, "BOE-B-2025-8960")
        assert [c.buyer_nif for c in output] == ["S2826007C"]

    def test_a_notice_without_authority_block_is_not_quarantined(self):
        # The four fixtures without the block are not formalizations, so it is also removed from one that is.
        without_block = [
            i
            for i, t in _all_notices()
            if not re.search(r"<dt>\s*\d+\.\s*Poder adjudicador", t)
        ]
        assert sorted(without_block) == [
            "BOE-B-2025-29615",
            "BOE-B-2025-8980",
            "BOE-B-2025-8984",
            "BOE-B-2025-9002",
        ]
        for identifier in without_block:
            with pytest.raises(NotAFormalization):
                parse(_notice(identifier), identifier)

        text = _notice("BOE-B-2025-8960").replace("Poder adjudicador", "Quien compra")
        output = parse(text, "BOE-B-2025-8960")
        assert isinstance(output, list), output
        assert output[0].buyer_nif is None
        assert output[0].buyer_raw is None
        assert output[0].buyer_nuts is None
        # Absence is not an empty string: a CHECK rejects `''`.
        assert output[0].buyer_nif != ""
        assert output[0].buyer_raw != ""
        assert output[0].buyer_nuts != ""
        # The department lives outside the block and stays.
        assert output[0].department_code == "9585"

    def test_a_names_trailing_space_is_preserved(self):
        # BOE-B-2025-8996 publishes `… Servicios Sociales .`: the period goes, the space stays, as published.
        _, name, _, _, _ = notices._contracting_authority(_notice("BOE-B-2025-8996"))
        assert name == (
            "Subdirección General de Análisis Presupuestario y Gestión "
            "Financiera del Instituto de Mayores y Servicios Sociales "
        )
        assert name != name.strip()


class TestProcedureAndKindComeFromTheAnalysis:
    """Procedure and contract type are in the `<analisis>` block of the metadata, with code and text."""

    def test_negotiated_without_notice_comes_with_its_code_and_text(self):
        # BOE-B-2025-8995.
        output = parse(_notice("BOE-B-2025-8995"), "BOE-B-2025-8995")
        assert [
            (c.procedure_code, c.procedure_raw,
             c.contract_type_code, c.contract_type_raw)
            for c in output
        ] == [("3", "Negociado sin publicidad", "2", "Servicios")]

    def test_an_empty_code_is_none_and_never_the_empty_string(self):
        # BOE-B-2025-8987 publishes `<procedimiento codigo=""/>`, and a CHECK rejects `''`.
        (contract,) = parse(_notice("BOE-B-2025-8987"), "BOE-B-2025-8987")
        assert contract.procedure_code is None
        assert contract.procedure_raw is None
        # The type of that notice is there.
        assert (contract.contract_type_code, contract.contract_type_raw) == (
            "2", "Servicios",
        )

    def test_every_lot_carries_the_procedure_of_its_notice(self):
        # The procedure belongs to the notice and both lots of 8986 repeat it.
        output = parse(_notice("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert {(c.lot, c.procedure_code, c.procedure_raw) for c in output} == {
            ("1", "1", "Abierto"),
            ("2", "1", "Abierto"),
        }

    def test_the_whole_fixture(self):
        procedures, kinds = Counter(), Counter()
        for identifier, text in _all_notices():
            try:
                output = parse(text, identifier)
            except NotAFormalization:
                continue
            for c in output:
                procedures[c.procedure_code] += 1
                kinds[(c.contract_type_code, c.contract_type_raw)] += 1
        assert procedures == {"1": 29, "3": 3, None: 38}
        assert kinds == {
            ("2", "Servicios"): 28, ("1", "Suministros"): 41, ("3", "Obras"): 1,
        }

    def test_it_is_read_from_the_analysis_block_and_nowhere_else(self):
        # Without `<analisis>` the four are `None` and the notice is not quarantined.
        text = (
            _notice("BOE-B-2025-8995")
            .replace("<analisis>", "<otro>")
            .replace("</analisis>", "</otro>")
        )
        output = parse(text, "BOE-B-2025-8995")
        assert isinstance(output, list), output
        assert [
            (c.procedure_code, c.procedure_raw,
             c.contract_type_code, c.contract_type_raw)
            for c in output
        ] == [(None, None, None, None)]


class TestTheProcedureGoesIntoRowHash:
    """The same bytes with another procedure are another contract, or a source correction would read as `unchanged`."""

    PROCEDURE = '<procedimiento codigo="1">Abierto</procedimiento>'
    KIND = '<tipo codigo="2">Servicios</tipo>'

    def _pair(self, old_value: str, new_value: str) -> tuple[Contract, Contract]:
        text = _notice("BOE-B-2025-8960")
        assert text.count(old_value) == 1, old_value
        first = parse(text, "BOE-B-2025-8960")
        second = parse(text.replace(old_value, new_value), "BOE-B-2025-8960")
        assert isinstance(first, list) and isinstance(second, list)
        (before,) = first
        (after,) = second
        return before, after

    def test_changing_only_the_procedure_moves_the_hash(self):
        before, after = self._pair(
            self.PROCEDURE,
            '<procedimiento codigo="3">Negociado sin publicidad</procedimiento>',
        )
        assert (after.procedure_code, after.procedure_raw) == (
            "3", "Negociado sin publicidad",
        )
        # Nothing else moved...
        blanked = dict(procedure_code=None, procedure_raw=None, row_hash="")
        assert before._replace(**blanked) == after._replace(**blanked)
        # ...and the hash did.
        assert before.row_hash != after.row_hash

    def test_changing_only_the_kind_moves_the_hash(self):
        before, after = self._pair(self.KIND, '<tipo codigo="1">Suministros</tipo>')
        blanked = dict(contract_type_code=None, contract_type_raw=None, row_hash="")
        assert before._replace(**blanked) == after._replace(**blanked)
        assert before.row_hash != after.row_hash


#: The key of one awardee; lot and NIF may be missing.
Key = tuple[str, str | None, str, str | None]

#: `(document_id, lot, awardee_raw, awardee_nif) -> award_amount` of each fixture, in parser order. A current
#: contract is keyed by notice, lot and awardee: a change there would read as one awardee withdrawn and one new.
UNCHANGED_KEYS: dict[Key, Decimal] = {
    ('BOE-B-2025-1075', '1', 'Logística Fabricados Cuatro, S.A', 'B20912408'): Decimal('26255000.00'),
    ('BOE-B-2025-1075', '1', 'Mantenimientos Fabricados Cuatro, S.A', 'A80473424'): Decimal('26255000.00'),
    ('BOE-B-2025-1075', '2', 'Instalaciones Fabricados Cuatro, S.A', None): Decimal('12222000.00'),
    ('BOE-B-2025-2696', '1', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Mantenimientos Fabricados Tres, S.A', 'A28012342'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '1', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('91200000.00'),
    ('BOE-B-2025-2696', '2', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '2', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('37920000.00'),
    ('BOE-B-2025-2696', '3', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Ingeniería Fabricados Cuatro, S.A', 'B85432805'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Mantenimientos Fabricados Tres, S.A', 'A28012342'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '3', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('49440000.00'),
    ('BOE-B-2025-2696', '4', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Ingeniería Fabricados Cuatro, S.A', 'B85432805'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Mantenimientos Fabricados Tres, S.A', 'A28012342'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Montajes Fabricados Cuatro, S.A', 'B61768511'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Servicios Fabricados Cuatro, S.A', 'A60622743'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '4', 'Tecnologías Fabricados Cuatro, S.A', 'B50629187'): Decimal('28800000.00'),
    ('BOE-B-2025-2696', '5', 'Construcciones Fabricados Cuatro, S.A', 'A47329180'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Consultoría Fabricados Cuatro, S.A', 'A79842654'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Ingeniería Fabricados Cuatro, S.A', 'B85432805'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Instalaciones Fabricados Tres, S.A', 'B46066361'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Montajes Fabricados Cuatro, S.A', 'B61768511'): Decimal('9600000.00'),
    ('BOE-B-2025-2696', '5', 'Suministros Fabricados Cuatro, S.A', 'A79380465'): Decimal('9600000.00'),
    ('BOE-B-2025-8960', None, 'Suministros Fabricados Uno, S.A', 'B29955853'): Decimal('4526.60'),
    ('BOE-B-2025-8961', None, 'Servicios Fabricados Uno, S.A', 'U10775377'): Decimal('937827.44'),
    ('BOE-B-2025-8962', None, 'Construcciones Fabricados Uno, S.A', 'B81480352'): Decimal('537040.00'),
    ('BOE-B-2025-8963', None, 'Tecnologías Fabricados Uno, S.A', 'A11749538'): Decimal('30000.00'),
    ('BOE-B-2025-8964', None, 'Consultoría Fabricados Uno, S.A', 'A08435356'): Decimal('97914.21'),
    ('BOE-B-2025-8965', None, 'Ingeniería Fabricados Uno, S.A', 'A08635500'): Decimal('54950.00'),
    ('BOE-B-2025-8968', None, 'Montajes Fabricados Uno, S.A', 'B64510373'): Decimal('1070281.88'),
    ('BOE-B-2025-8969', None, 'Logística Fabricados Uno, S.A', 'B60768512'): Decimal('15520.00'),
    ('BOE-B-2025-8970', None, 'Mantenimientos Fabricados Uno, S.A', 'B44907095'): Decimal('8515.70'),
    ('BOE-B-2025-8971', None, 'Instalaciones Fabricados Uno, S.A', 'B65794737'): Decimal('8500.00'),
    ('BOE-B-2025-8972', None, 'Suministros Fabricados Dos, S.A', 'B80067408'): Decimal('96000.00'),
    ('BOE-B-2025-8974', None, 'Servicios Fabricados Dos, S.A', 'B08095390'): Decimal('62779.37'),
    ('BOE-B-2025-8975', None, 'Construcciones Fabricados Dos, S.A', 'V48083521'): Decimal('83637.45'),
    ('BOE-B-2025-8976', None, 'Tecnologías Fabricados Dos, S.A', 'B41117078'): Decimal('16955.00'),
    ('BOE-B-2025-8978', None, 'Consultoría Fabricados Dos, S.A', 'B79121612'): Decimal('23340.00'),
    ('BOE-B-2025-8981', None, 'Ingeniería Fabricados Dos, S.A', 'U75839142'): Decimal('269793.95'),
    ('BOE-B-2025-8982', None, 'Montajes Fabricados Dos, S.A', 'B33302696'): Decimal('1008425.00'),
    ('BOE-B-2025-8983', '001', 'Logística Fabricados Dos, S.A', 'B80481591'): Decimal('673015.00'),
    ('BOE-B-2025-8986', '1', 'Mantenimientos Fabricados Dos, S.A', '****6603*'): Decimal('222401.01'),
    ('BOE-B-2025-8986', '2', 'Mantenimientos Fabricados Dos, S.A', '****6603*'): Decimal('201343.23'),
    ('BOE-B-2025-8987', None, 'Instalaciones Fabricados Dos, S.A', 'B87140331'): Decimal('73052.60'),
    ('BOE-B-2025-8988', None, 'Suministros Fabricados Tres, S.A', 'B70598255'): Decimal('116620.00'),
    ('BOE-B-2025-8989', None, 'Mantenimientos Fabricados Dos, S.A', '****6603*'): Decimal('171510.00'),
    ('BOE-B-2025-8990', None, 'Servicios Fabricados Tres, S.A', 'A28472819'): Decimal('70000.00'),
    ('BOE-B-2025-8992', None, 'Construcciones Fabricados Tres, S.A', 'A28002335'): Decimal('364251.21'),
    ('BOE-B-2025-8993', None, 'Tecnologías Fabricados Tres, S.A', 'A48252613'): Decimal('322000.00'),
    ('BOE-B-2025-8994', None, 'Consultoría Fabricados Tres, S.A', '****1945*'): Decimal('1288142.90'),
    ('BOE-B-2025-8995', None, 'Ingeniería Fabricados Tres, S.A', 'A29626009'): Decimal('116188.60'),
    ('BOE-B-2025-8999', None, 'Montajes Fabricados Tres, S.A', 'B02920395'): Decimal('219345.00'),
    ('BOE-B-2025-9001', None, 'Logística Fabricados Tres, S.A', 'B91251082'): Decimal('627792.00'),
}

#: 385 apart: one contract without lots and two awardees, both in lot `"1"`.
SHARED_LOT_KEYS: dict[Key, Decimal] = {
    ('BOE-B-2025-385', '1', 'Servicios Fabricados Cinco, S.A', 'A81608077'): Decimal('2017174.00'),
    ('BOE-B-2025-385', '1', 'Suministros Fabricados Cinco, S.A', 'B78891421'): Decimal('2017174.00'),
}

#: The pinned keys of every fixture.
PINNED_KEYS = {**UNCHANGED_KEYS, **SHARED_LOT_KEYS}


def _in_file_order(keys: dict, documents: list[str]) -> list[tuple]:
    """The keys of `keys`, notices in the order of `documents`; one that is not there goes last, so the comparison shows it."""
    sort_order = {d: i for i, d in enumerate(documents)}
    return sorted(keys, key=lambda k: sort_order.get(k[0], len(sort_order)))


class TestEachAwardeeCarriesTheAmountOfItsContract:
    """In a framework agreement a lot holds several contracts with one value each.

    Awardee group (`12.L.C.f`) and value group (`13.L.C.f`) match by the segments between root and field, not by
    root, order or the text `Contrato NN`."""

    def test_2696_gives_35_contracts_and_lot_1_seven_at_its_ceiling(self):
        # 2696: five lots, 35 contracts; lot 1 prints the same ceiling on each.
        output = parse(_notice("BOE-B-2025-2696"), "BOE-B-2025-2696")
        assert isinstance(output, list), output
        assert len(output) == 35
        lot_1 = [c.award_amount for c in output if c.lot == "1"]
        assert lot_1 == [Decimal("91200000.00")] * 7
        assert Counter(c.lot for c in output) == {"1": 7, "2": 6, "3": 8, "4": 8, "5": 6}

    def test_1075_each_contract_of_lot_1_carries_its_own(self):
        # 1075, lot 1: two awardees with their own values. Checked by NIF because the names are fabricated.
        output = parse(_notice("BOE-B-2025-1075"), "BOE-B-2025-1075")
        assert isinstance(output, list), output
        assert {(c.lot, c.awardee_nif): c.award_amount for c in output} == {
            ("1", "B20912408"): Decimal("26174725.00"),
            ("1", "A80473424"): Decimal("26255000.00"),
            ("2", None): Decimal("12222000.00"),
        }

    def test_the_text_order_does_not_decide(self):
        # The two value entries in reverse order, numbers intact: each awardee keeps its own.
        text = _notice("BOE-B-2025-1075")
        blocks = list(re.finditer(
            r"<dt>13\.1\.\d\) Contrato[^<]*</dt>\s*<dd>\s*<dl>.*?</dl>\s*</dd>",
            text, re.DOTALL,
        ))
        assert len(blocks) == 2
        first, second = blocks
        inverted = (
            text[: first.start()] + second.group(0)
            + text[first.end() : second.start()] + first.group(0)
            + text[second.end() :]
        )
        assert inverted != text
        output = parse(inverted, "BOE-B-2025-1075")
        assert {c.awardee_nif: c.award_amount for c in output if c.lot == "1"} == {
            "B20912408": Decimal("26174725.00"),
            "A80473424": Decimal("26255000.00"),
        }

    def test_a_contract_without_value_among_valued_ones_is_quarantined(self):
        # Lot 1 has values per contract and the second one lacks its "seleccionada": it takes neither another's nor the lot's.
        text = _notice("BOE-B-2025-1075")
        old_value = "13.1.2.1) Valor de la oferta seleccionada"
        assert text.count(old_value) == 1
        output = parse(text.replace(old_value, "13.1.2.1) Valor de la oferta"), "BOE-B-2025-1075")
        assert isinstance(output, QuarantinedContract), output
        assert output.invariant == "no_amount"
        assert output.partial["amounts_without_awardee"] == 0

    def test_with_per_contract_values_the_lot_value_does_not_fill_a_gap(self):
        # The same with a lot level value (`13.1.9)`, a field index) added.
        text = _notice("BOE-B-2025-1075")
        old_value = "13.1.2.1) Valor de la oferta seleccionada"
        text = text.replace(old_value, "13.1.2.1) Valor de la oferta")
        anchor = "<dt>13.1.1) Contrato"
        assert text.count(anchor) == 1
        text = text.replace(
            anchor,
            "<dt>13.1.9) Valor de la oferta seleccionada: </dt><dd>1,00 euros.</dd>" + anchor,
        )
        output = parse(text, "BOE-B-2025-1075")
        assert isinstance(output, QuarantinedContract), output
        assert output.invariant == "no_amount"

    def test_a_value_whose_contract_has_no_awardee_goes_to_partial(self):
        # The second value renumbered to a contract that does not exist: by order, it would have gone to contract 2.
        text = _notice("BOE-B-2025-1075")
        renumbered = re.sub(r"<dt>13\.1\.2\.", "<dt>13.1.3.", text)
        assert renumbered.count("<dt>13.1.3.") == 3
        output = parse(renumbered, "BOE-B-2025-1075")
        assert isinstance(output, QuarantinedContract), output
        assert output.invariant == "no_amount"
        # A count, never the value: `partial` carries no bidding figure.
        assert output.partial["amounts_without_awardee"] == 1
        assert all(isinstance(v, int) for v in output.partial.values())

    def test_a_lot_with_only_a_lot_value_gives_it_to_each_awardee(self):
        # 1075 lot 1 with a single value for the lot: both contracts carry it.
        text = _notice("BOE-B-2025-1075")
        lot_1 = re.search(
            r"(<dt>13\.1\) Lote 1: </dt>\s*<dd>\s*<dl>).*?(</dl>\s*</dd>\s*<dt>13\.2\))",
            text, re.DOTALL,
        )
        assert lot_1 is not None
        of_lot = (
            text[: lot_1.end(1)]
            + "<dt>13.1.1) Valor de la oferta seleccionada: </dt><dd>30.000.000,00 euros.</dd>"
            + text[lot_1.start(2) :]
        )
        output = parse(of_lot, "BOE-B-2025-1075")
        assert isinstance(output, list), output
        assert {(c.lot, c.awardee_nif): c.award_amount for c in output} == {
            ("1", "B20912408"): Decimal("30000000.00"),
            ("1", "A80473424"): Decimal("30000000.00"),
            ("2", None): Decimal("12222000.00"),
        }

    def test_each_contracts_key_does_not_change(self):
        # Same keys in the same order for every fixture.
        now = []
        for identifier, text in _all_notices():
            try:
                output = parse(text, identifier)
            except NotAFormalization:
                continue
            assert isinstance(output, list), (identifier, output)
            now += [
                (c.document_id, c.lot, c.awardee_raw, c.awardee_nif)
                for c in output
            ]
        documents = list(dict.fromkeys(k[0] for k in now))
        assert now == _in_file_order(PINNED_KEYS, documents)

    def test_the_amount_only_changes_in_lot_1_of_1075(self):
        now = {}
        for identifier, text in _all_notices():
            try:
                output = parse(text, identifier)
            except NotAFormalization:
                continue
            for c in output:
                key = (c.document_id, c.lot, c.awardee_raw, c.awardee_nif)
                now[key] = c.award_amount
        changed = {k: (PINNED_KEYS[k], v) for k, v in now.items() if PINNED_KEYS[k] != v}
        assert {(k[0], k[1], k[3]): pair for k, pair in changed.items()} == {
            ("BOE-B-2025-1075", "1", "B20912408"): (
                Decimal("26255000.00"), Decimal("26174725.00"),
            ),
        }


#: 385: one contract (`esDONES/2024/0001`) without lots, two awardees under `12.N` and the same value twice.
SHARED_CONTRACT = "BOE-B-2025-385"


def _with_another_contract_in_the_second_entry(text: str) -> str:
    """385 with the second entry naming another contract in both blocks and the amounts untouched, so that grouping
    by amount would merge them."""
    old_value = "Contrato esDONES/2024/0001: "
    for root in ("12", "13"):
        header = f"<dt>{root}.2) {old_value}</dt>"
        assert text.count(header) == 1, header
        text = text.replace(header, f"<dt>{root}.2) Contrato esDONES/2024/0002: </dt>")
    return text


class TestAwardeesOfOneContractWithoutLotsShareALot:
    """Without lots, entries headed `Contrato <id>` with the same `<id>` are one contract and take the lowest `N` as lot.

    An empty `<id>` groups nothing, and the amount is still matched per entry. 385 is the only measured notice where
    two entries name the same contract, and it was counted twice."""

    def test_385_gives_two_contracts_in_lot_1_each_with_its_amount(self):
        output = parse(_notice(SHARED_CONTRACT), SHARED_CONTRACT)
        assert isinstance(output, list), output
        assert sorted((c.awardee_nif, c.lot, c.award_amount) for c in output) == [
            ("A81608077", "1", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("2017174.00")),
        ]

    def test_with_different_contracts_each_one_keeps_its_lot(self):
        # Another contract in the second entry: two awards, lots `1` and `2`.
        output = parse(
            _with_another_contract_in_the_second_entry(_notice(SHARED_CONTRACT)),
            SHARED_CONTRACT,
        )
        assert isinstance(output, list), output
        assert sorted((c.awardee_nif, c.lot, c.award_amount) for c in output) == [
            ("A81608077", "2", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("2017174.00")),
        ]

    def test_a_contract_without_identifier_does_not_group(self):
        # Both headers blank: nobody knows it is the same contract.
        text = _notice(SHARED_CONTRACT)
        old_value = "Contrato esDONES/2024/0001: "
        # Two headers in each block; the awardee one decides.
        assert text.count(old_value) == 8
        output = parse(text.replace(old_value, "Contrato : "), SHARED_CONTRACT)
        assert isinstance(output, list), output
        assert sorted((c.awardee_nif, c.lot, c.award_amount) for c in output) == [
            ("A81608077", "2", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("2017174.00")),
        ]

    def test_with_deeper_keys_each_one_keeps_its_value(self):
        # Fields one level deeper (`12.N.1.f`) with the first value at 1,00: each entry takes the value of its own `N`,
        # not that of the grouped lot.
        text = _notice(SHARED_CONTRACT)
        deep, changes = re.subn(r"<dt>12\.(\d)\.(\d+)\)", r"<dt>12.\1.1.\2)", text)
        assert changes == 13   # 7 fields of the first entry and 6 of the second
        value = "<dt>13.1.1) Valor de la oferta seleccionada: </dt>\n              <dd>2.017.174,00 euros.</dd>"
        assert deep.count(value) == 1
        deep = deep.replace(value, value.replace("2.017.174,00", "1,00"))
        output = parse(deep, SHARED_CONTRACT)
        assert isinstance(output, list), output
        assert sorted((c.awardee_nif, c.lot, c.award_amount) for c in output) == [
            ("A81608077", "1", Decimal("2017174.00")),
            ("B78891421", "1", Decimal("1.00")),
        ]

    def test_with_mixed_headers_nothing_is_grouped(self):
        # A third entry under `12.3) Lote 3`: with a `Lote` header there is no telling what `N` is, so nothing groups.
        text = _notice(SHARED_CONTRACT)
        for root, indentation in (("12", "          "), ("13", "          ")):
            second = re.search(
                rf"<dt>{root}\.2\) Contrato[^<]*</dt>\s*<dd>\s*<dl>.*?</dl>\s*</dd>",
                text, re.DOTALL,
            )
            assert second is not None, root
            third = re.sub(rf"<dt>{root}\.2", f"<dt>{root}.3", second.group(0))
            third = re.sub(r"Contrato esDONES/2024/0001: ", "Lote 3: ", third, count=1)
            text = text[: second.end()] + "\n" + indentation + third + text[second.end() :]
        # Another NIF, so the copy is another awardee.
        text = text.replace("<dd>A81608077.</dd>", "<dd>B00000000.</dd>", 1)
        output = parse(text, SHARED_CONTRACT)
        assert isinstance(output, list), output
        assert sorted((c.lot, c.awardee_nif) for c in output) == [
            ("1", "B78891421"), ("2", "B00000000"), ("3", "A81608077"),
        ]

    def test_the_lot_is_the_lowest_n_and_not_the_text_order(self):
        # Both entries in reverse order: the lot is still the `1` of entry `12.1`.
        text = _notice(SHARED_CONTRACT)
        entries = list(re.finditer(
            r"<dt>12\.\d\) Contrato[^<]*</dt>\s*<dd>\s*<dl>.*?</dl>\s*</dd>",
            text, re.DOTALL,
        ))
        assert len(entries) == 2
        first, second = entries
        inverted = (
            text[: first.start()] + second.group(0)
            + text[first.end() : second.start()] + first.group(0)
            + text[second.end() :]
        )
        assert inverted != text
        output = parse(inverted, SHARED_CONTRACT)
        assert isinstance(output, list), output
        assert {c.lot for c in output} == {"1"}

    def test_with_lot_headers_the_key_rules_and_not_the_text(self):
        # With `Lote` headers the lot is the middle segment of the key, never the header text.
        text = _notice("BOE-B-2025-1075")
        header = "<dt>12.2) Lote 2: </dt>"
        assert text.count(header) == 1
        output = parse(text.replace(header, "<dt>12.2) Lote 1: </dt>"), "BOE-B-2025-1075")
        assert isinstance(output, list), output
        assert {(c.lot, c.awardee_nif): c.award_amount for c in output} == {
            ("1", "B20912408"): Decimal("26174725.00"),
            ("1", "A80473424"): Decimal("26255000.00"),
            ("2", None): Decimal("12222000.00"),
        }


def _template_b(text: str) -> str:
    """The notice with the awardee block at root 5 and the values at 6, like template B."""
    for root, new, label in (
        ("12", "5", "Adjudicatarios"), ("13", "6", "Valor de las ofertas"),
    ):
        assert re.search(rf"<dt>{root}\. {label}", text), label
        assert len(re.findall(rf"<dt>{root}\. ", text)) == 1, root
        text = text.replace(f"<dt>{root}.", f"<dt>{new}.")
    return text


class TestContractMatchingEdges:
    """Cases of contract matching that no fixture holds."""

    def test_a_lot_level_awardee_among_per_contract_values_is_quarantined(self):
        # 1075 lot 1 with the awardee hung from the lot and values only per contract: taking either would invent one.
        text = _notice("BOE-B-2025-1075")
        lot_1 = re.search(
            r"(<dt>12\.1\) Lote 1: </dt>\s*<dd>\s*<dl>).*?(</dl>\s*</dd>\s*<dt>12\.2\))",
            text, re.DOTALL,
        )
        assert lot_1 is not None
        of_lot = (
            text[: lot_1.end(1)]
            + "<dt>12.1.1) Nombre: </dt><dd>Logística Fabricados Cuatro, S.A.</dd>"
            + "<dt>12.1.2) Número de identificación fiscal: </dt><dd>B20912408.</dd>"
            + text[lot_1.start(2) :]
        )
        assert "<dt>13.1.1.1) Valor de la oferta seleccionada" in of_lot
        output = parse(of_lot, "BOE-B-2025-1075")
        assert isinstance(output, QuarantinedContract), output
        assert output.invariant == "no_amount"
        # The awardee group is the lot's (`12.1`), so no value matches.
        assert "contract '12.1'" in output.detail

    @pytest.mark.parametrize("identifier", ["BOE-B-2025-1075", SHARED_CONTRACT])
    def test_template_b_gives_the_same_contracts(self, identifier):
        # Roots 5 and 6: `_segments` drops the root, so groups still match.
        original = parse(_notice(identifier), identifier)
        assert isinstance(original, list), original
        output = parse(_template_b(_notice(identifier)), identifier)
        assert output == original


#: The one line of `<materias_cpv>` in BOE-B-2025-8960.
CPV_8960 = "90000000 Servicios de alcantarillado, basura, limpieza y medio ambiente"


def _with_cpv(text: str, cpv: str) -> str:
    """The notice with another `<materias_cpv>`; `""` leaves the element empty."""
    element = re.search(r"<materias_cpv>[^<]*</materias_cpv>", text)
    assert element is not None and text.count("<materias_cpv>") == 1
    return text[: element.start()] + cpv + text[element.end() :]


class TestTheCpvComesFromMateriasCpv:
    """The CPV is `<analisis>/<materias_cpv>`, one `NNNNNNNN label` line per code.

    The text is kept as published with the code of each line; a partial list never passes for the whole one."""

    def test_one_line_gives_one_code_and_the_text_as_is(self):
        (contract,) = parse(_notice("BOE-B-2025-8960"), "BOE-B-2025-8960")
        assert contract.cpv_codes == ("90000000",)
        assert contract.cpv_raw == CPV_8960

    def test_several_lines_give_their_codes_in_order_and_on_every_row(self):
        # 385: two lines and two awardees; the CPV belongs to the notice and repeats on both rows.
        output = parse(_notice(SHARED_CONTRACT), SHARED_CONTRACT)
        assert [c.cpv_codes for c in output] == [("48000000", "72000000")] * 2
        assert {c.cpv_raw for c in output} == {
            "48000000 Paquetes de software y sistemas de información\n"
            "72000000 Servicios TI: consultoría, desarrollo de software, "
            "Internet y apoyo"
        }

    def test_a_repeated_code_is_kept(self):
        text = _with_cpv(
            _notice("BOE-B-2025-8960"),
            f"<materias_cpv>{CPV_8960}\n45000000 Obras\n{CPV_8960}</materias_cpv>",
        )
        (contract,) = parse(text, "BOE-B-2025-8960")
        assert contract.cpv_codes == ("90000000", "45000000", "90000000")

    def test_without_the_element_both_are_none_and_no_quarantine(self):
        output = parse(_with_cpv(_notice("BOE-B-2025-8960"), ""), "BOE-B-2025-8960")
        assert isinstance(output, list), output
        assert [(c.cpv_codes, c.cpv_raw) for c in output] == [(None, None)]

    @pytest.mark.parametrize(
        "empty",
        ["<materias_cpv/>", "<materias_cpv></materias_cpv>", "<materias_cpv>  \n  </materias_cpv>"],
    )
    def test_an_empty_element_is_none_and_never_the_empty_string(self, empty):
        # A CHECK rejects `''` and the empty list; whitespace alone is empty too.
        output = parse(_with_cpv(_notice("BOE-B-2025-8960"), empty), "BOE-B-2025-8960")
        assert isinstance(output, list), output
        assert [(c.cpv_codes, c.cpv_raw) for c in output] == [(None, None)]

    @pytest.mark.parametrize(
        "line",
        [
            "Construction works",
            "4500000 Siete cifras",
            "45000000",
            " 45000000 Con blanco",
            # Arabic-Indic digits: `\d` accepts them and `[0-9]` does not.
            "\u0664\u0665\u0660\u0660\u0660\u0660\u0660\u0660 Otras cifras",
        ],
    )
    def test_an_unreadable_line_leaves_the_codes_none_and_keeps_text(self, line):
        cpv = f"{CPV_8960}\n{line}"
        text = _with_cpv(_notice("BOE-B-2025-8960"), f"<materias_cpv>{cpv}</materias_cpv>")
        (contract,) = parse(text, "BOE-B-2025-8960")
        assert contract.cpv_codes is None
        assert contract.cpv_raw == cpv

    def test_a_blank_line_is_not_an_unreadable_line(self):
        cpv = f"{CPV_8960}\n\n45000000 Construction works\n"
        text = _with_cpv(_notice("BOE-B-2025-8960"), f"<materias_cpv>{cpv}</materias_cpv>")
        (contract,) = parse(text, "BOE-B-2025-8960")
        assert contract.cpv_codes == ("90000000", "45000000")
        assert contract.cpv_raw == cpv

    def test_a_child_inside_the_element_does_not_cut_the_list(self):
        # No `<materias_cpv>` has children, but with one `.text` would cut the list there.
        text = _with_cpv(
            _notice("BOE-B-2025-8960"),
            "<materias_cpv>90000000 A<b>x</b>\n45000000 B</materias_cpv>",
        )
        (contract,) = parse(text, "BOE-B-2025-8960")
        assert contract.cpv_codes == ("90000000", "45000000")
        assert contract.cpv_raw == "90000000 Ax\n45000000 B"

    def test_it_is_read_from_the_analysis_block_and_nowhere_else(self):
        text = (
            _notice("BOE-B-2025-8960")
            .replace("<analisis>", "<otro>")
            .replace("</analisis>", "</otro>")
        )
        (contract,) = parse(text, "BOE-B-2025-8960")
        assert (contract.cpv_codes, contract.cpv_raw) == (None, None)

    def test_the_whole_fixture(self):
        # 70 rows: 67 with one code and the 3 of 385 and 8983 with two.
        by_number = Counter()
        for identifier, text in _all_notices():
            try:
                output = parse(text, identifier)
            except NotAFormalization:
                continue
            for c in output:
                assert c.cpv_codes is not None, identifier
                by_number[len(c.cpv_codes)] += 1
        assert by_number == {1: 67, 2: 3}


#: The SME phrase as the BOE publishes it.
PUBLISHED_SME_PHRASE = "<dd>El adjudicatario es una PYME.</dd>"


class TestIsSmeComesFromTheAwardeePhrase:
    """`is_sme` is an unlabelled pair inside the awardee's group: `True` if that group prints it, else `None`.

    Never `False`: the source prints no "no"."""

    def test_in_a_notice_by_lots_only_its_awardee_carries_it(self):
        # 1075: the phrase is only in the group of the first contract of lot 1.
        output = parse(_notice("BOE-B-2025-1075"), "BOE-B-2025-1075")
        assert {(c.lot, c.awardee_nif): c.is_sme for c in output} == {
            ("1", "B20912408"): True,
            ("1", "A80473424"): None,
            ("2", None): None,
        }

    def test_in_a_contract_without_lots_only_its_awardee_carries_it(self):
        # 385: two awardees sharing a lot; the phrase is in group `12.1`.
        output = parse(_notice(SHARED_CONTRACT), SHARED_CONTRACT)
        assert {c.awardee_nif: c.is_sme for c in output} == {
            "B78891421": True,
            "A81608077": None,
        }

    @pytest.mark.parametrize(
        "identifier", ["BOE-B-2025-8963", "BOE-B-2025-8987", "BOE-B-2025-8988"]
    )
    def test_template_b_has_it_too(self, identifier):
        text = _notice(identifier)
        assert "<dt>5.13) </dt>" in text and text.count(PUBLISHED_SME_PHRASE) == 1
        (contract,) = parse(text, identifier)
        assert contract.is_sme is True

    def test_without_the_phrase_it_is_none_and_never_false(self):
        text = _notice("BOE-B-2025-8961")
        assert "PYME" not in text.replace("PYMEs", "")
        (contract,) = parse(text, "BOE-B-2025-8961")
        assert contract.is_sme is None

    def test_another_unlabelled_pair_is_not_the_phrase(self):
        # A negation is not published, and would not be this phrase: `None`.
        text = _notice("BOE-B-2025-8960")
        assert text.count(PUBLISHED_SME_PHRASE) == 1
        (contract,) = parse(
            text.replace(PUBLISHED_SME_PHRASE, "<dd>El adjudicatario no es una PYME.</dd>"),
            "BOE-B-2025-8960",
        )
        assert contract.is_sme is None

    def test_the_phrase_before_the_name_counts_too(self):
        # The phrase marks the group wherever it sits in it.
        text = _notice("BOE-B-2025-8960")
        pair = re.search(r"<dt>12\.13\) </dt>\s*" + re.escape(PUBLISHED_SME_PHRASE), text)
        assert pair is not None and text.count("<dt>12.1) Nombre: </dt>") == 1
        without_phrase = text[: pair.start()] + text[pair.end() :]
        before = without_phrase.replace(
            "<dt>12.1) Nombre: </dt>", pair.group(0) + "<dt>12.1) Nombre: </dt>"
        )
        assert before.index(PUBLISHED_SME_PHRASE) < before.index("<dt>12.1) Nombre: </dt>")
        (contract,) = parse(before, "BOE-B-2025-8960")
        assert contract.is_sme is True

    def test_the_phrase_in_a_labelled_pair_is_not_the_marker(self):
        # The mark is an unlabelled pair; with a label it is the value of another field.
        text = _notice("BOE-B-2025-8960")
        assert text.count("<dt>12.13) </dt>") == 1
        (contract,) = parse(
            text.replace("<dt>12.13) </dt>", "<dt>12.13) Observaciones: </dt>"),
            "BOE-B-2025-8960",
        )
        assert contract.is_sme is None

    def test_the_phrase_outside_the_awardee_block_does_not_count(self):
        # The phrase in the buyer block does not belong to the awardee.
        text = _notice("BOE-B-2025-8960")
        pair = re.search(r"<dt>12\.13\) </dt>\s*" + re.escape(PUBLISHED_SME_PHRASE), text)
        assert pair is not None
        without_phrase = text[: pair.start()] + text[pair.end() :]
        moved = without_phrase.replace(
            "<dt>1. Poder adjudicador: </dt>\n      <dd>\n        <dl>",
            "<dt>1. Poder adjudicador: </dt>\n      <dd>\n        <dl>"
            f"<dt>1.13) </dt>{PUBLISHED_SME_PHRASE}",
        )
        assert moved.count(PUBLISHED_SME_PHRASE) == 1
        (contract,) = parse(moved, "BOE-B-2025-8960")
        assert contract.is_sme is None

    def test_the_whole_fixture(self):
        # One marked row per phrase, counted outside the parser.
        flagged = Counter()
        for identifier, text in _all_notices():
            try:
                output = parse(text, identifier)
            except NotAFormalization:
                continue
            phrases = text.count(PUBLISHED_SME_PHRASE)
            assert sum(c.is_sme is True for c in output) == phrases, identifier
            for c in output:
                flagged[c.is_sme] += 1
        assert flagged == {True: 20, None: 50}


class TestCpvAndIsSmeGoIntoRowHash:
    """The same bytes with another CPV or SME mark are another contract."""

    def _pair(self, old_value: str, new_value: str) -> tuple[Contract, Contract]:
        text = _notice("BOE-B-2025-8960")
        assert text.count(old_value) == 1, old_value
        first = parse(text, "BOE-B-2025-8960")
        second = parse(text.replace(old_value, new_value), "BOE-B-2025-8960")
        assert isinstance(first, list) and isinstance(second, list)
        (before,) = first
        (after,) = second
        return before, after

    def test_changing_only_is_sme_moves_the_hash(self):
        before, after = self._pair(PUBLISHED_SME_PHRASE, "<dd>Something else.</dd>")
        assert (before.is_sme, after.is_sme) == (True, None)
        blanked = dict(is_sme=None, row_hash="")
        assert before._replace(**blanked) == after._replace(**blanked)
        assert before.row_hash != after.row_hash

    def test_changing_only_the_cpv_text_moves_the_hash(self):
        # The code stays; only the label changes.
        before, after = self._pair(CPV_8960, "90000000 Another label")
        assert before.cpv_codes == after.cpv_codes == ("90000000",)
        blanked = dict(cpv_raw=None, row_hash="")
        assert before._replace(**blanked) == after._replace(**blanked)
        assert before.row_hash != after.row_hash


class TestNamesComeOutWithoutXmlEscapes:
    """`*_raw` is what was published, not its XML transport: `A &amp; B` is read as `A & B`, once."""

    AWARDEE = "<dd>Suministros Fabricados Uno, S.A.</dd>"
    BUYER = (
        "<dd>Dirección Adjunta de Medios Personales y Materiales de la "
        "Abogacía General del Estado.</dd>"
    )
    DEPARTMENT = "Ministerio de la Presidencia, Justicia y Relaciones con las Cortes"

    def _with_text(self, old_value: str, new_value: str) -> list[Contract]:
        text = _notice("BOE-B-2025-8960")
        assert text.count(old_value) == 1, old_value
        output = parse(text.replace(old_value, new_value), "BOE-B-2025-8960")
        assert isinstance(output, list), output
        return output

    @pytest.mark.parametrize(
        ("published", "expected"),
        [
            ("A &amp; B, S.L.", "A & B, S.L"),
            ("A &#38; B, S.L.", "A & B, S.L"),
            ("A &#x26; B, S.L.", "A & B, S.L"),
            # Once: `&amp;amp;` is the text `&amp;`.
            ("A &amp;amp; B, S.L.", "A &amp; B, S.L"),
            ("&lt;A&gt; &quot;B&quot; &apos;C&apos;, S.L.", "<A> \"B\" 'C', S.L"),
        ],
    )
    def test_the_awardee_is_stored_as_published(self, published, expected):
        output = self._with_text(self.AWARDEE, f"<dd>{published}</dd>")
        assert [c.awardee_raw for c in output] == [expected]

    @pytest.mark.parametrize(
        ("published", "expected"),
        [
            ("Medios &amp; Materiales", "Medios & Materiales"),
            ("Medios &#38; Materiales", "Medios & Materiales"),
            ("Medios &amp;amp; Materiales", "Medios &amp; Materiales"),
        ],
    )
    def test_the_buyer_and_the_department_too(self, published, expected):
        text = _notice("BOE-B-2025-8960")
        assert text.count(self.BUYER) == 1
        assert text.count(self.DEPARTMENT) == 1
        text = text.replace(self.BUYER, f"<dd>{published}.</dd>")
        text = text.replace(self.DEPARTMENT, published)
        output = parse(text, "BOE-B-2025-8960")
        assert isinstance(output, list), output
        assert [(c.buyer_raw, c.department_raw) for c in output] == [(expected, expected)]

    def test_a_name_without_entities_does_not_change(self):
        # The fixture holds no `&`, so none of its fields may move.
        output = self._with_text(self.AWARDEE, self.AWARDEE)
        assert [c.awardee_raw for c in output] == ["Suministros Fabricados Uno, S.A"]
        assert "&" not in output[0].buyer_raw

    def test_two_encodings_of_the_same_name_give_the_same_row(self):
        # `&amp;` and `&#38;` are the same published `&`: same row, same hash.
        (with_amp,) = self._with_text(self.AWARDEE, "<dd>A &amp; B, S.L.</dd>")
        (with_num,) = self._with_text(self.AWARDEE, "<dd>A &#38; B, S.L.</dd>")
        assert with_amp == with_num


class TestAnAmountThatIsNotAWholeFigure:
    """The BOE value is a figure with thousands dots, two decimals and `euros`."""

    IDENTIFIER = "BOE-B-2025-8960"

    def _with_text(self, value: str):
        text = _notice(self.IDENTIFIER)
        (published,) = re.findall(r"seleccionada: </dt>\s*<dd>([^<]*)</dd>", text)
        return parse(text.replace(f"<dd>{published}</dd>", f"<dd>{value}</dd>"),
                     self.IDENTIFIER)

    @pytest.mark.parametrize("value", [
        "4 526,60 euros.",
        "4\u00a0526,60 euros.",
        "-4.526,60 euros.",
        "Entre 1,00 y 4.526,60 euros.",
        "4.526,60 euros. IVA no incluido",
        "4.526,60 euros por unidad",
        "4.526,60 dólares",
        "",
    ])
    def test_goes_to_quarantine_and_not_to_another_figure(self, value):
        output = self._with_text(value)
        assert isinstance(output, QuarantinedContract), output
        assert output.invariant == "no_amount"

    @pytest.mark.parametrize("value", [
        "4.526,60 euros.", "4.526,60 euros", "\n  4.526,60  euros. \n", "4526,60 euros.",
    ])
    def test_the_boe_format_is_read(self, value):
        (contract,) = self._with_text(value)
        assert contract.award_amount == Decimal("4526.60")

    def test_the_detail_says_if_the_value_is_missing_or_unreadable(self):
        unreadable = self._with_text("4 526,60 euros.")
        assert isinstance(unreadable, QuarantinedContract)
        assert unreadable.detail == (
            "lot None has an unreadable 'seleccionada' value for contract '12'")
        text, occurrences = re.subn(r"<dt>[^<]*seleccionada: </dt>\s*<dd>[^<]*</dd>", "",
                                    _notice(self.IDENTIFIER))
        assert occurrences == 1
        missing = parse(text, self.IDENTIFIER)
        assert isinstance(missing, QuarantinedContract)
        assert missing.detail == (
            "lot None has no 'seleccionada' value for contract '12'")

    def test_an_unreadable_contract_value_does_not_inherit_the_lots(self):
        """The contract has its value, readable or not: giving it the lot's would invent an amount."""
        text = _notice("BOE-B-2025-1075")
        anchor = "<dt>13.1.1) Contrato"
        assert text.count(anchor) == 1
        text = text.replace(
            anchor, "<dt>13.1.9) Valor de la oferta seleccionada: </dt><dd>1,00 euros.</dd>" + anchor)
        broken, occurrences = re.subn(
            r"(<dt>13\.1\.[0-9]\.1\) Valor de la oferta seleccionada: </dt>\s*<dd>)", r"\1-", text)
        assert occurrences == 2
        output = parse(broken, "BOE-B-2025-1075")
        assert isinstance(output, QuarantinedContract), output
        assert output.invariant == "no_amount"
