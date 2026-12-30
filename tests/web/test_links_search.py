"""What `/search` and `/dossier?q=` refuse because it could match a natural person's NIF.

Apart from `test_links.py`, whose strings feed the parity with `demo_chat.mask`: this refusal has no
SQL twin. The forms that match in the database are in `test_app_search.py`.
"""

import pytest

from boe_agent.web.links import _ASCII_REPLACEMENT, _fold, is_person_search


@pytest.mark.parametrize("text", (
    # A NIF with its letter, the whole lexeme: in any case, among other words and between signs that
    # the search treats as edges.
    "12345678Z", "12345678z", "X1234567L", "x1234567l", "K1234567L", "M12345A6Z",
    "brand 12345678Z", "BRAND,12345678Z", "(12345678Z)", "12345678Z.", "**12345678Z**",
    "workshop_12345678Z", "¿12345678Z?",
    # With a prefix, as the mask covers it.
    "ES12345678Z", "esx1234567l", "nif:12345678Z", "dni12345678z", "NIE X1234567L",
    # With separators inside.
    "12.345.678-Z", "12345678-Z", "12345678.Z", "12345678 Z", "12 345 678Z",
    "12-345-678-Z", "1234 5678Z", "12,345,678Z", "X-1234567-L", "X 1234567 L",
    # Whole, as `/dossier` classifies it: also the forms the mask leaves.
    "12 345 678 Z", "1234 5678 Z",
    # The body without the letter, a lexeme of its own when the letter is apart.
    "12345678", "12.345.678", "works 12345678", "X1234567", "x-1234567", "1234567",
    "-1234567", "ES12345678", "nif:12345678",
    # What the database stores of a NIE with a hyphen or a space after the `X` and the letter glued
    # (`1234567l`), with dots (`1.234.567`, `-12.34567`) or with a hyphen among the digits
    # (`-2345678` out of `1-2345678Z`); and a `K` with its letter apart (`k1234567`).
    "1234567L", "academy 1234567l", "7654321H", "1.234.567", "studio 1.234.567",
    "-12.34567", "12.34567", "1.2.3.4.5.6.7", "-2345678", "1-2345678Z", "K1234567",
    "X.1234567.L",
    # A word with letters and hyphens, which the database keeps whole (`k1234-567l`).
    "k1234-567l", "x1234-567l",
    # What the database stores as a host, an email or a dotted number: the seven digits and what
    # surrounds them in one lexeme.
    "1234567l.address", "1234567L.com", "1234567l.es/a", "1234567l.1", "1234567l.a",
    "mrs.12345678", "1.12345678", "1.12.345.678", "1.1234.5678", "a.12345678",
    "www.12345678", "i.23456789", "dni.34567890", "f.45678901z", "BRAND12345678Z",
    # Two characters that `normalize_search` turns into an `É`, then an `E`.
    "brand K1234Ã‰67L", "12345678Ã‰",
    # Characters the database folds to an ASCII letter (`_fold`).
    "12345678á", "12345678É", "12345678ſ", "12345678ı", "12345678İ", "\u212a1234567L",
    # A letter that folds inside and a doubtful edge outside: the body is left on its own.
    "\ua7f212345678ſ",
    # Refused on purpose though nobody's: any chunk with seven digits in a row, everything else
    # removed, unless it is exactly an organisation's NIF. Phones, courses, dates, millions, IBANs,
    # long references, and an organisation's NIF with a prefix or a hyphen.
    "612345678", "2024-2025", "course 2024-2025", "01-01-2025", "01/01/2025", "2024/2025",
    "01.01.2025", "1.500.000", "1.234.567,89", "ES9121000418450200051332",
    "file 2025000123", "nif:Q2866001G", "B-84840685", "Q-2866001G",
))
def test_rejects_what_could_match_a_person_nif(text):
    assert is_person_search(text)


@pytest.mark.parametrize("text", (
    "cruz roja", "CRUZ ROJA ESPAÑOLA", "B84840685", "b84840685", "BRAND B84840685",
    "A08435356", "Q2866001G", "lanzarote", "MOVILIDAD", "MUNICIPAL", "hepatitis b",
    "vitamin c", "jose m garcia", "2025", "course 2024", "12345", "123456", "28001",
    "zip 28001", "call 845123", "****5678*", "", None,
    # Let through on purpose, since refusing them would refuse years and short numbers: a NIF
    # stored so that no lexeme holds seven of its digits (`1234 5678Z`, `a-X1.234.567L`)
    # confirms the digits of those pieces.
    "1234", "5678z", "234.567", "345",
))
def test_allows_searching_the_rest(text):
    assert not is_person_search(text)


