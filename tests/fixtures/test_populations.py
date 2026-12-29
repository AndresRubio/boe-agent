"""The three BDNS population fixtures hold the population they claim.

`grants_2026-09-03.json` has no record without a NIF and no NIF starting with `U`, so a test of the
unattributed share or of the UTE flag would pass on it for ever. These files are where such tests
can fail. Each is pinned byte for byte, so what is left to check here is what runs code: the
predicates of `src/` and the natural person guard. Provenance is in `tests/fixtures/README.md`.
"""

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from boe_agent.domain.mask import contains_mask
from boe_agent.domain.nif import extract_nif, has_natural_person_shape, is_ute
from tests.fixtures import natural_person_guard

FIXTURES = Path(__file__).resolve().parent

#: Figures of the frozen files captured on 2026-09-13, not of the source. Figures of a moving
#: window (`grafias_en_la_fuente`, `total_elements`) are in the file headers and not asserted.
RED_CROSS_FILE = "grants_nif_Q2866001G.json"
RED_CROSS_NIF = "Q2866001G"

UTE_FILE = "grants_nif_U02560001.json"
UTE_RECORDS = 180
UTE_NIF = "U02560001"

DAY_FILE = "organisations_2025-11-20.json"
DAY_WITHOUT_NIF = 144
DAY_SHARE_PCT = 5.257
DAY_ENTITIES_WITHOUT_NIF = 31
DAY_UTES = 4

#: sha256 of each fixture as committed.
FINGERPRINTS = {
    RED_CROSS_FILE: "4132071746c39106b79b919f200797fc01c58fc83c85e9d5a2ffacc337dde928",
    UTE_FILE: "25fb201e99f98920ed8fa87c76d7a7af970ccd95b56d4561d2f6bf1261a38ba6",
    DAY_FILE: "2ddba64f12abd456c976568770c478e5d147e0792bdfcf432f31e3aad28b515e",
}

#: `OLD_FIXTURE` is left out on purpose: its 309 fabricated records carry the BDNS mask so that the
#: person filter has something to drop. It is the control that the guard finds what is there.
POPULATION_FIXTURES = (RED_CROSS_FILE, UTE_FILE, DAY_FILE)
OLD_FIXTURE = "grants_2026-09-03.json"

#: The pinned headers name the capture script as it was called on the capture day.
REBUILT_BY = {"tests/fixtures/capturar_unidad_5.py": "capture_grant_populations.py"}


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def spellings(records: list[dict]) -> Counter:
    return Counter(r["beneficiario"] for r in records)


def first_token(record: dict) -> str:
    return record["beneficiario"].split()[0].upper()


def without_nif(records: list[dict]) -> list[dict]:
    return [r for r in records if extract_nif(r["beneficiario"]) is None]


def utes(records: list[dict]) -> list[dict]:
    return [r for r in records if (nif := extract_nif(r["beneficiario"])) and is_ute(nif)]


class TestTheCaptureIsFrozen:
    """Each fixture is byte for byte what was captured: verbatim, with 0 fabricated records.

    The fingerprint covers every header figure and every character of every record. Whoever captures
    again updates it in the same commit and checks by hand that the population still serves the tests
    below."""

    @pytest.mark.parametrize("name", POPULATION_FIXTURES)
    def test_the_fixture_is_the_captured_one(self, name):
        fingerprint = hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest()
        assert fingerprint == FINGERPRINTS[name], (
            f"{name} is no longer the file captured on 2026-09-13: if it is a new capture, "
            f"update FINGERPRINTS in the same commit"
        )


class TestASingleGuard:
    """The guard is defined once. Behaviour tests cannot see a second copy until the two diverge."""

    def test_the_capture_script_uses_this_same_guard(self):
        from tests.fixtures import capture_grant_populations

        assert capture_grant_populations.review is natural_person_guard.review

    def test_the_guard_uses_the_project_mask_predicate(self):
        """The broad predicate, which matches a mask anywhere."""
        assert natural_person_guard.contains_mask is contains_mask

    def test_the_guard_uses_the_project_nif_predicate(self):
        assert natural_person_guard.has_natural_person_shape is has_natural_person_shape


