"""The key of a grantor: what it merges and what it does not.

`ALICANTE/ALACANT` and `ÁLAMO, EL` are real `nivel3` spellings that a harsher normalisation would damage."""

import pytest

from boe_agent.domain.grantor import ABSENT, SEPARATOR, grantor_key


class TestMergesTheSpellingThatIsTheSameString:
    def test_collapses_inner_and_edge_spaces(self):
        assert grantor_key("ESTADO", "X", "  A   B ") == grantor_key(
            "ESTADO", "X", "A B"
        )

    def test_ignores_case(self):
        assert grantor_key("ESTADO", "X", "A B") == grantor_key(
            "estado", "x", "a b"
        )

    def test_level1_is_normalized_too(self):
        assert grantor_key(" AUTONOMICA ", None, None) == grantor_key(
            "autonomica", None, None
        )


class TestDoesNotMergeWhatNobodyProvedIsTheSame:
    def test_accents_distinguish(self):
        # Dropping accents merged none of the 406 `nivel3` spellings of January 2025.
        assert grantor_key("LOCAL", "X", "ÁLAMO") != grantor_key(
            "LOCAL", "X", "ALAMO"
        )

    def test_punctuation_distinguishes(self):
        # A bilingual name: the slash is part of it.
        assert grantor_key("LOCAL", "X", "ALICANTE/ALACANT") != grantor_key(
            "LOCAL", "X", "ALICANTE ALACANT"
        )

    def test_an_inverted_article_is_not_reordered(self):
        assert grantor_key("LOCAL", "X", "ÁLAMO, EL") != grantor_key(
            "LOCAL", "X", "EL ÁLAMO"
        )

    def test_level3_alone_is_not_the_key(self):
        # 406 `nivel3` spellings make 421 (nivel2, nivel3) pairs: names repeat under different second levels.
        assert grantor_key("LOCAL", "A", "SERVICIOS") != grantor_key(
            "LOCAL", "B", "SERVICIOS"
        )


class TestAbsenceIsNotAValue:
    def test_none_and_the_empty_string_are_the_same_absence(self):
        assert grantor_key("ESTADO", None, None) == grantor_key(
            "ESTADO", "", "   "
        )

    def test_absence_is_not_confused_with_a_published_level(self):
        assert grantor_key("ESTADO", "X", None) != grantor_key(
            "ESTADO", "X", "X"
        )

    def test_absence_is_represented_as_none_not_as_a_string(self):
        assert grantor_key("ESTADO", None, None) == ("estado", None, None)


class TestSeparatorsCannotAppearInALevel:
    def test_they_are_control_characters_distinct_from_each_other(self):
        assert SEPARATOR != ABSENT
        assert len(SEPARATOR) == 1 and len(ABSENT) == 1
        assert ord(SEPARATOR) < 0x20 and ord(ABSENT) < 0x20

    def test_an_empty_level1_is_an_error_not_a_key(self):
        # `level1` is NOT NULL and not empty: a key without it would be a payer key without a payer.
        with pytest.raises(ValueError):
            grantor_key("   ", None, None)
