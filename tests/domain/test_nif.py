"""Tests of `boe_agent.domain.nif`, the one definition of a Spanish NIF: the three shapes, their extraction,
`legal_form` and `is_ute`.

They also check that the constraint and generated column of `0008_entidades.sql` still say what the module says, and
that the grant parser uses the same function object and not a copy."""

import pytest

from boe_agent.domain import nif
from boe_agent.domain.nif import is_ute, extract_nif, legal_form, has_natural_person_shape
from tests.support.migration_text import constraint_definition, generated_column_literals, constraint_literals


class TestExtractNif:
    def test_extracts_the_nif_from_the_beneficiary_prefix(self):
        assert extract_nif("J44511038 AGROGANADERIA BELLES Y BELLES SCP") == "J44511038"

    def test_a_beneficiary_without_a_leading_nif_returns_none(self):
        assert extract_nif("ASSOCIATION WITHOUT A LEADING NIF") is None

    def test_a_wrong_nif_check_digit_is_not_validated_and_is_accepted(self):
        # A miscalculated NIF is still the key the source published. The right letter of 12345678 is Z, the letter
        # at `number % 23`, so only a wrong one tells a validating `extract_nif` apart.
        right_letter = "TRWAGMYFPDXBNJZSQVHLCKE"[12345678 % 23]
        assert right_letter == "Z"
        wrong_letter = "A"
        assert wrong_letter != right_letter

        miscalculated_nif = f"12345678{wrong_letter}"
        assert extract_nif(f"{miscalculated_nif} ANY NAME SL") == miscalculated_nif

    @pytest.mark.parametrize("value", ["", "   "])
    def test_a_string_without_a_token_returns_none(self, value):
        assert extract_nif(value) is None


class TestParametrizedNifExtraction:
    """The truth table of `extract_nif` on bare values: case folding, lengths and the anchors at both ends."""

    @pytest.mark.parametrize(
        "beneficiary,expected_nif",
        [
            ("j44511038 agroganaderia belles", "J44511038"),
            ("X1234567L NIE EXAMPLE", "X1234567L"),
            ("x1234567l nie lowercase", "X1234567L"),
            ("Q2826004J UNIVERSITY", "Q2826004J"),  # CIF: Q is in [P-S]
            ("B12345678", "B12345678"),  # a one word beneficiary
            ("MADRID", None),
            ("B1234567 SHORT SL", None),  # 8 characters, one short of a CIF
            ("B123456789 LONG SL", None),  # 10 characters: the end anchor rejects it
            ("12345678 NO LETTER", None),  # a DNI without its letter
            ("T1234567A LETTER_T_NOT_CIF", None),  # T is outside [A-HJ-NP-SUVW]
        ],
    )
    def test_nif_extraction(self, beneficiary, expected_nif):
        assert extract_nif(beneficiary) == expected_nif


class TestLegalForm:
    """One definition, the schema's: only the seventeen letters of Order EHA/451/2008 are a legal form.

    Anything else is `None`, so that `nif IS NOT NULL AND legal_form IS NULL` can be counted."""

    @pytest.mark.parametrize(
        "nif_value,expected_shape",
        [
            ("J44511038", "J"),  # civil partnership
            ("Q2866001G", "Q"),  # the Red Cross
            ("U40262008", "U"),  # a UTE
            # A natural person has no legal form.
            ("12345678Z", None),  # DNI
            ("X1234567L", None),  # NIE: `X` is not among the seventeen
            ("K1234567A", None),  # K, L and M mark natural persons
            ("L1234567A", None),
            ("M1234567A", None),
        ],
    )
    def test_only_the_seventeen_letters_of_the_order_are_a_legal_form(
        self, nif_value, expected_shape
    ):
        assert legal_form(nif_value) == expected_shape


class TestIsUte:
    @pytest.mark.parametrize(
        "nif_value,expected",
        [
            ("U40262008", True),
            ("J44511038", False),
            ("Q2866001G", False),
            ("X1234567L", False),
        ],
    )
    def test_is_ute_means_legal_form_equals_u(self, nif_value, expected):
        assert is_ute(nif_value) is expected


class TestHasNaturalPersonShape:
    """The shape predicate. Besides DNI and NIE it covers K, L and M, which RD 1065/2007 reserves for natural persons
    and which the character class of `CIF` would accept."""

    @pytest.mark.parametrize(
        "nif_value,expected",
        [
            ("12345678Z", True),  # DNI
            ("X1234567L", True),  # NIE
            ("Y1234567L", True),
            ("Z1234567L", True),
            ("K1234567A", True),  # Spaniard under 14
            ("L1234567A", True),  # Spaniard living abroad
            ("M1234567A", True),  # foreigner without a NIE
            # The body of K, L and M is seven alphanumerics, unlike that of a NIE.
            ("M123ABC4Z", True),
            ("J44511038", False),  # CIF
            ("U40262008", False),
            ("Q2866001G", False),
            # The check character of K, L and M has to be a letter, so these are malformed, not persons. Only these
            # cases tell the pattern apart from a bare `nif[0] in "KLM"`.
            ("K12345678", False),
            ("L00000000", False),
            ("M99999999", False),
        ],
    )
    def test_dni_nie_k_l_m_are_natural_person_shapes_and_cif_is_not(self, nif_value, expected):
        assert has_natural_person_shape(nif_value) is expected