@pytest.mark.parametrize("character, folded", (
    ("a", "a"), ("Z", "Z"), ("-", "-"), (" ", " "),
    ("á", "A"), ("Ü", "U"), ("ı", "I"), ("İ", "I"), ("ſ", "S"), ("\u212a", "K"),
    ("ñ", "N"), ("\u212b", "A"),
    # What the database does not fold to ASCII, or splits on (the modifier letter on Alpine).
    ("Ｚ", " "), ("１", " "), ("\ua7f2", " "), ("ß", " "), ("①", " "),
    ("\u0301", " "), ("\u200b", " "), ("¿", " "), ("€", " "),
))
def test_the_folding_of_one_character(character, folded):
    assert _fold(character) == folded


@pytest.mark.db
def test_folding_covers_what_the_db_folds_and_joins_nothing_it_splits(migrated_connection):
    """Every character of the basic plane, between two digits and between two letters, through
    `normalize_search` and `to_tsvector` as the searches match: where the database gives an ASCII
    letter or digit `_fold` gives the same one, and where it splits `_fold` gives none. Otherwise the
    right digits would match unseen. Also holds on `postgres:16` (`BOE_AGENT_TEST_IMAGE`)."""
    rows = migrated_connection.execute(
        "SELECT c, b,"
        " array(SELECT lexeme FROM unnest(to_tsvector('spanish',"
        "       normalize_search(b || chr(c) || b))))"
        " FROM generate_series(1, 65535) AS c, (VALUES ('7'), ('Q')) AS edges(b)"
        " WHERE c NOT BETWEEN 55296 AND 57343"
    ).fetchall()
    assert len(rows) == 2 * (65535 - 2048)
    bad = []
    to_ascii = set()
    for c, edge, lexemes in rows:
        character, edge = chr(c), edge.lower()
        folded = _fold(character)
        joined = (len(lexemes) == 1 and len(lexemes[0]) >= 2
                  and lexemes[0][0] == edge and lexemes[0][-1] == edge)
        if joined:
            middle = lexemes[0][1:-1]
            if len(middle) == 1 and middle.isascii() and middle.isalnum():
                to_ascii.add(c)
                if folded.lower() != middle:
                    bad.append((hex(c), edge, lexemes, folded))
            elif middle == "" or (middle.isascii() and middle.isalnum()):
                bad.append((hex(c), edge, lexemes, folded))
        elif folded.isascii() and folded.isalnum():
            bad.append((hex(c), edge, lexemes, folded))
    assert bad == []
    assert {c for c in to_ascii if c > 127} == {
        0xC1, 0xC9, 0xCD, 0xD3, 0xDA, 0xDC, 0xE1, 0xE9, 0xED, 0xF3, 0xFA, 0xFC,
        0x130, 0x131, 0x17F, 0x212A}


#: What `normalize_search` replaces before `upper` and `translate`: six sequences and the `¿` between
#: two letters (`a¿b`).
_FOLD_REPLACEMENTS = ("&XD1", "Ã‘", "Ã¿", "Ã?", "Ã‰", "Ð", "a¿b")


@pytest.mark.db
def test_only_one_of_the_fold_replacements_ends_in_ascii(migrated_connection):
    """Those that give an `Ñ` join what they touch into a lexeme no NIF holds. The only one that
    gives an ASCII letter is redone by `is_person_search` before folding (`_ASCII_REPLACEMENT`)."""
    rows = migrated_connection.execute(
        "SELECT s, normalize_search(s) FROM unnest(%s::text[]) AS s",
        (list(_FOLD_REPLACEMENTS),),
    ).fetchall()
    assert dict(rows) == {
        "&XD1": "Ñ", "Ã‘": "Ñ", "Ã¿": "Ñ", "Ã?": "Ñ", "Ã‰": "E", "Ð": "Ñ", "a¿b": "AÑB"}
    assert [s for s, n in rows if "Ñ" not in n] == [_ASCII_REPLACEMENT[0]]
    lexemes = migrated_connection.execute(
        "SELECT array(SELECT lexeme FROM unnest(to_tsvector('spanish',"
        " normalize_search(%s))))", ("brand K1234Ã‰67L",)).fetchone()[0]
    assert "k1234e67l" in lexemes
    assert is_person_search("brand K1234Ã‰67L")
