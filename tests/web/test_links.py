"""What is linked to a dossier, what stays as text and what comes out masked.

Every string in the `parametrize` tables of this file also goes into the parity test with the SQL mask
`demo_chat.mask` (`_test_link_strings` in `tests/db/test_mask_in_the_database.py`).
"""

import re

import pytest

from boe_agent.web.links import (
    link, mask_persons, is_linkable, is_person_nif, linkable_nifs, for_chat,
)


@pytest.mark.parametrize("value, links_it", (
    ("Q2866001G", True),      # a public body's CIF
    ("A08435356", True),      # a company's CIF
    ("q2866001g", True),      # normalised as `classify` does
    ("12345678Z", False),     # DNI: a natural person
    ("X1234567L", False),     # NIE: a natural person
    ("K1234567A", False),     # K prefix: a natural person
    ("****1234*", False),     # masked
    ("CONVENIOS", False),     # nine letters, not a NIF
    ("MOVILIDAD", False),     # nine letters shaped like the M prefix: a word
    ("", False),
))
def test_is_linkable(value, links_it):
    assert is_linkable(value) is links_it


@pytest.mark.parametrize("value, person", (
    ("12345678Z", True),
    ("X1234567L", True),
    ("K1234567A", True),
    ("M1234567A", True),
    ("x1234567l", True),
    ("Q2866001G", False),     # a CIF is not a person
    ("MOVILIDAD", False),     # a person's shape (M, seven, letter) without a single digit
    ("MUNICIPAL", False),
    ("LANZAROTE", False),
    ("****1234*", False),
    ("", False),
))
def test_is_person_nif(value, person):
    assert is_person_nif(value) is person


@pytest.mark.parametrize("text, html", (
    ("A08435356 y 12345678Z", '<a href="/dossier/A08435356">A08435356</a> y 12345678Z'),
    ("nif:Q2866001G", '<a href="/dossier/Q2866001G">nif:Q2866001G</a>'),
    ("<b>Q2866001G</b>", '&lt;b&gt;<a href="/dossier/Q2866001G">Q2866001G</a>&lt;/b&gt;'),
    # No nine-character "NIF" inside a longer token, such as a hash.
    ("a" * 30 + "Q2866001G" + "b" * 25, "a" * 30 + "Q2866001G" + "b" * 25),
    (None, ""),
))
def test_link(text, html):
    assert str(link(text)) == html


def test_a_word_shaped_like_a_prefix_comes_out_as_text():
    for word in ("MOVILIDAD", "MUNICIPAL", "LANZAROTE"):
        assert str(link(f"plan for {word} 2025")) == f"plan for {word} 2025"
        assert mask_persons(f"plan for {word} 2025") == f"plan for {word} 2025"


@pytest.mark.parametrize("entry, output", (
    ("12345678Z", "****5678*"),                  # DNI
    ("nif:X1234567L", "nif:****4567*"),          # NIE with the prefix of the keys
    ("K1234567A wins", "****4567* wins"),        # K prefix
    ("A08435356", "A08435356"),                  # a CIF is left alone
    ("****1234*", "****1234*"),                  # and so is what is masked already
    ("MOVILIDAD MUNICIPAL LANZAROTE", "MOVILIDAD MUNICIPAL LANZAROTE"),  # words
    (None, ""),
    # Written with separators.
    ("12345678-Z", "****5678*"),
    ("12.345.678-Z", "****5678*"),
    ("12.345.678Z", "****5678*"),
    ("12345678 Z", "****5678*"),
    ("X-1234567-L", "****4567*"),
    ("X1234567-L", "****4567*"),
    ("X-1234567 L", "****4567*"),
    ("nif:12.345.678-Z of", "nif:****5678* of"),
    ("a 12.345.678-Z y A08435356", "a ****5678* y A08435356"),
    # A glued `ES` prefix, in any case, stays as typed, like `nif:`.
    ("ES12345678Z", "ES****5678*"),
    ("ESX1234567L", "ES****4567*"),
    ("es12345678z", "es****5678*"),
    ("Es12345678Z", "Es****5678*"),
    ("esx1234567l", "es****4567*"),
    ("ES12.345.678-Z", "ES****5678*"),
    ("ESX-1234567-L", "ES****4567*"),
    ("NIF ES12345678Z of the trader", "NIF ES****5678* of the trader"),
    # The eight digits in groups, with the letter glued or after a hyphen.
    ("12 345 678Z", "****5678*"),
    ("12 345 678-Z", "****5678*"),
    ("12-345-678-Z", "****5678*"),
    ("12-345-678Z", "****5678*"),
    ("1234 5678Z", "****5678*"),
    ("1234 5678-Z", "****5678*"),
    ("1234-5678-z", "****5678*"),
    ("ES12 345 678Z", "ES****5678*"),
    ("a 12 345 678-Z y A08435356", "a ****5678* y A08435356"),
    # A `*` does not hide the edge: neither markdown bold nor a mask next to it leaves a NIF whole.
    ("**12345678Z**", "******5678***"),
    ("**X1234567L**", "******4567***"),
    ("*12345678Z*", "*****5678**"),
    ("**K1234567A**", "******4567***"),
    ("****5678*12345678Z", "****5678*****5678*"),
    ("**12.345.678-Z**", "******5678***"),
    ("*X-1234567-L*", "*****4567**"),
    ("**12 345 678Z**", "******5678***"),
    # A NIE with a space or a hyphen after the first letter.
    ("X 1234567L", "****4567*"),
    ("X 1234567-L", "****4567*"),
    ("x 1234567 L", "****4567*"),
    ("z-1234567 L", "****4567*"),
    # Glued prefixes: `ES` also before K, L or M, and NIF, DNI and NIE.
    ("ESK1234567Z", "ES****4567*"),
    ("ESL12ABCD5E", "ES****BCD5*"),
    ("NIF12345678Z", "NIF****5678*"),
    ("DNI12345678Z", "DNI****5678*"),
    ("dni12345678z", "dni****5678*"),
    ("NIEX1234567L", "NIE****4567*"),
    ("nifK1234567A", "nif****4567*"),
    # A dot before the letter, and commas between thousands.
    ("12.345.678.Z", "****5678*"),
    ("12345678.Z", "****5678*"),
    ("12,345,678Z", "****5678*"),
    ("12,345,678-Z", "****5678*"),
))
def test_mask_persons(entry, output):
    assert mask_persons(entry) == output