@pytest.mark.parametrize(
    ("function", "value", "expected"),
    [
        (legal_form, "u40262008", "U"),
        (legal_form, "  U40262008  ", "U"),
        (is_ute, "u40262008", True),
        (has_natural_person_shape, "x1234567l", True),
        (has_natural_person_shape, "  X1234567L  ", True),
    ],
)
def test_case_and_surrounding_spaces_are_normalized(function, value, expected):
    assert function(value) == expected


@pytest.mark.parametrize("function", [legal_form, is_ute, has_natural_person_shape])
@pytest.mark.parametrize("value", ["", "   "])
def test_a_blank_nif_raises_value_error(function, value):
    # An extracted NIF is never blank, and `False` would be the reassuring answer of a guard.
    with pytest.raises(ValueError):
        function(value)


class TestAMalformedKLMDoesNotPassAsOrganisation:
    """`extract_nif` accepts these as CIFs (`[A-HJ-NP-SUVW]` includes J to N) and the shape predicate says `False`.

    Having no legal form, they are counted as unclassified and never as an organisation."""

    _MALFORMED = ("K12345678", "L00000000", "M99999999")

    @pytest.mark.parametrize("value", _MALFORMED)
    def test_extract_nif_really_produces_them(self, value):
        assert extract_nif(f"{value} FABRICATED NAME SURNAME") == value

    @pytest.mark.parametrize("value", _MALFORMED)
    def test_no_legal_form_so_they_fall_in_the_unclassified_population(self, value):
        assert legal_form(value) is None
        # Only this line sees an `is_ute` that reads the raw letter.
        assert is_ute(value) is False


class TestTheEndAnchorIsPosixAndNotPython:
    """Python's `$` also matches before a final newline and the POSIX `$` of PostgreSQL does not.

    The patterns are public and used as an oracle against the schema, so they end in `\\Z`."""

    _PATTERNS = ("DNI", "NIE", "CIF", "K", "L", "M")

    @pytest.mark.parametrize(
        "value",
        [
            "Q2866001G\n",  # CIF
            "12345678Z\n",  # DNI
            "X1234567L\n",  # NIE
            "K1234567A\n",
            "L1234567A\n",
            "M1234567A\n",
        ],
    )
    def test_none_of_the_six_shapes_matches_with_a_trailing_newline(self, value):
        matching = [name for name in self._PATTERNS if getattr(nif, name).match(value)]
        assert matching == [], (
            f"{value!r} matches {matching} in Python and POSIX `~` rejects it: the end anchor has to be `\\Z`"
        )

    def test_the_six_expressions_end_with_the_same_anchor(self):
        with_python_anchor = [
            name
            for name in self._PATTERNS
            if not getattr(nif, name).pattern.endswith(r"\Z")
        ]
        assert with_python_anchor == [], (
            f"{with_python_anchor} do not end in `\\Z`: Python's `$` matches before a final newline"
        )


class TestTheMigrationPatternDoesNotMoveWithoutTheCode:
    """The patterns of the CHECK in `0008` against `DNI`, `NIE` and `CIF`, as text and without Postgres.

    What a text comparison cannot see, `tests/db/test_entities_schema.py` checks against the catalogue."""

    def test_the_check_holds_exactly_the_three_patterns_of_the_module(self):
        sql, name = constraint_definition("entities_nif_is_a_published_shape")
        patterns = constraint_literals(sql, name)
        assert set(patterns) == {nif.CIF.pattern, nif.DNI.pattern, nif.NIE.pattern}, (
            f"{name} holds {patterns} but boe_agent.domain.nif defines CIF={nif.CIF.pattern!r}, "
            f"DNI={nif.DNI.pattern!r}, NIE={nif.NIE.pattern!r}"
        )

    def test_the_seventeen_letters_of_the_order_are_written_only_once(self):
        # A generated column cannot call Python, so its copy is compared as text: two copies behave alike until
        # the day they diverge.
        sql, _ = constraint_definition("entities_nif_is_a_published_shape")
        letters = generated_column_literals(sql, "forma_juridica")
        assert set(letters) == set(nif.LEGAL_PERSON_LETTERS), (
            f"the generated column holds {sorted(set(letters))} but LEGAL_PERSON_LETTERS is "
            f"{sorted(nif.LEGAL_PERSON_LETTERS)}"
        )

    def test_the_generated_column_has_no_repeated_or_extra_letter(self):
        # `set` alone would miss a duplicate or a literal of another kind in the same expression.
        sql, _ = constraint_definition("entities_nif_is_a_published_shape")
        letters = generated_column_literals(sql, "forma_juridica")
        assert len(letters) == len(nif.LEGAL_PERSON_LETTERS) == 17

    def test_there_is_no_extra_literal_in_the_check(self):
        # Every string of the constraint counts, so a fourth one behind `LIKE` or `IN` shows too.
        sql, name = constraint_definition("entities_nif_is_a_published_shape")
        assert len(constraint_literals(sql, name)) == 3


class TestGrantsImportsExtractNif:
    """Object identity: a local reimplementation that computes the same would leave every other test green."""

    def test_grants_imports_extract_nif(self):
        import boe_agent.parsing.grants as grants

        assert grants._extract_nif is nif.extract_nif