class TestTheFixtureGuardIsWiderOnPurpose:
    """A K, L or M with a numeric control character is malformed for `domain.nif`, and `extract_nif`
    still publishes it. The guard decides what goes into git, so it flags it by prefix. This keeps
    somebody from widening the predicate or narrowing the guard without noticing."""

    MALFORMED = ("K12345678", "L00000000", "M99999999")

    @pytest.mark.parametrize("nif", MALFORMED)
    def test_the_src_predicate_says_no_and_the_guard_says_yes(self, nif):
        assert has_natural_person_shape(nif) is False
        record = {"id": 1, "beneficiario": f"{nif} NOMBRE FABRICADO APELLIDO"}
        assert natural_person_guard.review([record]) != []


class TestTheThreeCuts:
    """Each cut flags a fabricated record, so that "no suspicions" means something."""

    def test_cut_1_mask_in_any_position_not_only_at_the_start(self):
        """A valid NIF in front hides the mask from cuts 2 and 3, and the schema rejects the row."""
        record = {"id": 1, "beneficiario": "B12345674 ***1234* NOMBRE FABRICADO"}
        assert [s.cut for s in natural_person_guard.review([record])] == ["mask"]

    @pytest.mark.parametrize(
        "nif",
        ["12345678Z", "X1234567L", "K1234567A", "L1234567A", "M1234567A"],
    )
    def test_cut_2_dni_nie_and_also_k_l_and_m(self, nif):
        """The AEAT gives K, L and M to natural persons and the CIF expression accepts them. Which
        branch flags them is not asserted: two places state the rule."""
        record = {"id": 1, "beneficiario": f"{nif} NOMBRE FABRICADO APELLIDO"}
        assert natural_person_guard.review([record]) != []

    def test_cut_2_covers_k_l_m_even_with_control_outside_a_to_j(self):
        """The CIF expression misses it, `extract_nif` gives `None` and cut 3 flags it."""
        record = {"id": 1, "beneficiario": "M1234567X NOMBREA NOMBREB"}
        assert natural_person_guard.review([record]) != []

    def test_cut_3_unreviewed_without_nif_is_suspect_whatever_the_name(self):
        """No name gets a record out: these look like organisations and their id is not listed."""
        for name in (
            "FUNDACION INVENTADA DE PRUEBA",
            "ASOCIACION INVENTADA E.V.",
            "SCHULENBERG NOMBREA NOMBREB SCHULENBERG",
            "CENTRENO NOMBREA GOVERNALES",
        ):
            record = {"id": 1, "idPersona": 999999999, "beneficiario": f"0000123456 {name}"}
            assert [s.cut for s in natural_person_guard.review([record])] == ["unreviewed"], name

    @pytest.mark.parametrize("beneficiary", ["", "   ", "\t \n"])
    def test_cut_3_does_not_crash_on_a_degenerate_beneficiary(self, beneficiary):
        person_id = next(iter(natural_person_guard.REVIEWED_ENTITIES_WITHOUT_NIF))
        record = {"id": 1, "idPersona": person_id, "beneficiario": beneficiary}
        assert [s.cut for s in natural_person_guard.review([record])] == ["beneficiary changed"]

    def test_a_degenerate_record_does_not_hide_the_other_suspicions(self):
        person_id = next(iter(natural_person_guard.REVIEWED_ENTITIES_WITHOUT_NIF))
        records = [
            {"id": 1, "idPersona": person_id, "beneficiario": "   "},
            {"id": 2, "idPersona": 999999999, "beneficiario": "0000123456 LO QUE SEA"},
            {"id": 3, "beneficiario": "12345678Z NOMBREA NOMBREB"},
        ]
        assert [s.record_id for s in natural_person_guard.review(records)] == [1, 2, 3]

    def test_cut_3_a_review_is_not_inherited_if_the_beneficiary_changes(self):
        """The entry is tied to what was read, not to the `idPersona` alone."""
        real = next(
            r
            for r in without_nif(load(DAY_FILE)["registros"])
            if r["idPersona"] in natural_person_guard.REVIEWED_ENTITIES_WITHOUT_NIF
        )
        assert natural_person_guard.review([real]) == []
        # Same idPersona and same identifier, only the name changes.
        renamed = {**real, "beneficiario": f"{real['beneficiario'].split()[0]} OTRA COSA"}
        assert [s.cut for s in natural_person_guard.review([renamed])] == ["beneficiary changed"]

    def test_a_fabricated_and_declared_record_passes_the_guard(self, monkeypatch):
        """The fabricated list is empty today, so without this its branch is dead code."""
        beneficiary = "900000001 PERSONA SINTETICA 001"
        record = {"id": 900000001, "idPersona": 900000001, "beneficiario": beneficiary}
        assert [s.cut for s in natural_person_guard.review([record])] == ["unreviewed"]
        declared = {
            900000001: (
                "900000001",
                natural_person_guard.beneficiary_fingerprint(beneficiary),
                "foreign natural person without mask, 12-digit identifier",
            )
        }
        monkeypatch.setattr(natural_person_guard, "FABRICATED_ENTITIES_WITHOUT_NIF", declared)
        # The safety net does not apply to a declared fabricated name, whatever its shape.
        assert natural_person_guard.review([record]) == []
        other = {**record, "beneficiario": "900000001 SINTETICA NOMBREA SINTETICA"}
        assert [s.cut for s in natural_person_guard.review([other])] == ["beneficiary changed"]

    def test_the_safety_net_can_only_add(self, monkeypatch):
        """A reviewed entry whose name is shaped like a person's: the fingerprint matches, so only
        the safety net can see it."""
        beneficiary = "000000000009 ZORRALDE NOMBREA ZORRALDE"
        curated = dict(natural_person_guard.REVIEWED_ENTITIES_WITHOUT_NIF)
        curated[999999999] = (
            "000000000009",
            natural_person_guard.beneficiary_fingerprint(beneficiary),
            "entry fabricated for this test",
        )
        record = {"id": 1, "idPersona": 999999999, "beneficiario": beneficiary}
        monkeypatch.setattr(natural_person_guard, "REVIEWED_ENTITIES_WITHOUT_NIF", curated)
        assert [s.cut for s in natural_person_guard.review([record])] == ["name shape"]

    def test_initials_do_not_become_a_token(self):
        """Joining `E. V.` into `EV` would turn a person's initials into a legal form."""
        assert natural_person_guard.long_tokens("ZORRALDE NOMBREA E. V.") == [
            "ZORRALDE",
            "NOMBREA",
        ]

    def test_the_guard_detects_the_old_fixture(self):
        suspicions = natural_person_guard.review(load(OLD_FIXTURE)["registros"])
        assert Counter(s.cut for s in suspicions) == {"mask": 309}


