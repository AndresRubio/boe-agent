"""What was committed from the BOE, checked over the bytes in git.

`capture_boe_days.py` substitutes persons before writing, and this checks the tree afterwards with the
same `boe_substitution` module. A capture can be made with one version of the script and committed
with another, so the check is on what was written.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest

from boe_agent.domain.mask import contains_mask
from tests.fixtures.boe_substitution import (
    AWARDEES_HEADING_PATTERN,
    NAME_PATTERN,
    COURTESY_TITLES,
    Substituter,
    _block_after,
    _entity,
)

FIXTURE = Path(__file__).parent / "boe"
#: The captured days and the regression notice, kept in its own folder so that the counts of the
#: captured days do not move. The guard has to reach it too.
NOTICES = sorted((FIXTURE / "notices").glob("*.xml")) + sorted(
    (FIXTURE / "regression").glob("*.xml")
)
SUMMARIES = sorted(FIXTURE.glob("summary-*.json"))

#: Stems of the generator surnames. A name without one belongs to somebody.
FABRICATED_MARKS = (
    "Fabricad", "Sintétic", "Supuest", "Figurad", "Ficticio",
    "Inventad", "Simulad", "Postiz", "Aparent", "Nominal",
)

#: A DNI or NIE identifies a natural person, a CIF starts with a letter. An unmasked value can be
#: told apart, so this checks that none arrived whole.
DNI = re.compile(r"^\s*\d{8}-?[A-Za-z]\s*\.?\s*$")
NIE = re.compile(r"^\s*[XYZxyz]\d{7}-?[A-Za-z]\s*\.?\s*$")

COURTESY_TITLE = re.compile(
    rf"\b(?:{COURTESY_TITLES})\s+([A-ZÁÉÍÓÚÑ][\w áéíóúñÁÉÍÓÚÑ'’-]{{2,60}})"
)


#: One awardee: from its `Nombre:` to the next one or the end.
AWARDEE_PATTERN = re.compile(r"<dt>[^<]*Nombre:(?:(?!<dt>[^<]*Nombre:).)*", re.DOTALL)
FABRICATED_ADDRESS = re.compile(
    r"(?:Calle Fabricada|Localidad Fabricada) \d+\.|000\d\d\.")


def _address_pairs(xml: str) -> list[tuple[str, str]]:
    return re.findall(
        r"<dt>[^<]*(Dirección|Localidad|Código postal):\s*</dt>\s*<dd>([^<]*)</dd>", xml)


def _pairs(xml: str) -> list[tuple[str, str]]:
    return re.findall(r"<dt>([^<]*)</dt>\s*<dd>([^<]*)</dd>", xml)


def _awardee_names(xml: str) -> list[str]:
    names = []
    for m in AWARDEES_HEADING_PATTERN.finditer(xml):
        block = xml[m.end() : _block_after(xml, m.end())]
        names += [n.group(2).strip() for n in NAME_PATTERN.finditer(block)]
    return names


def _is_fabricated(name: str) -> bool:
    return any(marker in name for marker in FABRICATED_MARKS)


class TestTheFixtureIsWhatItClaimsToBe:
    def test_there_are_notices_and_summaries(self):
        # Without this every other test here passes over zero files.
        # 47 of the captured day, 3 added as cases (2696, 1075, 385) and 1 of regression.
        assert len(NOTICES) == 51
        assert len(SUMMARIES) == 2

    @pytest.mark.parametrize("path", NOTICES, ids=lambda p: p.stem)
    def test_every_notice_is_still_a_document(self, path: Path):
        # The substitution rewrites inside the XML, and the parser has to see what the source sends.
        assert ET.fromstring(path.read_text(encoding="utf-8")).tag == "documento"

    @pytest.mark.parametrize("path", SUMMARIES, ids=lambda p: p.stem)
    def test_every_summary_is_still_json_with_its_summary(self, path: Path):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "sumario" in data["data"]


class TestNoNaturalPersonReachedGit:
    """No natural person reached git, checked over the tree."""

    def test_no_name_after_a_courtesy_title_belongs_to_a_real_person(self):
        real_names = []
        for path in NOTICES + SUMMARIES:
            for m in COURTESY_TITLE.finditer(path.read_text(encoding="utf-8")):
                if not _is_fabricated(m.group(1)):
                    real_names.append((path.name, m.group(0)[:40]))
        assert real_names == [], f"unfabricated names after a courtesy title: {real_names[:5]}"

    def test_no_awardee_belongs_to_a_real_person(self):
        real_names = [
            (path.name, n)
            for path in NOTICES
            for n in _awardee_names(path.read_text(encoding="utf-8"))
            if not _is_fabricated(n)
        ]
        assert real_names == [], f"unfabricated awardees: {real_names[:5]}"

    def test_there_are_awardees_to_check(self):
        # Positive control: a pattern that stopped matching would turn the test above green.
        total = sum(
            len(_awardee_names(r.read_text(encoding="utf-8")))
            for r in NOTICES
        )
        # 30 of the captured day, 35 of 2696, 3 of 1075, 2 of 385 and 1 of the regression notice.
        assert total == 71

    def test_no_full_nif_has_a_natural_person_shape(self):
        persons = []
        for path in NOTICES:
            for label, value in _pairs(path.read_text(encoding="utf-8")):
                if "fiscal" not in label.lower():
                    continue
                if DNI.match(value) or NIE.match(value):
                    persons.append((path.name, label.strip()))
        assert persons == [], f"NIF shaped like a natural person's: {persons[:5]}"

    def test_masked_nifs_are_kept_as_they_are(self):
        """What the source chose not to publish whole is left alone. The BOE masks NIFs the way BDNS
        does: 2 of the 54 distinct NIFs here."""
        masked = [
            value.strip()
            for path in NOTICES
            for _, value in _pairs(path.read_text(encoding="utf-8"))
            if contains_mask(value)
        ]
        assert len(masked) == 4, masked
        assert len(set(masked)) == 2, masked


    def test_the_address_next_to_a_masked_nif_is_fabricated(self):
        """The BOE masks a natural person's NIF and publishes their street, town and postcode next
        to it."""
        addresses = [
            (path.name, field_name, FABRICATED_ADDRESS.fullmatch(value) is not None)
            for path in NOTICES
            for awardee in AWARDEE_PATTERN.findall(path.read_text(encoding="utf-8"))
            if contains_mask(awardee)
            for field_name, value in _address_pairs(awardee)
        ]
        # The four masked awardees counted above, three fields each.
        assert len(addresses) == 12
        # A failure names the file and the field, never the value.
        assert [(name, field_name) for name, field_name, fabricated in addresses if not fabricated] == []


def _awardee(nif: str, street: str) -> str:
    return (f"<dt>12.1) Nombre: </dt><dd>X.</dd><dt>Número de identificación fiscal: </dt>"
            f"<dd>{nif}.</dd><dt>12.3) Dirección: </dt><dd>{street}.</dd>"
            f"<dt>12.4) Localidad: </dt><dd>Sitio.</dd>"
            f"<dt>12.6) Código postal: </dt><dd>28001.</dd><dt>12.7) País: </dt><dd>España.</dd>")


def _block(*awardees: str) -> str:
    return f"<dl><dt>12. Adjudicatarios: </dt><dd><dl>{''.join(awardees)}</dl></dd></dl>"


class TestAPersonsAddressIsFabricated:
    def test_only_the_one_next_to_a_masked_nif(self):
        company = _awardee("A08435356", "Calle de la Empresa, 3")
        person = _awardee("****6603*", "Calle Real, 1, 2º B")
        output = Substituter().in_addresses(_block(company, person))
        assert "Calle de la Empresa, 3." in output
        assert "Calle Real" not in output
        assert output.count("Sitio.") == 1 and output.count("28001.") == 1
        # Neither the NIF nor the country is touched.
        assert "****6603*." in output and output.count("España.") == 2

    def test_the_same_address_gives_the_same_and_another_gives_another(self):
        s = Substituter()
        one, same, other = (
            s.in_addresses(_block(_awardee("****6603*", street)))
            for street in ("Calle Real, 1", "Calle Real, 1", "Calle Nueva, 2"))
        assert one == same != other

    def test_a_whole_notice_goes_through_it(self):
        output = Substituter().in_notice(_block(_awardee("****6603*", "Calle Real, 1")))
        assert "Calle Real" not in output


class TestSubstitutionDoesNotMergeIdentities:
    """Merging two originals into one substitute invents a fact: that one company won both."""

    def test_the_generator_does_not_repeat_over_more_than_the_capture(self):
        s = Substituter()
        entities = {s.entity("awardee", f"e-{i}") for i in range(200)}
        persons = {s.person("signature", f"p-{i}") for i in range(90)}
        assert len(entities) == 200
        assert len(persons) == 90

    def test_the_generator_raises_if_it_ever_repeated(self):
        """The mechanism, not only the range. The planted value has to be the one of the next index,
        which planting itself advances."""
        s = Substituter()
        s.entity("awardee", "one")
        # With the planted entry there are 2 entities, so the next index is 2.
        s.assigned[("entity", "planted-fingerprint")] = _entity(2)
        with pytest.raises(RuntimeError, match="two distinct identities"):
            s.entity("awardee", "the-clashing-one")

    def test_the_committed_data_keeps_the_real_repetitions(self):
        """A repeated name is a repeated original: an office signs several notices. What is checked
        is that the number of distinct names has not collapsed."""
        signatures: Counter[str] = Counter()
        for path in NOTICES:
            for m in re.finditer(
                r"<p[^>]*>[^<]*\.-\s*[^<]*?,\s*([^,<]+?)\.\s*</p>",
                path.read_text(encoding="utf-8"),
            ):
                signatures[m.group(1).strip()] += 1
        assert sum(signatures.values()) == 51
        # 31 signers in the captured days, plus 1 of the regression notice and 3 of the added cases.
        assert len(signatures) == 35
