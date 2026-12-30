"""Tests of `boe_agent.domain.dossier_input`: what was typed to ask for a dossier.

A masked value is recognised before any NIF shape or search, and a NIF written any way arrives normalized."""

import pytest

from boe_agent.domain.dossier_input import Masked, Nif, Text, classify


class TestMaskedValuesHaveNoDossier:
    @pytest.mark.parametrize(
        "entry",
        [
            "****0891*",  # the BOE shape
            "*1234*",
            "****1234* NAME SURNAME",  # a BDNS name pasted as it is
            "  ****0891*  ",
            "fundaci*",  # a wildcard: the search does not use it, and it is rejected all the same
        ],
    )
    def test_any_asterisk_is_masked(self, entry):
        assert classify(entry) == Masked()

    def test_the_mask_is_checked_before_the_nif_shape(self):
        # Without the asterisk it would be a valid CIF.
        assert classify("Q2866001G*") == Masked()


class TestANifArrivesNormalized:
    @pytest.mark.parametrize(
        "entry",
        ["Q2866001G", " q2866001g ", "Q 2866001 G", "q2866001G"],
    )
    def test_a_cif_written_any_way(self, entry):
        assert classify(entry) == Nif("Q2866001G")

    @pytest.mark.parametrize(
        "entry, expected",
        [
            ("12345678z", "12345678Z"),  # DNI shape
            ("x1234567l", "X1234567L"),  # NIE shape
            ("A78053147", "A78053147"),
        ],
    )
    def test_every_published_shape_is_a_nif(self, entry, expected):
        assert classify(entry) == Nif(expected)


class TestTheRestIsText:
    @pytest.mark.parametrize(
        "entry, expected",
        [
            ("cruz roja", "cruz roja"),
            ("  fundacion  ", "fundacion"),
            ("Q2866001", "Q2866001"),  # no check digit, so not a NIF shape
        ],
    )
    def test_trimmed_text(self, entry, expected):
        assert classify(entry) == Text(expected)

    @pytest.mark.parametrize("entry", ["", "   "])
    def test_empty_raises(self, entry):
        with pytest.raises(ValueError):
            classify(entry)