class TestNoNaturalPerson:
    """The owner's rule for this folder, with no exceptions: no natural person of either source goes
    into git, because a committed file is persistence. See `docs/scope-and-privacy.md`."""

    @pytest.mark.parametrize("name", POPULATION_FIXTURES)
    def test_the_three_cuts_flag_no_record(self, name):
        assert natural_person_guard.review(load(name)["registros"]) == []

    @pytest.mark.parametrize("name", POPULATION_FIXTURES)
    def test_every_file_says_what_rebuilds_it(self, name):
        assert (FIXTURES / REBUILT_BY[load(name)["reconstruible_con"]]).exists()


class TestCuratedList:
    """The reviewed list describes exactly the population in the file. An entry too many, or a
    blank justification, would turn it into an unaudited list of permissions."""

    def _listed(self) -> dict:
        """Both lists together: a record without a NIF has to be in one of them."""
        return {
            **natural_person_guard.REVIEWED_ENTITIES_WITHOUT_NIF,
            **natural_person_guard.FABRICATED_ENTITIES_WITHOUT_NIF,
        }

    def test_covers_exactly_the_entities_without_nif_in_the_file(self):
        ids = {r["idPersona"] for r in without_nif(load(DAY_FILE)["registros"])}
        assert set(self._listed()) == ids
        assert len(self._listed()) == DAY_ENTITIES_WITHOUT_NIF

    def test_every_record_is_pinned_one_by_one_not_by_group(self):
        """One entity has 114 records, so a comparison keyed by `idPersona` would check one."""
        listed = self._listed()
        mismatches = [
            r["id"]
            for r in without_nif(load(DAY_FILE)["registros"])
            if listed[r["idPersona"]][:2]
            != (
                r["beneficiario"].split()[0],
                natural_person_guard.beneficiary_fingerprint(r["beneficiario"]),
            )
        ]
        assert mismatches == []

    def test_every_entry_carries_its_justification(self):
        assert natural_person_guard.review_lists() == []

    def test_records_of_fabricated_entities_are_declared(self):
        """Moving a real organisation to the fabricated list leaves everything else green: the
        records of a fabricated entity have to be counted as synthetic in the header."""
        doc = load(DAY_FILE)
        fabricated = natural_person_guard.FABRICATED_ENTITIES_WITHOUT_NIF
        records = [r for r in doc["registros"] if r.get("idPersona") in fabricated]
        assert len(records) <= doc["registros_sinteticos"]

    def test_todays_31_entities_do_not_trigger_the_safety_net(self):
        """A fact about today's entities, not a demand on the net: a new entry may trigger it."""
        flagged = [
            r["id"]
            for r in without_nif(load(DAY_FILE)["registros"])
            if natural_person_guard.has_person_name_shape(
                natural_person_guard.name_without_identifier(r["beneficiario"])
            )
        ]
        assert flagged == []

    def test_the_safety_net_misses_the_usual_spanish_shape(self):
        """Two different surnames repeat no token, so only the review protects against a wrong
        entry. The names are fabricated."""
        assert not natural_person_guard.has_person_name_shape("CASTROVIEJA NOMBREA BERGUENDIA")
        assert natural_person_guard.has_person_name_shape("CASTROVIEJA NOMBREA CASTROVIEJA")


