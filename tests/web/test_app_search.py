"""`/search` and `/dossier?q=` do not confirm a guessed NIF of a natural person.

A page draws the NIF masked (`****5678*`) but the search matches the raw text, so a right guess
would give a row and a wrong one none. An input that carries something shaped like a person's
NIF is refused before connecting, the same for a right and a wrong guess.

The seed puts NIFs inside texts in every shape that splits them into different lexemes: glued
to the letter, with a hyphen before it, with dots, with spaces, a `K` form with an `E` inside
(guessed by typing `Ã‰` for it), NIEs with a separator after the `X` and ones the database keeps
in one lexeme with what surrounds them."""

import pytest

from boe_agent.commands import search
from boe_agent.web.app import PERSON_SEARCH_MESSAGE, PERSON_MESSAGE
from boe_agent.web.links import mask_persons
from tests.db.test_views import _seed_contracts, _seed_entity
from tests.web.conftest import lines_of

pytestmark = pytest.mark.db

#: Awardees as published, numbered from 9101.
AWARDEES = (
    "TALLERES 12345678Z",
    "OBRAS 12345678-Z",
    "REFORMAS 12.345.678-Z",
    "ACADEMIA X1234567L",
    "ESTUDIO K1234E67L",
    "AUTOESCUELA X-1234567L",
    "CARPINTERIA Y 7654321H",
    "GESTORIA X-1.234.567-L",
    "ASESORIA X-12.34567L",
    "FORMACION CURSO 2024-2025 CP 28001",
    "TINTORERIA NIE X 1234567L.DOMICILIO",
    "TALLER D.N.I.23456789 Z",
    "PELUQUERIA DNI.34567890-Z",
    "FONTANERIA N.I.F.45678901Z",
)


@pytest.fixture
def with_nifs_in_text(demo):
    admin = demo["admin"]
    _seed_entity(admin, "B96863766", "MARCA 12345678Z", "company")
    _seed_entity(admin, "B84840685", "MARCA B84840685", "company")
    _seed_entity(admin, "B12345674", "SERVICIOS X 1234567 L", "company")
    _seed_contracts(admin, [
        {"document_id": f"BOE-B-2025-{number}", "row_hash": f"{number:064x}",
         "awardee_raw": awardee, "awardee_nif": None}
        for number, awardee in enumerate(AWARDEES, 9101)
    ])
    admin.commit()
    return demo


#: `(right, wrong)`: the wrong one changes the four digits the mask hides and keeps the four
#: it shows (`****5678*`), which is what a visitor would probe.
GUESSES = (
    ("12345678Z", "98765678Z"),
    ("12345678z", "98765678z"),
    ("marca 12345678Z", "marca 98765678Z"),
    ("talleres 12345678Z", "talleres 98765678Z"),
    ("12345678", "98765678"),               # the lexeme of `OBRAS 12345678-Z`
    ("obras 12345678-Z", "obras 98765678-Z"),
    ("12.345.678-Z", "98.765.678-Z"),
    ("12.345.678", "98.765.678"),           # the lexeme of `REFORMAS 12.345.678-Z`
    ("X1234567L", "X9874567L"),
    ("1234567", "9874567"),                 # the lexeme of `X 1234567 L`
    ("servicios x 1234567 l", "servicios x 9874567 l"),
    # `normalize_search` turns `Ã‰` into `É` and that into `E`: the lexeme `k1234e67l`.
    ("estudio K1234Ã‰67L", "estudio K9874Ã‰67L"),
    # A NIE with a hyphen or a space after the `X` and the letter glued: `1234567l`.
    ("1234567L", "9874567L"),
    ("autoescuela 1234567l", "autoescuela 9874567l"),
    ("carpinteria 7654321H", "carpinteria 9994321H"),
    # With dots: `1.234.567`, and `-12.34567` with a dot out of place.
    ("gestoria 1.234.567", "gestoria 9.874.567"),
    ("asesoria -12.34567", "asesoria -98.74567"),
    # Kept by the database as a host or a dotted number, with what surrounds the digits.
    ("1234567l.domicilio", "9874567l.domicilio"),
    ("d.n.i.23456789", "d.n.i.98756789"),
    ("dni.34567890-z", "dni.98767890-z"),
    ("n.i.f.45678901z", "n.i.f.98778901z"),
)


@pytest.mark.parametrize("right, wrong", GUESSES)
def test_search_gives_the_same_with_right_and_wrong_digit(with_nifs_in_text, right, wrong):
    client = with_nifs_in_text["client"]
    r_right = client.get("/search", params={"q": right})
    r_wrong = client.get("/search", params={"q": wrong})
    assert (r_right.status_code, lines_of(r_right.text)) == (
        r_wrong.status_code, lines_of(r_wrong.text))
    assert lines_of(r_right.text) == [PERSON_SEARCH_MESSAGE]


@pytest.mark.parametrize("right, wrong", GUESSES)
def test_dossier_gives_the_same_with_right_and_wrong_digit(with_nifs_in_text, right, wrong):
    client = with_nifs_in_text["client"]
    r_right = client.get("/dossier", params={"q": right})
    r_wrong = client.get("/dossier", params={"q": wrong})
    assert (r_right.status_code, lines_of(r_right.text)) == (
        r_wrong.status_code, lines_of(r_wrong.text))
    assert (r_right.status_code, lines_of(r_right.text)) == (200, [PERSON_MESSAGE])


def test_without_the_refusal_search_would_confirm_every_shape(with_nifs_in_text):
    """What the refusal hides exists: as the command (raw text), each shape of `GUESSES`
    matches with the right digit and not with the wrong one. A shape that stopped matching
    would make its rows above prove nothing."""
    admin = with_nifs_in_text["admin"]

    def found(text):
        return sum(len(rows) for rows in search.read_search(admin, text).values())

    for right, wrong in GUESSES:
        assert (found(right) > 0, found(wrong)) == (True, 0), right


def test_a_nif_glued_to_another_word_matches_nothing(with_nifs_in_text):
    """`marca12345678Z` is a different lexeme from `12345678z`: the search does not find it."""
    admin = with_nifs_in_text["admin"]
    results = search.read_search(admin, "marca12345678Z")
    assert all(rows == [] for rows in results.values())


@pytest.mark.parametrize("text", (
    "B84840685", "marca", "talleres", "servicios", "curso 2024", "28001"))
def test_an_organisation_nif_and_a_name_are_searched_as_usual(with_nifs_in_text, text):
    admin = with_nifs_in_text["admin"]
    results = search.read_search(admin, text)
    assert any(results.values()), "the seed must give something to search"
    response = with_nifs_in_text["client"].get("/search", params={"q": text})
    assert response.status_code == 200
    expected = [mask_persons(line) for line in search.search_lines(text, results)]
    assert lines_of(response.text) == expected


def test_dossier_of_organisation_with_nif_in_name_is_found_by_nif(with_nifs_in_text):
    response = with_nifs_in_text["client"].get("/dossier", params={"q": "marca b84840685"})
    assert response.status_code == 200
    assert PERSON_MESSAGE not in lines_of(response.text)