@pytest.mark.parametrize("text", (
    "ES 2025",
    "ES2025",
    "ES12345678",              # no letter
    "ES9121000418450200051332",          # an IBAN: ES and 22 digits
    "ES91 2100 0418 4502 0005 1332",     # the same IBAN in groups
    "12 345 678 Y 11 000 000",           # a figure in an upper-case title
    "12 345 678 y",
    "12 345 678 €",
    "12 345 678",
    "12-345-678",
    "123 456 789Z",            # nine digits in groups
    "12 345 6789Z",
    "12-345-678 Zaragoza",
    "12 345 678Zaragoza",      # the letter starts a glued word
    # Left uncovered on purpose: grouped digits, a space and the letter (see `web/links.py`).
    "12 345 678 Z",
    "1234 5678 Z",
    "12.345.678 Z",
    "12345678 z",
    # Neighbours of what is covered.
    "y 1234567 a",
    "**12.345.678**",
    "**amount 12345678**",
    "**MOVILIDAD**",
    "12,345,678 euros",
    "12,345,678",
    "1,234,567Z",
    "12.345.678. A follows",
    "NIFA08435356",
    "ESA08435356",
    "2025-01-15",
    "15/01/2025",
    "**A08435356**",
    "Q28.660.01G",            # a company's shape, with dots
    "A08.435.356",
    "12.345.678",             # a number without a letter
    "amount 12.345.678 euros",
    "12345678 Zaragoza",      # the letter starts a word
    "2025-12345678Z4",        # glued to another alphanumeric
    "amount 12.345.678 y 11.000.000",   # a figure and a conjunction
    "12345678 a 2025",
    "3 de 12345678 o más",
    "12.345.678 M",           # with dots, the space is not taken
    "x1234567 y",
    "12345678 U",             # no DNI ends in U
))
def test_mask_persons_leaves_the_rest(text):
    assert mask_persons(text) == text


def test_a_dni_with_separators_is_not_linked_in_the_chat():
    html = str(for_chat("12.345.678-Z"))
    assert "12.345.678" not in html and "****5678*" in html and "href" not in html


@pytest.mark.parametrize("text, html", (
    ("Q2826000H buys from A08435356",
     'Q2826000H buys from <a href="/dossier/A08435356">A08435356</a>'),
    ("nif:Q2826000H", "nif:Q2826000H"),
    ("q2826000h", "q2826000h"),
    ("<i>Q2826000H</i>", "&lt;i&gt;Q2826000H&lt;/i&gt;"),
))
def test_link_leaves_a_buyer_as_text(text, html):
    """A buyer's NIF leads to no dossier."""
    assert str(link(text, without_link=frozenset({"Q2826000H"}))) == html


def test_in_chat_an_unlinked_nif_is_text_and_the_mask_still_holds():
    html = str(for_chat(
        "Q2826000H, 12345678Z y A08435356", without_link=frozenset({"Q2826000H"})))
    assert 'href="/dossier/Q2826000H"' not in html and "Q2826000H" in html
    assert "12345678Z" not in html and "****5678*" in html
    assert '<a href="/dossier/A08435356">A08435356</a>' in html


# --- the NIFs of a question that lead to a dossier ----------------------------


@pytest.mark.parametrize("text, nifs", (
    ("¿Qué recibió Q3918001C?", ("Q3918001C",)),
    ("A08435356 y q2866001g", ("A08435356", "Q2866001G")),   # in order and in upper case
    ("A08435356, again a08435356", ("A08435356",)),          # once each
    ("nif:A08435356", ("A08435356",)),                       # the prefix of the keys
    ("12345678Z", ()),                                       # a person, never
    ("****5678*", ()),                                       # nor what is masked
    ("MOVILIDAD", ()),                                       # a word is not a NIF
    ("A084353567", ()),                                      # nor a longer token
    ("", ()),
    (None, ()),
))
def test_linkable_nifs(text, nifs):
    assert linkable_nifs(text) == nifs


def test_linkable_nifs_leaves_out_the_unlinked_ones():
    assert linkable_nifs("Q2826000H y A08435356", without_link=frozenset({"Q2826000H"})) == (
        "A08435356",)


@pytest.mark.parametrize("text", (
    "Q3918001C", "A08435356 y q2866001g", "nif:A08435356", "12345678Z", "Q2826000H y A08435356"))
def test_linkable_nifs_are_those_link_links(text):
    # One rule: what the card offers is what `link` would link.
    without = frozenset({"Q2826000H"})
    linked_ones = tuple(dict.fromkeys(
        re.findall(r'href="/dossier/([^"]+)"', str(link(text, without_link=without)))))
    assert linkable_nifs(text, without_link=without) == linked_ones