class TestQ2866001G:
    """One NIF, many spellings, one entity. The count of spellings depends on the window, so what is
    asserted is the shape of the population."""

    def test_a_single_entity_under_all_those_spellings(self):
        doc = load(RED_CROSS_FILE)
        assert {first_token(r) for r in doc["registros"]} == {RED_CROSS_NIF}
        assert (
            len({r["idPersona"] for r in doc["registros"]})
            == doc["id_persona_distintos"]
            == 1
        )

    def test_the_most_frequent_spelling_is_not_a_tie(self):
        """A tie would leave the preferred name to the iteration order."""
        doc = load(RED_CROSS_FILE)
        (_, top), (_, runner_up) = spellings(doc["registros"]).most_common(2)
        assert top > runner_up

    def test_records_keep_the_response_order(self):
        """The API answers by `fechaConcesion` descending, and the thinning keeps that order."""
        dates = [r["fechaConcesion"] for r in load(RED_CROSS_FILE)["registros"]]
        assert dates == sorted(dates, reverse=True)


class TestUTE:
    """The UTE flag over a real population. UTEs are 5 of 29,413 organisations (0.017 %), so one
    day does not reach."""

    def test_the_ute_population_is_not_empty(self):
        assert len(utes(load(UTE_FILE)["registros"])) == UTE_RECORDS

    def test_it_is_a_single_ute_under_a_single_nif(self):
        doc = load(UTE_FILE)
        assert {first_token(r) for r in doc["registros"]} == {UTE_NIF}
        assert doc["forma_juridica"] == "U" == UTE_NIF[0]
        assert (
            len({r["idPersona"] for r in doc["registros"]})
            == doc["id_persona_distintos"]
            == 1
        )


class TestShareOfUnattributed:
    """144 of 2,739 organisations, 5.257 %, with a real numerator and denominator. 2,739 is not the
    whole day: 20,507 natural persons were dropped from the 23,246 records received."""

    def test_the_unattributed_share_is_computable_and_is_not_zero(self):
        """Counted over the records and checked against the share the file declares."""
        doc = load(DAY_FILE)
        unattributed = without_nif(doc["registros"])
        declared = doc["cuota_no_atribuidos"]
        assert len(unattributed) == doc["sin_nif_espanol"] == DAY_WITHOUT_NIF
        assert 0 < len(unattributed) < len(doc["registros"])
        assert declared["numerador"] == len(unattributed)
        assert declared["denominador"] == len(doc["registros"])
        # A figure carries its denominator and the name of its population.
        assert "organizaciones" in declared["poblacion"]
        share = 100 * len(unattributed) / doc["organizaciones"]
        assert round(share, 3) == declared["porcentaje"] == DAY_SHARE_PCT

    def test_the_unattributed_bucket_is_31_entities_not_one(self):
        """BDNS separates them by `idPersona`, 1:1 with the first token. One synthetic entity would
        hide that one of them holds 114 of the 144 grants."""
        doc = load(DAY_FILE)
        unattributed = without_nif(doc["registros"])
        ids = {r["idPersona"] for r in unattributed}
        tokens = {first_token(r) for r in unattributed}
        assert len(ids) == doc["sin_nif_id_persona_distintos"] == DAY_ENTITIES_WITHOUT_NIF
        assert len(tokens) == doc["sin_nif_primeros_tokens_distintos"] == len(ids)

    def test_the_day_also_holds_natural_utes(self):
        """The UTE flag inside a realistic day, not only a query by NIF."""
        doc = load(DAY_FILE)
        day_utes = utes(doc["registros"])
        assert len(day_utes) == doc["utes"] == DAY_UTES
        assert day_utes != []


# The labelled sets of the award route, under `src/boe_agent/data/`.

DATA = FIXTURES.parents[1] / "src" / "boe_agent" / "data"
LABELS_PATH = DATA / "award_route_labels.csv"
TEST_SET_PATH = DATA / "award_route_test.csv"

#: Titles the honorific pattern flags that were read: none names a natural person as beneficiary.
#: 1024482 is a residence named after a person, like any institution of that kind.
REVIEWED_HONORIFICS = {1024482}
REVIEWED_TEST_SET_HONORIFICS: set[int] = set()


def test_no_p4_sample_title_names_an_unreviewed_person():
    from boe_agent.domain.award_route import load_labels
    from tests.fixtures.sample_award_route import flag_honorifics

    rows = [(e.call_id, e.level1, e.call_title) for e in load_labels(path=LABELS_PATH)]
    flagged = {f[0] for f in flag_honorifics(rows)}
    assert flagged, "the pattern flags nothing: either the sample changed or the pattern broke"
    assert flagged == REVIEWED_HONORIFICS, flagged - REVIEWED_HONORIFICS


def test_the_p5_test_set_shares_no_call_with_development():
    from boe_agent.domain.award_route import load_labels, load_test_set

    development = {e.call_id for e in load_labels(path=LABELS_PATH)}
    test_set = {e.call_id for e in load_test_set(path=TEST_SET_PATH)}
    assert len(development) == 200 and len(test_set) == 174
    assert not development & test_set


def test_no_p5_test_set_title_names_an_unreviewed_person():
    from boe_agent.domain.award_route import load_test_set
    from tests.fixtures.sample_award_route import flag_honorifics

    rows = [(e.call_id, e.level1, e.call_title) for e in load_test_set(path=TEST_SET_PATH)]
    flagged = {f[0] for f in flag_honorifics(rows)}
    assert flagged == REVIEWED_TEST_SET_HONORIFICS, flagged ^ REVIEWED_TEST_SET_HONORIFICS
